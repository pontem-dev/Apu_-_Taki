"""
src/apu_service.py
==================
Fachada local estable para que otros repos (presupuestos, Presupuestos-excel,
futuros front ends) usen el laboratorio APU sin pasar por Streamlit.

Todas las funciones devuelven diccionarios JSON-serializables con el contrato
definido en docs/CONTRATO_CLI_APU.md. El LLM nunca recibe precios y estas
respuestas tampoco exponen precios.

No abre servidores ni usa HTTPS: todo es local (SQLite + proceso/CLI).
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any, Optional

from src import apu_repository as repo
from src import apu_manual
from src.apu_builder import ApuBuilder
from src.apu_excel import exportar_borrador_a_excel, importar_excel_revisado
from src.apu_guardrails import GuardrailViolation
from src.apu_hooks import HooksApu

SCHEMA_VERSION = "1.0"

COMANDOS = (
    "info",
    "generar",
    "normalizar",
    "normalizar-lineas",
    "crear-manual",
    "obtener",
    "listar",
    "validar",
    "editar-componentes",
    "agregar-componentes",
    "crear-insumo-faltante",
    "resolver-pendiente",
    "aprobar",
    "rechazar",
    "exportar-excel",
    "importar-excel",
    "promover",
)


class ErrorServicio(Exception):
    """Error de negocio con código y exit code para el contrato local."""

    def __init__(
        self,
        codigo: str,
        mensaje: str,
        exit_code: int = 2,
        detalle: Optional[Any] = None,
    ):
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje
        self.exit_code = exit_code
        self.detalle = detalle


def _config_llm() -> dict[str, str]:
    """Lee exclusivamente .secrets/.env dentro de PU_LAB (ruta absoluta)."""
    datos: dict[str, str] = {}
    ruta = repo.LAB_DIR / ".secrets" / ".env"
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8", errors="ignore").splitlines():
            linea = linea.strip()
            if not linea or linea.startswith("#") or "=" not in linea:
                continue
            k, v = linea.split("=", 1)
            datos[k.strip()] = v.strip().strip('"').strip("'")
    return {
        "api_key": datos.get("PONTEM_API_KEY", ""),
        "base_url": (datos.get("PONTEM_BASE_URL") or "https://api.deepseek.com").rstrip("/"),
        "modelo": datos.get("PONTEM_MODEL") or "deepseek-flash",
    }


def _builder(sesion_id: Optional[str] = None) -> ApuBuilder:
    cfg = _config_llm()
    return ApuBuilder(
        modelo=cfg["modelo"],
        base_url=cfg["base_url"],
        api_key=cfg["api_key"],
        sesion_id=sesion_id or repo.obtener_sesion_actual(),
    )


def _borrador_existente(codigo: str) -> dict[str, Any]:
    datos = repo.obtener_borrador_por_codigo(codigo)
    if not datos:
        raise ErrorServicio("no_encontrado", f"Borrador no encontrado: {codigo}", exit_code=5)
    return datos


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------
def info() -> dict[str, Any]:
    """Estado local del laboratorio (sin secretos ni precios)."""
    canonico = repo.CANONICO_DB
    conteos: dict[str, Any] = {}
    try:
        import sqlite3

        con = sqlite3.connect(f"file:{canonico.as_posix()}?mode=ro", uri=True)
        try:
            conteos = {
                "conceptos_activos": con.execute("SELECT COUNT(*) FROM conceptos WHERE activo=1").fetchone()[0],
                "apus_vigentes": con.execute("SELECT COUNT(*) FROM apus WHERE es_vigente=1").fetchone()[0],
                "cuadrillas_activas": con.execute("SELECT COUNT(*) FROM cuadrillas WHERE activo=1").fetchone()[0],
                "equipos_activos": con.execute("SELECT COUNT(*) FROM equipos WHERE activo=1").fetchone()[0],
                "canceleria_items": con.execute("SELECT COUNT(*) FROM canceleria_items").fetchone()[0],
            }
        finally:
            con.close()
    except Exception as exc:
        conteos = {"error": str(exc)}
    cfg = _config_llm()
    return {
        "schema_version": SCHEMA_VERSION,
        "local": True,
        "sin_servidor": True,
        "sin_https_propio": True,
        "comandos": list(COMANDOS),
        "rutas": {
            "lab_dir": str(repo.LAB_DIR),
            "canonico_lab": str(repo.CANONICO_DB),
            "laboratorio_db": str(repo.LABORATORIO_DB),
            "produccion": str(repo.PRODUCCION_DB),
            "config": str(repo.LAB_DIR / ".secrets" / ".env"),
        },
        "llm": {
            "configurado": bool(cfg["api_key"]),
            "modelo": cfg["modelo"],
            "base_url": cfg["base_url"],
        },
        "canonico": conteos,
    }


def generar(
    concepto: str,
    unidad: str = "m2",
    alcance: str = "ambiguo",
    clave_concepto: Optional[str] = None,
    sesion_id: Optional[str] = None,
) -> dict[str, Any]:
    """Genera un borrador de APU con Apu (LLM + tools + guardrails)."""
    cfg = _config_llm()
    if not cfg["api_key"]:
        raise ErrorServicio("sin_api_key", "Falta PONTEM_API_KEY en .secrets/.env", exit_code=2)
    if not str(concepto or "").strip() or len(str(concepto).strip()) < 3:
        raise ErrorServicio("entrada_invalida", "El concepto debe tener al menos 3 caracteres", exit_code=2)
    if alcance not in ("ambiguo", "suministro_colocacion", "suministro"):
        raise ErrorServicio("entrada_invalida", f"Alcance inválido: {alcance}", exit_code=2)
    builder = _builder(sesion_id)
    try:
        # ApuBuilder imprime progreso [tool] en stdout; aquí debe ir a stderr
        with contextlib.redirect_stdout(sys.stderr):
            res = builder.generar_borrador(
                concepto=str(concepto).strip(),
                unidad=str(unidad or "m2").strip() or "m2",
                alcance=alcance,
                clave_concepto=str(clave_concepto).strip() if clave_concepto else None,
            )
    except GuardrailViolation as exc:
        raise ErrorServicio("guardrail", str(exc), exit_code=3)
    except ValueError as exc:
        raise ErrorServicio("entrada_invalida", str(exc), exit_code=2)
    except RuntimeError as exc:
        raise ErrorServicio("llm_error", str(exc), exit_code=4)
    return {
        "borrador_codigo": res.get("borrador_codigo"),
        "estado": res.get("estado"),
        "clave_concepto": res.get("payload", {}).get("clave_concepto"),
        "confianza_global": res.get("confianza_global"),
        "componentes": res.get("componentes"),
        "alertas": res.get("alertas") or [],
        "supuestos": res.get("supuestos") or [],
        "advertencias": res.get("advertencias") or [],
        "payload": res.get("payload"),
        "presupuesto": res.get("presupuesto"),
    }


def normalizar(texto: str, tipo_opcional: Optional[str] = None, limite: int = 8) -> dict[str, Any]:
    """Normaliza un texto libre contra el catálogo (candidatos sin precios)."""
    if not str(texto or "").strip():
        raise ErrorServicio("entrada_invalida", "El texto es obligatorio", exit_code=2)
    candidatos = apu_manual.normalizar_insumo_manual(
        str(texto), tipo_opcional=tipo_opcional, limite=max(1, int(limite))
    )
    return {"texto": str(texto), "total": len(candidatos), "candidatos": candidatos}


def normalizar_lineas(texto: str, limite_por_linea: int = 8) -> dict[str, Any]:
    """Parsea y normaliza un bloque con un insumo por línea."""
    if not str(texto or "").strip():
        raise ErrorServicio("entrada_invalida", "El bloque de líneas es obligatorio", exit_code=2)
    lineas = apu_manual.normalizar_lineas_manuales(
        str(texto), limite_por_linea=max(1, int(limite_por_linea))
    )
    return {"total": len(lineas), "lineas": lineas}


def crear_manual(request: dict[str, Any]) -> dict[str, Any]:
    """Crea un borrador manual a partir de componentes ya normalizados."""
    try:
        res = apu_manual.crear_borrador_manual(
            concepto=request.get("concepto"),
            unidad=request.get("unidad"),
            componentes=request.get("componentes") or [],
            clave_concepto=request.get("clave_concepto"),
            alcance=request.get("alcance") or "ambiguo",
            supuestos=request.get("supuestos"),
            alertas=request.get("alertas"),
            confianza_global=request.get("confianza_global"),
            sesion_id=request.get("sesion_id"),
            actor=request.get("actor") or "USUARIO",
        )
    except ValueError as exc:
        raise ErrorServicio("validacion", str(exc), exit_code=3)
    return res


def obtener(borrador_codigo: str, incluir_pendientes: bool = True) -> dict[str, Any]:
    datos = _borrador_existente(borrador_codigo)
    payload = json.loads(datos["payload_json"])
    salida = {
        "borrador_codigo": datos["borrador_codigo"],
        "clave_concepto": datos.get("clave_concepto"),
        "estado": datos.get("estado"),
        "concepto": datos.get("concepto"),
        "unidad": datos.get("unidad"),
        "alcance": datos.get("alcance"),
        "confianza_global": datos.get("confianza_global"),
        "proveedor_llm": datos.get("proveedor_llm"),
        "modelo_llm": datos.get("modelo_llm"),
        "promovido_apu_id": datos.get("promovido_apu_id"),
        "creado_en": datos.get("creado_en"),
        "actualizado_en": datos.get("actualizado_en"),
        "payload": payload,
    }
    if incluir_pendientes:
        salida["pendientes"] = repo.listar_insumos_pendientes(
            borrador_id=datos["id"], estado=None
        )
    return salida


def listar(estado: Optional[str] = None, limite: int = 50) -> dict[str, Any]:
    if estado and estado not in ("borrador_ia", "en_revision", "aprobado", "rechazado", "promovido"):
        raise ErrorServicio("entrada_invalida", f"Estado inválido: {estado}", exit_code=2)
    borradores = repo.listar_borradores(estado=estado)
    resumen = []
    for b in borradores[: max(1, int(limite))]:
        try:
            componentes = len(json.loads(b["payload_json"]).get("componentes", []))
        except Exception:
            componentes = None
        resumen.append(
            {
                "borrador_codigo": b["borrador_codigo"],
                "clave_concepto": b.get("clave_concepto"),
                "estado": b.get("estado"),
                "concepto": b.get("concepto"),
                "unidad": b.get("unidad"),
                "alcance": b.get("alcance"),
                "confianza_global": b.get("confianza_global"),
                "componentes": componentes,
                "creado_en": b.get("creado_en"),
                "actualizado_en": b.get("actualizado_en"),
            }
        )
    return {"total": len(borradores), "borradores": resumen}


def validar(borrador_codigo: str) -> dict[str, Any]:
    _borrador_existente(borrador_codigo)
    builder = _builder("headless-validar")
    try:
        val = builder.validar_borrador_existente(borrador_codigo)
    except Exception as exc:
        raise ErrorServicio("validacion", f"No se pudo validar: {exc}", exit_code=3)
    # Verificación previa a promoción (solo lectura de producción)
    pre = {"puede_promover": False, "errores": [], "advertencias": []}
    try:
        datos = _borrador_existente(borrador_codigo)
        pre = HooksApu("headless-validar").verificar_pre_promocion(datos)
    except Exception as exc:
        pre["errores"] = [f"No se pudo verificar pre-promoción: {exc}"]
    return {
        "valido": val.get("valido"),
        "bloqueos": val.get("bloqueos") or [],
        "advertencias": val.get("advertencias") or [],
        "confianza_global": val.get("confianza_global"),
        "estado": val.get("estado"),
        "pre_promocion": pre,
    }


def editar_componentes(request: dict[str, Any]) -> dict[str, Any]:
    codigo = request.get("borrador_codigo")
    if not codigo:
        raise ErrorServicio("entrada_invalida", "borrador_codigo es obligatorio", exit_code=2)
    try:
        return apu_manual.guardar_componentes_editados(
            codigo,
            request.get("componentes") or [],
            actor=request.get("actor") or "USUARIO",
        )
    except ValueError as exc:
        if "no encontrado" in str(exc).lower():
            raise ErrorServicio("no_encontrado", str(exc), exit_code=5)
        raise ErrorServicio("validacion", str(exc), exit_code=3)


def agregar_componentes(request: dict[str, Any]) -> dict[str, Any]:
    codigo = request.get("borrador_codigo")
    if not codigo:
        raise ErrorServicio("entrada_invalida", "borrador_codigo es obligatorio", exit_code=2)
    try:
        return apu_manual.agregar_componentes_manuales(
            codigo,
            request.get("componentes") or [],
            actor=request.get("actor") or "USUARIO",
        )
    except ValueError as exc:
        if "no encontrado" in str(exc).lower():
            raise ErrorServicio("no_encontrado", str(exc), exit_code=5)
        raise ErrorServicio("validacion", str(exc), exit_code=3)


def crear_insumo_faltante(request: dict[str, Any]) -> dict[str, Any]:
    borrador_codigo = request.get("borrador_codigo")
    borrador_id = None
    if borrador_codigo:
        datos = _borrador_existente(borrador_codigo)
        borrador_id = datos.get("id")
    try:
        return apu_manual.crear_insumo_faltante(
            descripcion=request.get("descripcion"),
            unidad=request.get("unidad"),
            tipo=request.get("tipo") or "material",
            borrador_id=borrador_id,
            sesion_id=request.get("sesion_id"),
            justificacion=request.get("justificacion"),
            actor=request.get("actor") or "USUARIO",
        )
    except ValueError as exc:
        raise ErrorServicio("validacion", str(exc), exit_code=3)


def resolver_pendiente(
    id_temporal: str,
    clave_oficial: str,
    estado: str = "aprobado",
) -> dict[str, Any]:
    try:
        return repo.resolver_insumo_pendiente(
            id_temporal=id_temporal,
            clave_oficial=clave_oficial,
            estado=estado,
        )
    except ValueError as exc:
        raise ErrorServicio("validacion", str(exc), exit_code=3)


def aprobar(
    borrador_codigo: str,
    revisado_por: str = "USUARIO",
    aprobado_por: str = "USUARIO",
) -> dict[str, Any]:
    _borrador_existente(borrador_codigo)
    builder = _builder("headless-aprobar")
    try:
        return builder.aprobar_borrador(
            borrador_codigo, revisado_por.strip() or "USUARIO", aprobado_por.strip() or "USUARIO"
        )
    except ValueError as exc:
        if "no encontrado" in str(exc).lower():
            raise ErrorServicio("no_encontrado", str(exc), exit_code=5)
        raise ErrorServicio("validacion", str(exc), exit_code=3)
    except GuardrailViolation as exc:
        raise ErrorServicio("guardrail", str(exc), exit_code=3)


def rechazar(borrador_codigo: str, motivo: str = "", actor: str = "USUARIO") -> dict[str, Any]:
    datos = _borrador_existente(borrador_codigo)
    if datos.get("estado") == "promovido":
        raise ErrorServicio("estado_invalido", "No se puede rechazar un borrador promovido", exit_code=3)
    repo.actualizar_estado_borrador(borrador_codigo, "rechazado", revisado_por=actor)
    repo.registrar_evento(
        evento="rechazo",
        actor=actor,
        borrador_id=datos.get("id"),
        borrador_codigo=borrador_codigo,
        sesion_id="headless",
        detalle={"motivo": motivo},
    )
    return {"borrador_codigo": borrador_codigo, "estado": "rechazado", "motivo": motivo, "actor": actor}


def exportar_excel(borrador_codigo: str, salida: Optional[str] = None) -> dict[str, Any]:
    _borrador_existente(borrador_codigo)
    ruta = Path(salida) if salida else repo.LAB_DIR / "data" / "exports" / f"{borrador_codigo}.xlsx"
    try:
        archivo = exportar_borrador_a_excel(borrador_codigo, str(ruta))
    except Exception as exc:
        raise ErrorServicio("exportacion", f"No se pudo exportar: {exc}", exit_code=1)
    return {"borrador_codigo": borrador_codigo, "archivo": archivo}


def importar_excel(borrador_codigo: str, archivo: str, revisado_por: str = "USUARIO") -> dict[str, Any]:
    _borrador_existente(borrador_codigo)
    ruta = Path(archivo)
    if not ruta.exists():
        raise ErrorServicio("no_encontrado", f"No existe el archivo: {archivo}", exit_code=5)
    try:
        return importar_excel_revisado(borrador_codigo, str(ruta), revisado_por.strip() or "USUARIO")
    except ValueError as exc:
        raise ErrorServicio("validacion", str(exc), exit_code=3)


def promover(
    borrador_codigo: str,
    aprobado_por: str = "USUARIO",
    confirmar: bool = False,
) -> dict[str, Any]:
    if not confirmar:
        raise ErrorServicio(
            "confirmacion_requerida",
            "La promoción escribe en costos_canonico.db; use confirmar=true / --confirmar",
            exit_code=2,
        )
    _borrador_existente(borrador_codigo)
    from scripts.promocionar_apu import promover as _promover

    try:
        return _promover(borrador_codigo, aprobado_por.strip() or "USUARIO")
    except ValueError as exc:
        if "no encontrado" in str(exc).lower():
            raise ErrorServicio("no_encontrado", str(exc), exit_code=5)
        raise ErrorServicio("validacion", str(exc), exit_code=3)
    except Exception as exc:
        raise ErrorServicio("promocion", str(exc), exit_code=1)
