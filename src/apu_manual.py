"""
src/apu_manual.py
=================
Captura manual de insumos para APU y normalización contra el catálogo.

Permite que el ingeniero escriba un insumo por línea (p. ej. "0.5 m3 concreto
f'c=250") y el sistema busque coincidencias en el catálogo canónico (sin
mostrar precios) para asignar clave, tipo y unidad. También crea borradores
manuales o agrega componentes a un borrador existente.
"""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Optional

from src import apu_repository as repo
from src.apu_models import ApuBorradorDB, BorradorAPU

LAB_DIR = Path(__file__).resolve().parent.parent

_UNIDADES_CONOCIDAS = {
    "m2", "m3", "ml", "m", "kg", "pza", "pzas", "pieza", "piezas", "jor",
    "jornada", "hr", "h", "dia", "día", "lt", "l", "ton", "t", "%mo", "%eq",
    "%", "saco", "caja", "rollo", "rol", "hoja", "lote", "servicio", "viaje",
}


def _norm(texto: Any) -> str:
    base = unicodedata.normalize("NFKD", str(texto or ""))
    base = base.encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"[.'’`]", "", base)
    return " ".join(re.findall(r"[a-z0-9]+", base))


def _tokens(texto: Any) -> list[str]:
    stop = {
        "de", "del", "la", "las", "los", "el", "en", "y", "a", "o", "con", "por",
        "para", "sin", "tipo", "hecho", "obra", "incluye", "pieza",
    }
    return [t for t in _norm(texto).split() if len(t) > 2 and t not in stop]


def parsear_linea_insumo(linea: str) -> dict[str, Any]:
    """Parsea 'cantidad unidad descripción' de una línea capturada a mano.

    Si no hay número inicial, asume cantidad 1.0 y toda la línea como descripción.
    La unidad es opcional; si el token no parece unidad se deja vacía y queda
    dentro de la descripción."""
    original = str(linea or "").strip()
    if not original:
        return {"linea_original": "", "cantidad": 1.0, "unidad": "", "descripcion": ""}
    m = re.match(
        r"^\s*(\d+(?:[.,]\d+)?)\s*([^\s]+)?\s+(.+)$",
        original,
    )
    if not m:
        return {
            "linea_original": original,
            "cantidad": 1.0,
            "unidad": "",
            "descripcion": original,
        }
    cantidad = float(m.group(1).replace(",", "."))
    segundo = (m.group(2) or "").strip()
    resto = (m.group(3) or "").strip()
    if segundo and _norm(segundo) in {_norm(u) for u in _UNIDADES_CONOCIDAS}:
        unidad = segundo.lower()
        descripcion = resto
    else:
        unidad = ""
        descripcion = " ".join(x for x in (segundo, resto) if x).strip()
    return {
        "linea_original": original,
        "cantidad": cantidad,
        "unidad": unidad,
        "descripcion": descripcion,
    }


def normalizar_insumo_manual(
    texto: str,
    tipo_opcional: Optional[str] = None,
    limite: int = 8,
) -> list[dict[str, Any]]:
    """Busca coincidencias de catálogo (insumos, cuadrillas, equipos, APUs/AUX)
    para un texto libre. Devuelve candidatos sin precios, ordenados por
    coincidencia de tokens."""
    consulta = str(texto or "").strip()
    if not consulta:
        return []
    tokens = _tokens(consulta)
    candidatos: list[dict[str, Any]] = []
    vistos: set[tuple[str, str]] = set()

    def _agregar(c: dict[str, Any]) -> None:
        clave = str(c.get("clave") or "").strip()
        if not clave:
            return
        tipo = str(c.get("tipo") or "").strip()
        k = (clave, tipo)
        if k in vistos:
            return
        vistos.add(k)
        candidatos.append(c)

    # Insumos (incluye auxiliares de catálogo con su propia clave)
    tipo_insumo = tipo_opcional
    if tipo_insumo == "auxiliar":
        tipo_insumo = "auxiliar"
    for r in repo.buscar_insumos_catalogo(
        texto=consulta, tipo_opcional=tipo_insumo, limite=25
    ):
        _agregar(
            {
                "clave": r.get("clave"),
                "descripcion": r.get("descripcion"),
                "tipo": r.get("tipo"),
                "unidad": r.get("unidad") or "",
                "familia": r.get("familia"),
                "fuente": "canonico_lab.db",
            }
        )

    if tipo_opcional in (None, "mano_obra"):
        for r in repo.filtrar_por_texto(
            repo.buscar_cuadrillas(), consulta, ["cuadrilla_nombre", "cuadrilla_clave"]
        )[:25]:
            _agregar(
                {
                    "clave": r.get("cuadrilla_clave"),
                    "descripcion": r.get("cuadrilla_nombre"),
                    "tipo": "mano_obra",
                    "unidad": "jor",
                    "familia": "cuadrilla",
                    "fuente": "canonico_lab.db",
                }
            )

    if tipo_opcional in (None, "equipo"):
        for r in repo.filtrar_por_texto(
            repo.buscar_equipos(), consulta, ["equipo_nombre", "equipo_clave"]
        )[:25]:
            _agregar(
                {
                    "clave": r.get("equipo_clave"),
                    "descripcion": r.get("equipo_nombre"),
                    "tipo": "equipo",
                    "unidad": "hr",
                    "familia": "equipo",
                    "fuente": "canonico_lab.db",
                }
            )

    if tipo_opcional in (None, "auxiliar"):
        for r in repo.buscar_apus_auxiliares(consulta, limite=10):
            _agregar({**r, "fuente": r.get("fuente") or "apu_existente"})
        for r in repo.buscar_auxiliares_catalogo(consulta, limite=10):
            _agregar({**r, "fuente": r.get("fuente") or "catalogo_con_precio"})

    for c in candidatos:
        texto_c = _tokens(
            f"{c.get('clave','')} {c.get('descripcion','')} {c.get('tipo','')} {c.get('unidad','')}"
        )
        if tokens:
            coincidencias = len(set(tokens) & set(texto_c))
            # también permitir coincidencia parcial de token (p. ej. plural)
            parciales = sum(1 for t in tokens if any(t in tc or tc in t for tc in texto_c))
            score = (coincidencias + 0.35 * max(parciales - coincidencias, 0)) / max(len(tokens), 1)
        else:
            score = 0.0
        c["coincidencia"] = round(min(score, 1.0), 3)
    candidatos.sort(key=lambda c: (-float(c.get("coincidencia") or 0), len(str(c.get("descripcion") or ""))))
    return candidatos[:limite]


def normalizar_lineas_manuales(texto_multilinea: str, limite_por_linea: int = 8) -> list[dict[str, Any]]:
    """Parsea y normaliza un bloque con un insumo por línea."""
    resultados: list[dict[str, Any]] = []
    for linea in str(texto_multilinea or "").splitlines():
        original = linea.strip()
        if not original or original.startswith("#"):
            continue
        parsed = parsear_linea_insumo(original)
        if not parsed["descripcion"]:
            continue
        parsed["candidatos"] = normalizar_insumo_manual(
            parsed["descripcion"], tipo_opcional=None, limite=limite_por_linea
        )
        resultados.append(parsed)
    return resultados


def _normalizar_componente_manual(c: dict[str, Any], indice: int) -> dict[str, Any]:
    modo = str(c.get("modo_cantidad") or "cantidad").lower()
    cantidad = c.get("cantidad")
    rendimiento = c.get("rendimiento")
    if modo == "rendimiento":
        cantidad = None
    else:
        rendimiento = None
    return {
        "tipo": str(c.get("tipo") or "material"),
        "clave": c.get("clave") or None,
        "id_temporal": c.get("id_temporal") or None,
        "descripcion": str(c.get("descripcion") or "").strip(),
        "unidad": str(c.get("unidad") or "").strip(),
        "unidad_tiempo": c.get("unidad_tiempo") or None,
        "modo_cantidad": modo,
        "cantidad": cantidad,
        "rendimiento": rendimiento,
        "factor_desperdicio": float(c.get("factor_desperdicio") or 0.0),
        "es_porcentual": bool(c.get("es_porcentual")),
        "es_estimado": bool(c.get("es_estimado")),
        "requiere_revision": bool(c.get("requiere_revision")),
        "confianza": float(c.get("confianza") if c.get("confianza") is not None else 0.8),
        "fuente_componente": c.get("fuente_componente") or "captura_manual",
        "nota": c.get("nota") or f"Capturado manualmente (línea {indice})",
    }


def crear_borrador_manual(
    concepto: str,
    unidad: str,
    componentes: list[dict[str, Any]],
    clave_concepto: Optional[str] = None,
    alcance: str = "ambiguo",
    supuestos: Optional[list[str]] = None,
    alertas: Optional[list[str]] = None,
    confianza_global: Optional[float] = None,
    sesion_id: Optional[str] = None,
    actor: str = "USUARIO",
) -> dict[str, Any]:
    """Crea un borrador de APU a partir de componentes capturados manualmente."""
    if not str(concepto or "").strip():
        raise ValueError("El concepto es obligatorio")
    if not str(unidad or "").strip():
        raise ValueError("La unidad es obligatoria")
    if not componentes:
        raise ValueError("Agrega al menos un componente/insumo")

    comps = [_normalizar_componente_manual(c, i) for i, c in enumerate(componentes, start=1)]
    for i, comp in enumerate(comps, start=1):
        if not comp["descripcion"]:
            raise ValueError(f"Componente {i}: la descripción es obligatoria")
        if not comp["clave"] and not comp["id_temporal"]:
            raise ValueError(f"Componente {i} ('{comp['descripcion'][:40]}'): requiere clave normalizada o id_temporal")
        if not comp["unidad"]:
            raise ValueError(f"Componente {i}: la unidad es obligatoria")

    if not clave_concepto:
        clave_concepto = repo.generar_clave_concepto_provisional()
    if confianza_global is None:
        confianza_global = round(sum(comp["confianza"] for comp in comps) / len(comps), 2)
    confianza_global = max(0.0, min(1.0, float(confianza_global)))

    codigo = f"BR-{uuid.uuid4().hex[:8]}"
    payload = {
        "especialista": "Apu",
        "rol": "APU",
        "borrador_codigo": codigo,
        "concepto": str(concepto).strip(),
        "clave_concepto": clave_concepto,
        "unidad": str(unidad).strip(),
        "alcance": alcance,
        "base_similar_id": None,
        "referencias_usadas": [],
        "rendimiento_referencia": None,
        "componentes": comps,
        "supuestos": supuestos or ["Borrador capturado manualmente por el ingeniero; revisar claves y cantidades."],
        "alertas": alertas or [],
        "confianza_global": confianza_global,
    }
    validado = BorradorAPU(**payload)
    payload = validado.model_dump()
    payload["borrador_codigo"] = codigo

    ahora = repo.ahora_iso()
    ruta_espejo = LAB_DIR / "data" / "borradores" / f"{codigo}.json"
    ruta_espejo.parent.mkdir(parents=True, exist_ok=True)
    ruta_espejo.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    bd = ApuBorradorDB(
        borrador_codigo=codigo,
        clave_concepto=clave_concepto,
        sesion_id=sesion_id or repo.obtener_sesion_actual(),
        proveedor_llm="deepseek",
        modelo_llm="manual-humano",
        concepto=str(concepto).strip(),
        unidad=str(unidad).strip(),
        alcance=alcance,
        base_similar_id=None,
        confianza_global=confianza_global,
        estado="borrador_ia",
        payload_json=json.dumps(payload, ensure_ascii=False, indent=2),
        archivo_espejo=str(ruta_espejo),
        creado_en=ahora,
        actualizado_en=ahora,
    )
    id_db = repo.crear_borrador_db(bd)
    try:
        repo.registrar_evento(
            evento="generacion",
            actor=f"Manual ({actor})",
            borrador_id=id_db,
            borrador_codigo=codigo,
            sesion_id=bd.sesion_id,
            detalle={"origen": "captura_manual", "componentes": len(comps), "clave_concepto": clave_concepto},
        )
    except Exception:
        pass
    return {
        "ok": True,
        "borrador_codigo": codigo,
        "clave_concepto": clave_concepto,
        "componentes": len(comps),
        "confianza_global": confianza_global,
        "payload": payload,
        "archivo_espejo": str(ruta_espejo),
    }


def crear_insumo_faltante(
    descripcion: str,
    unidad: str,
    tipo: str = "material",
    borrador_id: Optional[int] = None,
    sesion_id: Optional[str] = None,
    justificacion: Optional[str] = None,
    actor: str = "USUARIO",
) -> dict[str, Any]:
    """Crea un insumo nuevo en la cola pendiente (id_temporal) para un borrador.

    No toca producción ni inventa claves: queda en `insumo_pendiente` para
    asignarle clave oficial o llevarlo al catálogo cuando corresponda."""
    if not str(descripcion or "").strip():
        raise ValueError("La descripción del insumo nuevo es obligatoria")
    if not str(unidad or "").strip():
        raise ValueError("La unidad del insumo nuevo es obligatoria")
    tipos = {"material", "mano_obra", "equipo", "herramienta", "auxiliar"}
    if tipo not in tipos:
        raise ValueError(f"Tipo de insumo inválido: {tipo}")
    sesion = sesion_id or repo.obtener_sesion_actual()
    id_temporal = repo.generar_id_temporal_pendiente(sesion, 1)
    repo.registrar_insumo_pendiente(
        id_temporal=id_temporal,
        sesion_id=sesion,
        borrador_id=borrador_id,
        tipo=tipo,
        descripcion=str(descripcion).strip(),
        unidad=str(unidad).strip(),
        justificacion=justificacion or f"Insumo creado desde captura/normalización manual por {actor}",
    )
    if borrador_id:
        try:
            repo.registrar_evento(
                evento="revision",
                actor=actor,
                borrador_id=borrador_id,
                borrador_codigo=None,
                sesion_id=sesion,
                detalle={
                    "insumo_nuevo": id_temporal,
                    "descripcion": str(descripcion).strip(),
                    "unidad": str(unidad).strip(),
                    "tipo": tipo,
                },
            )
        except Exception:
            pass
    return {
        "ok": True,
        "id_temporal": id_temporal,
        "estado": "pendiente",
        "descripcion": str(descripcion).strip(),
        "unidad": str(unidad).strip(),
        "tipo": tipo,
        "mensaje": "Insumo nuevo creado en la cola pendiente. Requiere clave oficial o alta en catálogo para promoverse.",
    }


_TIPO_DELTA_POR_CAMPO = {
    "cantidad": "cambio_cantidad",
    "rendimiento": "cambio_rendimiento",
    "factor_desperdicio": "cambio_desperdicio",
    "clave": "cambio_clave",
    "id_temporal": "cambio_clave",
    "unidad": "cambio_unidad",
    "unidad_tiempo": "cambio_unidad",
    "tipo": "cambio_tipo",
    "modo_cantidad": "cambio_tipo",
}


def guardar_componentes_editados(
    borrador_codigo: str,
    componentes: list[dict[str, Any]],
    actor: str = "USUARIO",
) -> dict[str, Any]:
    """Reemplaza la lista de componentes de un borrador tras edición manual.

    Sirve para que el ingeniero edite la matriz de un borrador presentado por
    Apu (cantidades, claves, descripciones, etc.) y quede validado con el
    contrato Pydantic y con historial de correcciones."""
    if not componentes:
        raise ValueError("El borrador debe conservar al menos un componente")
    datos = repo.obtener_borrador_por_codigo(borrador_codigo)
    if not datos:
        raise ValueError(f"Borrador no encontrado: {borrador_codigo}")
    estado = datos.get("estado")
    if estado in ("aprobado", "promovido", "rechazado"):
        raise ValueError(
            f"El borrador está en estado '{estado}'; no se puede editar. "
            "Edita solo borradores en borrador_ia o en_revision."
        )
    payload = json.loads(datos["payload_json"])
    anteriores = payload.get("componentes", []) or []
    nuevos = [_normalizar_componente_manual(c, i) for i, c in enumerate(componentes, start=1)]
    for i, comp in enumerate(nuevos, start=1):
        if not comp["descripcion"] or not comp["unidad"]:
            raise ValueError(f"Componente {i}: descripción y unidad son obligatorias")
        if not comp["clave"] and not comp["id_temporal"]:
            raise ValueError(
                f"Componente {i} ('{comp['descripcion'][:40]}'): requiere clave normalizada, "
                "id_temporal pendiente o eliminar la línea"
            )
    payload["componentes"] = nuevos
    validado = BorradorAPU(**payload)
    payload = validado.model_dump()
    payload["borrador_codigo"] = borrador_codigo
    repo.actualizar_payload_borrador(borrador_codigo, payload)

    # Registro estructurado de qué cambió
    max_len = max(len(anteriores), len(nuevos))
    for i in range(max_len):
        old = anteriores[i] if i < len(anteriores) else None
        new = nuevos[i] if i < len(nuevos) else None
        if old is None and new is not None:
            try:
                repo.registrar_correccion(
                    borrador_id=datos["id"],
                    campo_o_componente=f"{new.get('clave') or new.get('id_temporal') or 'nuevo'}.componente",
                    tipo_delta="nuevo_componente",
                    valor_ia_json=None,
                    valor_humano_json=json.dumps(new, ensure_ascii=False),
                    comentario="Componente agregado en edición manual",
                    revisado_por=actor,
                )
            except Exception:
                pass
            continue
        if old is not None and new is None:
            try:
                repo.registrar_correccion(
                    borrador_id=datos["id"],
                    campo_o_componente=f"{old.get('clave') or old.get('id_temporal') or 'componente'}.eliminado",
                    tipo_delta="rechazo_componente",
                    valor_ia_json=json.dumps(old, ensure_ascii=False),
                    valor_humano_json=None,
                    comentario="Componente eliminado en edición manual",
                    revisado_por=actor,
                )
            except Exception:
                pass
            continue
        if old is None or new is None:
            continue
        ident = new.get("clave") or new.get("id_temporal") or old.get("clave") or f"idx_{i}"
        for campo in (
            "tipo", "clave", "id_temporal", "descripcion", "unidad", "unidad_tiempo",
            "modo_cantidad", "cantidad", "rendimiento", "factor_desperdicio",
            "es_porcentual", "es_estimado", "requiere_revision", "confianza", "nota",
        ):
            if old.get(campo) != new.get(campo):
                try:
                    repo.registrar_correccion(
                        borrador_id=datos["id"],
                        campo_o_componente=f"{ident}.{campo}",
                        tipo_delta=_TIPO_DELTA_POR_CAMPO.get(campo, "otro"),
                        valor_ia_json=json.dumps(old.get(campo), ensure_ascii=False),
                        valor_humano_json=json.dumps(new.get(campo), ensure_ascii=False),
                        comentario="Edición manual de la matriz",
                        revisado_por=actor,
                    )
                except Exception:
                    pass

    if estado == "borrador_ia":
        repo.actualizar_estado_borrador(borrador_codigo, "en_revision", revisado_por=actor)
    try:
        repo.registrar_evento(
            evento="revision",
            actor=actor,
            borrador_id=datos["id"],
            borrador_codigo=borrador_codigo,
            sesion_id="streamlit",
            detalle={"edicion_manual": True, "componentes": len(nuevos)},
        )
    except Exception:
        pass
    return {
        "ok": True,
        "borrador_codigo": borrador_codigo,
        "componentes": len(nuevos),
        "payload": payload,
    }


def agregar_componentes_manuales(
    borrador_codigo: str,
    componentes: list[dict[str, Any]],
    actor: str = "USUARIO",
) -> dict[str, Any]:
    """Agrega componentes capturados manualmente a un borrador existente."""
    if not componentes:
        raise ValueError("No hay componentes para agregar")
    datos = repo.obtener_borrador_por_codigo(borrador_codigo)
    if not datos:
        raise ValueError(f"Borrador no encontrado: {borrador_codigo}")
    if datos.get("estado") in ("aprobado", "promovido", "rechazado"):
        raise ValueError(
            f"El borrador está en estado '{datos.get('estado')}'; no se puede editar. "
            "Genera un borrador manual nuevo o reabre el flujo desde un estado editable."
        )
    payload = json.loads(datos["payload_json"])
    existentes = payload.get("componentes", [])
    nuevos = [
        _normalizar_componente_manual(c, len(existentes) + i)
        for i, c in enumerate(componentes, start=1)
    ]
    for i, comp in enumerate(nuevos, start=len(existentes) + 1):
        if not comp["descripcion"] or not comp["unidad"]:
            raise ValueError(f"Componente {i}: descripción y unidad son obligatorias")
        if not comp["clave"] and not comp["id_temporal"]:
            raise ValueError(f"Componente {i}: requiere clave normalizada o id_temporal")
    payload["componentes"] = existentes + nuevos
    validado = BorradorAPU(**payload)
    payload = validado.model_dump()
    payload["borrador_codigo"] = borrador_codigo
    repo.actualizar_payload_borrador(borrador_codigo, payload)
    if datos.get("estado") == "borrador_ia":
        repo.actualizar_estado_borrador(borrador_codigo, "en_revision", revisado_por=actor)
    for comp in nuevos:
        try:
            repo.registrar_correccion(
                borrador_id=datos["id"],
                campo_o_componente=f"{comp.get('clave') or comp.get('id_temporal')}.agregado_manual",
                tipo_delta="nuevo_componente",
                valor_ia_json=None,
                valor_humano_json=json.dumps(comp, ensure_ascii=False),
                comentario="Componente agregado por captura manual normalizada",
                revisado_por=actor,
            )
        except Exception:
            pass
    try:
        repo.registrar_evento(
            evento="revision",
            actor=actor,
            borrador_id=datos["id"],
            borrador_codigo=borrador_codigo,
            sesion_id="streamlit",
            detalle={"agregados_manual": len(nuevos)},
        )
    except Exception:
        pass
    return {
        "ok": True,
        "borrador_codigo": borrador_codigo,
        "agregados": len(nuevos),
        "total_componentes": len(payload.get("componentes", [])),
        "payload": payload,
    }
