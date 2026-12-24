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
import hashlib
import io
import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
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
    "promover-staging",
)

_DDL_PROPUESTA_COSTEO = """
CREATE TABLE IF NOT EXISTS propuesta_costeo (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    borrador_codigo  TEXT NOT NULL,
    clave_concepto   TEXT NOT NULL,
    accion           TEXT NOT NULL DEFAULT 'alta_apu',
    estado_costeo    TEXT NOT NULL DEFAULT 'pendiente'
                     CHECK (estado_costeo IN ('pendiente','aprobada','rechazada','importada')),
    aprobado_por_lab TEXT NOT NULL DEFAULT '',
    payload_json     TEXT NOT NULL,
    payload_hash     TEXT NOT NULL,
    creado_en        TEXT NOT NULL,
    actualizado_en   TEXT NOT NULL,
    notas            TEXT NOT NULL DEFAULT '',
    UNIQUE (borrador_codigo, payload_hash)
);
CREATE INDEX IF NOT EXISTS idx_propuesta_costeo_estado
    ON propuesta_costeo (estado_costeo);
CREATE INDEX IF NOT EXISTS idx_propuesta_costeo_borrador
    ON propuesta_costeo (borrador_codigo);
"""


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


def _misma_ruta(a: Path | str, b: Path | str) -> bool:
    try:
        ra = Path(a).expanduser().resolve()
        rb = Path(b).expanduser().resolve()
    except Exception:
        return False
    return os.path.normcase(str(ra)) == os.path.normcase(str(rb))


def _resolver_y_validar_staging(staging_db: Optional[str]) -> Path:
    """Resuelve --staging-db / PONTEM_STAGING_DB y bloquea cualquier ruta canónica."""
    raw = staging_db if staging_db is not None else os.environ.get("PONTEM_STAGING_DB")
    if not raw or not str(raw).strip():
        raise ErrorServicio(
            "staging_no_configurado",
            "Configure --staging-db o la variable PONTEM_STAGING_DB apuntando a costos_staging.db",
            exit_code=2,
        )
    db_path = Path(str(raw).strip()).expanduser().resolve()
    if db_path.name.lower() == "costos_canonico.db":
        raise ErrorServicio(
            "staging_prohibido",
            "Prohibido escribir en costos_canonico.db: promover-staging solo puede apuntar a costos_staging.db",
            exit_code=3,
        )
    prohibidas: list[tuple[str, str]] = [
        ("PRODUCCION_DB del laboratorio", str(repo.PRODUCCION_DB)),
        ("canonico_lab.db del laboratorio", str(repo.CANONICO_DB)),
    ]
    env_costos = os.environ.get("PONTEM_COSTOS_DB")
    if env_costos and env_costos.strip():
        prohibidas.append(("PONTEM_COSTOS_DB", env_costos.strip()))
    for etiqueta, ruta_prohibida in prohibidas:
        if _misma_ruta(db_path, ruta_prohibida):
            raise ErrorServicio(
                "staging_prohibido",
                f"La BD de staging no puede resolver a la misma ruta que {etiqueta} ({ruta_prohibida})",
                exit_code=3,
            )
    return db_path


def _hash_payload_staging(payload: dict[str, Any]) -> tuple[str, str]:
    """Serializa de forma determinista y devuelve (payload_json, sha256_hex)."""
    payload_json = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    payload_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    return payload_json, payload_hash


def promover_staging(
    borrador_codigo: str,
    aprobado_por: str = "USUARIO",
    staging_db: Optional[str] = None,
    notas: str = "",
) -> dict[str, Any]:
    """Registra una propuesta de APU aprobado en costos_staging.db (Fase 2).

    Nunca escribe en costos_canonico.db ni modifica el estado del borrador.
    Idempotente por (borrador_codigo, payload_hash)."""
    codigo = str(borrador_codigo or "").strip()
    if not codigo:
        raise ErrorServicio("entrada_invalida", "borrador_codigo es obligatorio", exit_code=2)
    actor = str(aprobado_por or "USUARIO").strip() or "USUARIO"

    # Guardrail absoluto: validar la ruta ANTES de tocar cualquier BD
    db_path = _resolver_y_validar_staging(staging_db)

    datos = _borrador_existente(codigo)
    if datos.get("estado") != "aprobado":
        raise ErrorServicio(
            "estado_invalido",
            f"Solo borradores en estado 'aprobado' pueden promoverse a staging "
            f"(estado actual: {datos.get('estado')!r})",
            exit_code=3,
        )
    clave = str(datos.get("clave_concepto") or "").strip()
    if not clave:
        raise ErrorServicio(
            "validacion",
            "El borrador aprobado no tiene clave_concepto; no se puede registrar en staging",
            exit_code=3,
        )

    payload_lab = json.loads(datos.get("payload_json") or "{}")
    componentes = payload_lab.get("componentes") or []
    pendientes = repo.listar_insumos_pendientes(borrador_id=datos["id"], estado=None)
    pendientes_abiertos = [p for p in pendientes if p.get("estado") == "pendiente"]
    provisionales = [
        c for c in componentes
        if c.get("id_temporal") or not c.get("clave")
    ]

    advertencias: list[str] = []
    if pendientes_abiertos:
        ids = ", ".join(str(p.get("id_temporal")) for p in pendientes_abiertos)
        advertencias.append(
            f"{len(pendientes_abiertos)} insumo(s) pendiente(s) sin resolver ({ids}); "
            "se incluyen en payload_json.insumos_faltantes sin inventar claves oficiales"
        )
    if provisionales:
        advertencias.append(
            f"{len(provisionales)} componente(s) provisional(es) con id_temporal/sin clave "
            "incluidos en payload_json.componentes_provisionales"
        )

    revision = {
        "estado": datos.get("estado"),
        "revisado_por": datos.get("revisado_por"),
        "aprobado_por": datos.get("aprobado_por"),
        "aprobado_en": datos.get("aprobado_en"),
        "aprobado_por_lab": actor,
        "actualizado_en": datos.get("actualizado_en"),
    }
    payload_propuesta = {
        "tipo": "propuesta_apu",
        "schema_version": SCHEMA_VERSION,
        "borrador_codigo": codigo,
        "clave_concepto": clave,
        "descripcion": datos.get("concepto"),
        "unidad": datos.get("unidad"),
        "alcance": datos.get("alcance"),
        "base_similar_id": datos.get("base_similar_id"),
        "componentes": componentes,
        "insumos_faltantes": pendientes_abiertos,
        "componentes_provisionales": provisionales,
        "supuestos": payload_lab.get("supuestos") or [],
        "alertas": payload_lab.get("alertas") or [],
        "referencias_usadas": payload_lab.get("referencias_usadas") or [],
        "rendimiento_referencia": payload_lab.get("rendimiento_referencia"),
        "revision": revision,
        "advertencias_staging": advertencias,
    }
    payload_json, payload_hash = _hash_payload_staging(payload_propuesta)
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(db_path), timeout=30)
    except Exception as exc:
        raise ErrorServicio("staging_error", f"No se pudo abrir/crear la BD de staging: {exc}", exit_code=1)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout = 30000")
        con.executescript(_DDL_PROPUESTA_COSTEO)
        con.execute("BEGIN IMMEDIATE")
        existente = con.execute(
            "SELECT id, estado_costeo FROM propuesta_costeo "
            "WHERE borrador_codigo = ? AND payload_hash = ?",
            (codigo, payload_hash),
        ).fetchone()
        if existente is not None:
            con.execute("COMMIT")
            return {
                "borrador_codigo": codigo,
                "clave_concepto": clave,
                "estado_costeo": str(existente["estado_costeo"]),
                "payload_hash": payload_hash,
                "duplicado": True,
                "db": str(db_path),
                "id": int(existente["id"]),
                "advertencias": advertencias,
            }
        cur = con.execute(
            """
            INSERT INTO propuesta_costeo (
                borrador_codigo, clave_concepto, accion, estado_costeo,
                aprobado_por_lab, payload_json, payload_hash,
                creado_en, actualizado_en, notas
            ) VALUES (?, ?, 'alta_apu', 'pendiente', ?, ?, ?, ?, ?, ?)
            """,
            (
                codigo, clave, actor, payload_json, payload_hash,
                ahora, ahora, str(notas or ""),
            ),
        )
        row_id = int(cur.lastrowid)
        con.execute("COMMIT")
    except sqlite3.IntegrityError:
        # Carrera con otra inserción idéntica: devolver la fila existente
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        row = con.execute(
            "SELECT id, estado_costeo FROM propuesta_costeo "
            "WHERE borrador_codigo = ? AND payload_hash = ?",
            (codigo, payload_hash),
        ).fetchone()
        if row:
            return {
                "borrador_codigo": codigo,
                "clave_concepto": clave,
                "estado_costeo": str(row["estado_costeo"]),
                "payload_hash": payload_hash,
                "duplicado": True,
                "db": str(db_path),
                "id": int(row["id"]),
                "advertencias": advertencias,
            }
        raise ErrorServicio("staging_error", "No se pudo registrar la propuesta en staging", exit_code=1)
    except ErrorServicio:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            con.execute("ROLLBACK")
        except Exception:
            pass
        raise ErrorServicio("staging_error", f"No se pudo registrar la propuesta en staging: {exc}", exit_code=1)
    finally:
        try:
            con.close()
        except Exception:
            pass

    return {
        "borrador_codigo": codigo,
        "clave_concepto": clave,
        "estado_costeo": "pendiente",
        "payload_hash": payload_hash,
        "duplicado": False,
        "db": str(db_path),
        "id": row_id,
        "advertencias": advertencias,
    }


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
