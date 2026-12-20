"""
src/apu_repository.py
=====================
Capa de acceso a datos del laboratorio APU (v2.1.0).

Dos bases estrictamente separadas:

A) canonico_lab.db  -> SOLO LECTURA (clon aislado de costos_canonico.db)
   Modo: sqlite3.connect("file:...?mode=ro", uri=True)

B) laboratorio_apu.db -> ESCRITURA CONTROLADA (base de trabajo del laboratorio)
   Tablas: apu_borrador, insumo_pendiente, llm_bitacora, apu_correccion,
           rendimiento_referencia, consumo_perfil_acero
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from src.apu_models import (
    ApuBorradorDB,
    LlmBitacoraDB,
    ApuCorreccionDB,
    InsumoPendienteDB,
)

LAB_DIR = Path(__file__).resolve().parent.parent
CANONICO_DB = LAB_DIR / "canonico_lab.db"
LABORATORIO_DB = LAB_DIR / "laboratorio_apu.db"


def ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Conexiones
# ---------------------------------------------------------------------------

def conectar_canonico_ro() -> sqlite3.Connection:
    """Conecta a canonico_lab.db en modo SOLO LECTURA."""
    uri = f"file:{CANONICO_DB}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def conectar_laboratorio() -> sqlite3.Connection:
    """Conecta a laboratorio_apu.db (lectura/escritura). Crea tablas si faltan."""
    con = sqlite3.connect(str(LABORATORIO_DB))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    _asegurar_tablas(con)
    return con


def _asegurar_tablas(con: sqlite3.Connection) -> None:
    """Ejecuta el esquema de laboratorio_apu.db si las tablas no existen."""
    schema_path = LAB_DIR / "sql" / "esquema_laboratorio_apu.sql"
    if schema_path.exists():
        schema_sql = schema_path.read_text(encoding="utf-8")
        con.executescript(schema_sql)
        con.commit()


# ---------------------------------------------------------------------------
# Consultas de lectura a canonico_lab.db (solo lectura)
# ---------------------------------------------------------------------------

def buscar_concepto(clave: str) -> Optional[dict]:
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT c.id, c.clave, c.descripcion, c.unidad, c.paquete,
                   c.nivel_1, c.nivel_2, c.nivel_3, c.nivel_4,
                   c.aplicacion, c.procedencia,
                   v.origen_precio, v.precio_unitario AS pu_actual
            FROM conceptos c
            LEFT JOIN v_concepto_pu v ON v.concepto_id = c.id
            WHERE c.clave = ? AND c.activo = 1
            """,
            (clave,),
        )
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def buscar_conceptos_sin_apu(limite: int = 50, filtro: str = "") -> list[dict]:
    con = conectar_canonico_ro()
    try:
        sql = """
            SELECT c.clave, c.descripcion, c.unidad, c.paquete,
                   c.nivel_1, c.nivel_2, c.nivel_3, c.nivel_4,
                   c.aplicacion, c.procedencia, c.precio_unitario_manual,
                   c.precio_unitario_publicado, v.origen_precio,
                   v.precio_unitario AS pu_actual
            FROM conceptos c
            LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
            LEFT JOIN v_concepto_pu v ON v.concepto_id = c.id
            WHERE c.activo = 1 AND a.id IS NULL
        """
        params: list[Any] = []
        if filtro:
            sql += " AND (c.descripcion LIKE ? OR c.clave LIKE ?)"
            like = f"%{filtro}%"
            params.extend([like, like])
        sql += " ORDER BY c.paquete, c.nivel_1, c.clave LIMIT ?"
        params.append(limite)
        cur = con.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def buscar_insumos_catalogo(
    texto: str,
    limite: int = 12,
    tipo_opcional: Optional[str] = None,
    unidad_opcional: Optional[str] = None,
) -> list[dict]:
    """Busca insumos en canonico_lab.db por descripción/familia (solo lectura)."""
    con = conectar_canonico_ro()
    try:
        like = "%" + "%".join(t for t in texto.lower().split() if len(t) > 2) + "%"
        if not texto or len(texto) < 2:
            like = "%%"
        sql = """
            SELECT i.clave, i.descripcion, i.tipo, i.unidad, i.familia,
                   i.subfamilia, p.precio, p.fecha_vigencia_desde
            FROM insumos i
            LEFT JOIN v_insumo_precio_actual p ON p.insumo_id = i.id
            WHERE i.activo = 1
              AND (i.descripcion LIKE ? OR i.familia LIKE ? OR i.subfamilia LIKE ?)
        """
        params: list[Any] = [like, like, like]
        if tipo_opcional:
            sql += " AND i.tipo = ?"
            params.append(tipo_opcional)
        if unidad_opcional:
            sql += " AND i.unidad = ?"
            params.append(unidad_opcional)
        sql += " ORDER BY i.familia, i.descripcion LIMIT ?"
        params.append(limite)
        cur = con.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def buscar_cuadrillas(limite: int = 10) -> list[dict]:
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT c.clave AS cuadrilla_clave, c.nombre AS cuadrilla_nombre,
                   c.pct_herramienta_menor, c.horas_jornada
            FROM cuadrillas c
            WHERE c.activo = 1
            LIMIT ?
            """,
            (limite,),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def buscar_equipos(limite: int = 10) -> list[dict]:
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT e.clave AS equipo_clave, e.nombre AS equipo_nombre,
                   e.marca, e.modelo
            FROM equipos e
            WHERE e.activo = 1
            LIMIT ?
            """,
            (limite,),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def buscar_apu_similar_por_concepto(clave_concepto: str) -> Optional[dict]:
    """Devuelve el APU vigente de un concepto si existe (para uso como base)."""
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT a.id, a.codigo, a.nombre, a.version, a.es_vigente,
                   r.costo_directo, r.precio_unitario,
                   r.materiales, r.mano_obra, r.equipos, r.auxiliares,
                   r.servicios, r.otros
            FROM apus a
            JOIN conceptos c ON c.id = a.concepto_id
            JOIN v_apu_resumen r ON r.apu_id = a.id
            WHERE c.clave = ? AND a.es_vigente = 1
            ORDER BY a.version DESC
            LIMIT 1
            """,
            (clave_concepto,),
        )
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Escritura en laboratorio_apu.db
# ---------------------------------------------------------------------------

def crear_borrador_db(borrador: ApuBorradorDB) -> int:
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            """
            INSERT INTO apu_borrador
            (borrador_codigo, clave_concepto, sesion_id, concepto, unidad,
             alcance, base_similar_id, rendimiento_ref_valor,
             rendimiento_ref_unidad, confianza_global, estado, payload_json,
             archivo_espejo, creado_en, actualizado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                borrador.borrador_codigo,
                borrador.clave_concepto,
                borrador.sesion_id,
                borrador.concepto,
                borrador.unidad,
                borrador.alcance,
                borrador.base_similar_id,
                borrador.rendimiento_ref_valor,
                borrador.rendimiento_ref_unidad,
                borrador.confianza_global,
                borrador.estado,
                borrador.payload_json,
                borrador.archivo_espejo,
                borrador.creado_en or ahora_iso(),
                borrador.actualizado_en or ahora_iso(),
            ),
        )
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def obtener_borrador_por_codigo(codigo: str) -> Optional[dict]:
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            "SELECT * FROM apu_borrador WHERE borrador_codigo = ?", (codigo,)
        )
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def actualizar_estado_borrador(
    codigo: str,
    estado: str,
    revisado_por: Optional[str] = None,
    aprobado_por: Optional[str] = None,
) -> None:
    con = conectar_laboratorio()
    try:
        ahora = ahora_iso()
        campos = ["estado = ?", "actualizado_en = ?"]
        valores: list[Any] = [estado, ahora]
        if estado == "aprobado":
            campos.append("aprobado_en = ?")
            valores.append(ahora)
            if revisado_por:
                campos.append("revisado_por = ?")
                valores.append(revisado_por)
            if aprobado_por:
                campos.append("aprobado_por = ?")
                valores.append(aprobado_por)
        elif estado == "promovido":
            campos.append("promovido_en = ?")
            valores.append(ahora)
        valores.append(codigo)
        sql = f"UPDATE apu_borrador SET {', '.join(campos)} WHERE borrador_codigo = ?"
        con.execute(sql, valores)
        con.commit()
    finally:
        con.close()


def listar_borradores(estado: Optional[str] = None) -> list[dict]:
    con = conectar_laboratorio()
    try:
        if estado:
            cur = con.execute(
                "SELECT * FROM apu_borrador WHERE estado = ? ORDER BY creado_en DESC",
                (estado,),
            )
        else:
            cur = con.execute(
                "SELECT * FROM apu_borrador ORDER BY creado_en DESC"
            )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def registrar_bitacora(
    sesion_id: str,
    paso: int,
    evento: str,
    borrador_id: Optional[int] = None,
    nombre_tool: Optional[str] = None,
    args_json: Optional[str] = None,
    resultado_json: Optional[str] = None,
) -> None:
    con = conectar_laboratorio()
    try:
        con.execute(
            """
            INSERT INTO llm_bitacora
            (sesion_id, borrador_id, paso, evento, nombre_tool, args_json, resultado_json, creado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sesion_id,
                borrador_id,
                paso,
                evento,
                nombre_tool,
                args_json,
                resultado_json,
                ahora_iso(),
            ),
        )
        con.commit()
    finally:
        con.close()


def registrar_correccion(
    borrador_id: int,
    campo_o_componente: str,
    tipo_delta: str,
    valor_ia_json: Optional[str] = None,
    valor_humano_json: Optional[str] = None,
    comentario: Optional[str] = None,
    revisado_por: Optional[str] = None,
) -> None:
    con = conectar_laboratorio()
    try:
        ahora = ahora_iso()
        con.execute(
            """
            INSERT INTO apu_correccion
            (borrador_id, campo_o_componente, valor_ia_json, valor_humano_json,
             tipo_delta, comentario, revisado_por, creado_en, actualizado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                borrador_id,
                campo_o_componente,
                valor_ia_json,
                valor_humano_json,
                tipo_delta,
                comentario,
                revisado_por,
                ahora,
                ahora,
            ),
        )
        con.commit()
    finally:
        con.close()


def registrar_insumo_pendiente(
    id_temporal: str,
    sesion_id: str,
    borrador_id: Optional[int],
    tipo: str,
    descripcion: str,
    unidad: str,
    justificacion: Optional[str] = None,
) -> None:
    con = conectar_laboratorio()
    try:
        con.execute(
            """
            INSERT INTO insumo_pendiente
            (id_temporal, sesion_id, borrador_id, tipo, descripcion, unidad,
             justificacion, estado, creado_en, actualizado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pendiente', ?, ?)
            """,
            (
                id_temporal,
                sesion_id,
                borrador_id,
                tipo,
                descripcion,
                unidad,
                justificacion,
                ahora_iso(),
                ahora_iso(),
            ),
        )
        con.commit()
    finally:
        con.close()


def obtener_sesion_actual() -> str:
    """Devuelve un ID de sesión basado en fecha/hora."""
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
