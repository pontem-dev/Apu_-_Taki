"""
src/apu_excel.py
================
Exportación e importación de borradores a Excel (v2.1.0).

Permite exportar un borrador a XLSX para revisión externa y
importar un Excel revisado, calculando deltas para registrar en
apu_correccion.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

try:
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill
    from openpyxl.utils import get_column_letter
except ImportError:
    openpyxl = None

from src.apu_repository import (
    obtener_borrador_por_codigo,
    registrar_correccion,
    actualizar_payload_borrador,
)
from src.apu_models import BorradorAPU


def _estilo_encabezado(hoja, fila: int, columnas: int) -> None:
    relleno = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    fuente = Font(color="FFFFFF", bold=True)
    for col in range(1, columnas + 1):
        celda = hoja.cell(row=fila, column=col)
        celda.fill = relleno
        celda.font = fuente
        celda.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _txt_o_none(valor: Any) -> Optional[str]:
    if valor is None:
        return None
    texto = str(valor).strip()
    return texto or None


def _a_float(valor: Any, default: Optional[float] = None) -> Optional[float]:
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return default
    try:
        return float(valor)
    except (TypeError, ValueError):
        raise ValueError(f"Valor numérico inválido en Excel: {valor!r}")


def _a_bool(valor: Any) -> bool:
    if isinstance(valor, bool):
        return valor
    if valor is None:
        return False
    if isinstance(valor, (int, float)):
        return bool(valor)
    texto = str(valor).strip().lower()
    if texto in ("true", "1", "si", "sí", "yes", "x"):
        return True
    if texto in ("false", "0", "no", "", "none", "null"):
        return False
    raise ValueError(f"Valor booleano inválido en Excel: {valor!r}")


def _valores_editables_iguales(campo: str, original: Any, revisado: Any) -> bool:
    """Compara campos del componente ignorando defaults/formatos del Excel."""
    if campo in ("es_porcentual", "es_estimado", "requiere_revision"):
        return bool(original) == bool(revisado)
    if campo in ("cantidad", "rendimiento", "factor_desperdicio", "confianza"):
        try:
            return float(original or 0.0) == float(revisado or 0.0)
        except (TypeError, ValueError):
            return str(original) == str(revisado)
    if campo in ("tipo", "modo_cantidad", "unidad"):
        return (str(original or "").strip().lower()) == (str(revisado or "").strip().lower())
    if campo in ("unidad_tiempo", "fuente_componente", "nota"):
        a = _txt_o_none(original)
        b = _txt_o_none(revisado)
        return (a or "") == (b or "")
    return (str(original or "").strip()) == (str(revisado or "").strip())


def _normalizar_componente_excel(fila: dict[str, Any]) -> dict[str, Any]:
    """Convierte una fila de Excel al contrato ComponenteAPU (tipos limpios)."""
    clave = _txt_o_none(fila.get("clave"))
    id_temporal = _txt_o_none(fila.get("id_temporal"))
    return {
        "tipo": (_txt_o_none(fila.get("tipo")) or "").lower(),
        "clave": clave,
        "id_temporal": id_temporal,
        "descripcion": _txt_o_none(fila.get("descripcion")) or "",
        "unidad": _txt_o_none(fila.get("unidad")) or "",
        "unidad_tiempo": _txt_o_none(fila.get("unidad_tiempo")),
        "modo_cantidad": (_txt_o_none(fila.get("modo_cantidad")) or "").lower(),
        "cantidad": _a_float(fila.get("cantidad"), None),
        "rendimiento": _a_float(fila.get("rendimiento"), None),
        "factor_desperdicio": _a_float(fila.get("factor_desperdicio"), 0.0) or 0.0,
        "es_porcentual": _a_bool(fila.get("es_porcentual")),
        "es_estimado": _a_bool(fila.get("es_estimado")),
        "requiere_revision": _a_bool(fila.get("requiere_revision")),
        "confianza": _a_float(fila.get("confianza"), 0.0) or 0.0,
        "fuente_componente": _txt_o_none(fila.get("fuente_componente")),
        "nota": _txt_o_none(fila.get("nota")),
    }


def exportar_borrador_a_excel(borrador_codigo: str, salida_xlsx: str) -> str:
    """Exporta un borrador a Excel con sus componentes y metadatos."""
    if openpyxl is None:
        raise ImportError("openpyxl no está instalado. Ejecuta: pip install openpyxl")

    datos = obtener_borrador_por_codigo(borrador_codigo)
    if not datos:
        raise ValueError(f"Borrador no encontrado: {borrador_codigo}")

    payload = json.loads(datos["payload_json"])

    wb = openpyxl.Workbook()

    # Hoja 1: Resumen del borrador
    ws1 = wb.active
    ws1.title = "Resumen"
    ws1["A1"] = "Borrador APU"
    ws1["A1"].font = Font(bold=True, size=14)
    resumen = [
        ("Código", datos["borrador_codigo"]),
        ("Concepto", datos["concepto"]),
        ("Clave concepto", datos["clave_concepto"] or ""),
        ("Unidad", datos["unidad"]),
        ("Alcance", datos["alcance"]),
        ("Estado", datos["estado"]),
        ("Confianza global", datos["confianza_global"]),
        ("Sesión", datos["sesion_id"]),
        ("Creado", datos["creado_en"]),
        ("Actualizado", datos["actualizado_en"] or ""),
        # 4.22: supuestos y alertas como filas estructuradas (reimportables)
        ("Supuestos", " | ".join(str(s) for s in payload.get("supuestos", []))),
        ("Alertas", " | ".join(str(a) for a in payload.get("alertas", []))),
    ]
    for i, (k, v) in enumerate(resumen, start=3):
        ws1.cell(row=i, column=1, value=k).font = Font(bold=True)
        ws1.cell(row=i, column=2, value=v)

    # Hoja 2: Componentes
    ws2 = wb.create_sheet("Componentes")
    encabezados = [
        "tipo", "clave", "id_temporal", "descripcion", "unidad",
        "unidad_tiempo", "modo_cantidad", "cantidad", "rendimiento",
        "factor_desperdicio", "es_porcentual", "es_estimado",
        "requiere_revision", "confianza", "fuente_componente", "nota",
    ]
    for col, nombre in enumerate(encabezados, start=1):
        ws2.cell(row=1, column=col, value=nombre)
    _estilo_encabezado(ws2, 1, len(encabezados))

    for fila, comp in enumerate(payload.get("componentes", []), start=2):
        for col, nombre in enumerate(encabezados, start=1):
            ws2.cell(row=fila, column=col, value=comp.get(nombre))

    # Hoja 3: Supuestos y alertas
    ws3 = wb.create_sheet("Supuestos_Alertas")
    ws3["A1"] = "Supuestos"
    ws3["A1"].font = Font(bold=True)
    for i, s in enumerate(payload.get("supuestos", []), start=2):
        ws3.cell(row=i, column=1, value=s)
    ws3["A20"] = "Alertas"
    ws3["A20"].font = Font(bold=True)
    for i, a in enumerate(payload.get("alertas", []), start=21):
        ws3.cell(row=i, column=1, value=a)

    # Ajustar anchos
    for ws in (ws1, ws2, ws3):
        for col in range(1, ws.max_column + 1):
            letra = get_column_letter(col)
            ws.column_dimensions[letra].width = 25

    ruta_salida = Path(salida_xlsx)
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(ruta_salida))
    return str(ruta_salida)


def importar_excel_revisado(borrador_codigo: str, entrada_xlsx: str, revisado_por: str) -> dict[str, Any]:
    """Importa un Excel revisado, compara con el borrador original y registra deltas."""
    if openpyxl is None:
        raise ImportError("openpyxl no está instalado. Ejecuta: pip install openpyxl")

    datos_original = obtener_borrador_por_codigo(borrador_codigo)
    if not datos_original:
        raise ValueError(f"Borrador no encontrado: {borrador_codigo}")

    payload_original = json.loads(datos_original["payload_json"])
    componentes_original = payload_original.get("componentes", [])

    wb = openpyxl.load_workbook(entrada_xlsx)
    if "Componentes" not in wb.sheetnames:
        raise ValueError("El Excel no tiene la hoja 'Componentes'.")

    ws = wb["Componentes"]
    encabezados = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
    encabezados_norm = [str(e).strip() if e is not None else "" for e in encabezados]

    # 4.54: validar columnas esperadas antes de parsear
    requeridos = {"tipo", "descripcion", "unidad", "modo_cantidad"}
    faltantes = requeridos - set(encabezados_norm)
    if faltantes:
        raise ValueError(
            "El Excel no tiene las columnas esperadas en la hoja 'Componentes'. "
            f"Faltan: {', '.join(sorted(faltantes))}"
        )

    componentes_revisados = []
    for fila in range(2, ws.max_row + 1):
        fila_datos = {}
        vacia = True
        for col in range(1, ws.max_column + 1):
            valor = ws.cell(row=fila, column=col).value
            if valor is not None:
                vacia = False
            fila_datos[encabezados_norm[col - 1]] = valor
        if not vacia:
            componentes_revisados.append(_normalizar_componente_excel(fila_datos))

    # Calcular deltas
    deltas = []
    mapa_orig: dict[str, dict] = {}
    for i, c in enumerate(componentes_original):
        k = c.get("clave") or c.get("id_temporal") or f"idx_{i}"
        mapa_orig[str(k)] = c
    usados: set[str] = set()

    def _clave_comp(c: dict) -> Optional[str]:
        k = c.get("clave") or c.get("id_temporal")
        return str(k) if k else None

    def _norm_desc(c: dict) -> str:
        return " ".join(str(c.get("descripcion") or "").lower().split())

    for i, comp_rev in enumerate(componentes_revisados):
        clave_rev = _clave_comp(comp_rev)
        comp_orig = None
        clave_orig = None
        if clave_rev and clave_rev in mapa_orig and clave_rev not in usados:
            comp_orig = mapa_orig[clave_rev]
            clave_orig = clave_rev
        elif key_desc := _norm_desc(comp_rev):
            # Buscar por descripción (permite detectar cambio de clave)
            candidatos = [
                (k, v) for k, v in mapa_orig.items()
                if k not in usados and _norm_desc(v) == key_desc
            ]
            if len(candidatos) == 1:
                clave_orig, comp_orig = candidatos[0]
        if comp_orig is None and not clave_rev and i < len(componentes_original):
            # Fila sin clave: emparejar por posición (ej. componente temporal)
            cand_key = _clave_comp(componentes_original[i]) or f"idx_{i}"
            if cand_key not in usados:
                clave_orig = cand_key
                comp_orig = mapa_orig.get(cand_key)

        if comp_orig:
            usados.add(clave_orig or "")
            # Cambio de clave / id_temporal
            orig_ident = comp_orig.get("clave") or comp_orig.get("id_temporal")
            if (orig_ident or None) != (clave_rev or None):
                deltas.append({
                    "campo_o_componente": f"{orig_ident or clave_orig}.clave",
                    "valor_ia": orig_ident,
                    "valor_humano": clave_rev,
                    "tipo_delta": "cambio_clave",
                })
            for campo in [
                "cantidad", "rendimiento", "factor_desperdicio", "unidad",
                "modo_cantidad", "tipo", "descripcion", "requiere_revision",
                "es_estimado", "es_porcentual", "confianza", "unidad_tiempo",
                "fuente_componente", "nota",
            ]:
                orig_val = comp_orig.get(campo)
                rev_val = comp_rev.get(campo)
                if not _valores_editables_iguales(campo, orig_val, rev_val):
                    tipo_delta = {
                        "cantidad": "cambio_cantidad",
                        "rendimiento": "cambio_rendimiento",
                        "factor_desperdicio": "cambio_desperdicio",
                        "clave": "cambio_clave",
                        "unidad": "cambio_unidad",
                        "unidad_tiempo": "cambio_unidad",
                        "modo_cantidad": "cambio_tipo",
                        "tipo": "cambio_tipo",
                        "descripcion": "otro",
                        "requiere_revision": "otro",
                        "es_estimado": "otro",
                        "es_porcentual": "otro",
                        "confianza": "otro",
                        "fuente_componente": "otro",
                        "nota": "otro",
                    }.get(campo, "otro")
                    deltas.append({
                        "campo_o_componente": f"{clave_rev or clave_orig or 'desconocido'}.{campo}",
                        "valor_ia": orig_val,
                        "valor_humano": rev_val,
                        "tipo_delta": tipo_delta,
                    })
        else:
            deltas.append({
                "campo_o_componente": f"NUEVO: {clave_rev or 'sin clave'}",
                "valor_ia": None,
                "valor_humano": json.dumps(comp_rev, ensure_ascii=False),
                "tipo_delta": "nuevo_componente",
            })

    # 4.55: detectar componentes eliminados por el humano (rechazo_componente)
    for key_orig, comp_orig in mapa_orig.items():
        if str(key_orig).startswith("idx_") or key_orig in usados:
            continue
        deltas.append({
            "campo_o_componente": f"RECHAZADO: {key_orig}",
            "valor_ia": json.dumps(comp_orig, ensure_ascii=False),
            "valor_humano": None,
            "tipo_delta": "rechazo_componente",
        })

    # 4.22: detectar cambios en supuestos/alertas desde la hoja Resumen
    nuevos_supuestos = list(payload_original.get("supuestos", []))
    nuevas_alertas = list(payload_original.get("alertas", []))
    if "Resumen" in wb.sheetnames:
        ws_res = wb["Resumen"]
        resumen_mapa: dict[str, str] = {}
        for fila in range(1, ws_res.max_row + 1):
            k = ws_res.cell(row=fila, column=1).value
            v = ws_res.cell(row=fila, column=2).value
            if k is not None:
                resumen_mapa[str(k).strip()] = str(v) if v is not None else ""
        for campo, lista_destino in (
            ("Supuestos", nuevos_supuestos),
            ("Alertas", nuevas_alertas),
        ):
            if campo in resumen_mapa:
                orig_txt = " | ".join(str(x) for x in payload_original.get(campo.lower(), []))
                rev_txt = resumen_mapa[campo]
                if orig_txt != rev_txt:
                    deltas.append({
                        "campo_o_componente": campo.lower(),
                        "valor_ia": orig_txt,
                        "valor_humano": rev_txt,
                        "tipo_delta": "otro",
                    })
                    lista_destino.clear()
                    if rev_txt.strip():
                        lista_destino.extend(
                            x.strip() for x in rev_txt.split(" | ") if x.strip()
                        )

    # Validar y aplicar el payload revisado antes de tocar la BD
    nuevo_payload = dict(payload_original)
    nuevo_payload["borrador_codigo"] = borrador_codigo
    nuevo_payload["componentes"] = componentes_revisados
    nuevo_payload["supuestos"] = nuevos_supuestos
    nuevo_payload["alertas"] = nuevas_alertas
    try:
        borrador_validado = BorradorAPU(**nuevo_payload)
    except Exception as e:
        raise ValueError(f"El Excel revisado no cumple el contrato del borrador: {e}")
    nuevo_payload = borrador_validado.model_dump()

    # Registrar deltas en apu_correccion
    from src.apu_repository import registrar_correccion, conectar_laboratorio
    con = conectar_laboratorio()
    try:
        cur = con.execute("SELECT id FROM apu_borrador WHERE borrador_codigo = ?", (borrador_codigo,))
        row = cur.fetchone()
        if not row:
            raise ValueError(f"Borrador no encontrado en BD: {borrador_codigo}")
        borrador_id = row["id"]
        for d in deltas:
            registrar_correccion(
                borrador_id=borrador_id,
                campo_o_componente=d["campo_o_componente"],
                tipo_delta=d["tipo_delta"],
                valor_ia_json=json.dumps(d["valor_ia"], ensure_ascii=False) if d["valor_ia"] is not None else None,
                valor_humano_json=json.dumps(d["valor_humano"], ensure_ascii=False) if d["valor_humano"] is not None else None,
                comentario=f"Importado desde {entrada_xlsx}",
                revisado_por=revisado_por,
            )
        con.commit()
    finally:
        con.close()

    # Actualizar el payload del borrador con la revisión humana
    actualizar_payload_borrador(
        borrador_codigo,
        nuevo_payload,
        confianza_global=borrador_validado.confianza_global,
    )

    # 4.20: mover el borrador a en_revision si aún no está aprobado/promovido
    if datos_original.get("estado") in ("borrador_ia", "en_revision"):
        try:
            from src.apu_repository import actualizar_estado_borrador
            actualizar_estado_borrador(borrador_codigo, "en_revision")
        except Exception:
            pass

    # A-02: registrar evento de importación
    try:
        from src.apu_repository import registrar_evento
        registrar_evento(
            evento="importacion",
            actor=revisado_por,
            borrador_id=borrador_id,
            borrador_codigo=borrador_codigo,
            detalle={
                "archivo": entrada_xlsx,
                "deltas_registrados": len(deltas),
                "componentes_originales": len(componentes_original),
                "componentes_revisados": len(componentes_revisados),
                "payload_actualizado": True,
            },
        )
    except Exception:
        pass

    return {
        "borrador_codigo": borrador_codigo,
        "componentes_originales": len(componentes_original),
        "componentes_revisados": len(componentes_revisados),
        "deltas_registrados": len(deltas),
        "deltas": deltas,
        "payload_actualizado": True,
    }
