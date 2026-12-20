"""
src/llm_3.py
============
Búsqueda y correspondencia estricta con el catálogo de costos (v2.1.0).

Utiliza canonico_lab.db en modo solo lectura para encontrar claves
oficiales de insumos, cuadrillas y equipos que el LLM puede usar en
sus borradores.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Optional

LAB_DIR = Path(__file__).resolve().parent.parent
CANONICO_DB = LAB_DIR / "canonico_lab.db"


def conectar_ro() -> sqlite3.Connection:
    uri = f"file:{CANONICO_DB}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def normalizar_texto(texto: str) -> str:
    t = texto.lower()
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return " ".join(t.split())


def buscar_clave_por_descripcion(
    descripcion: str,
    tipo_opcional: Optional[str] = None,
    limite: int = 5,
) -> list[dict]:
    """Busca claves oficiales de insumos por descripción normalizada."""
    con = conectar_ro()
    try:
        tokens = normalizar_texto(descripcion).split()
        stop = {"de","del","la","las","los","el","en","y","a","o","con","por","para","sin",
                "cm","mm","m2","m3","ml","pza","kg","lt","mts","mt","incluye","incluido"}
        tokens = [t for t in tokens if len(t) > 2 and t not in stop]
        if not tokens:
            return []
        like = "%" + "%".join(tokens[:4]) + "%"
        sql = """
            SELECT i.clave, i.descripcion, i.tipo, i.unidad, i.familia, i.subfamilia,
                   p.precio, p.fecha_vigencia_desde
            FROM insumos i
            LEFT JOIN v_insumo_precio_actual p ON p.insumo_id = i.id
            WHERE i.activo = 1
              AND (i.descripcion LIKE ? OR i.familia LIKE ? OR i.subfamilia LIKE ?)
        """
        params = [like, like, like]
        if tipo_opcional:
            sql += " AND i.tipo = ?"
            params.append(tipo_opcional)
        sql += " ORDER BY i.familia, i.descripcion LIMIT ?"
        params.append(limite)
        cur = con.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def buscar_cuadrilla_por_nombre(nombre: str, limite: int = 5) -> list[dict]:
    con = conectar_ro()
    try:
        like = "%" + "%".join(normalizar_texto(nombre).split()[:3]) + "%"
        cur = con.execute(
            """
            SELECT c.clave AS cuadrilla_clave, c.nombre AS cuadrilla_nombre,
                   c.pct_herramienta_menor, c.horas_jornada
            FROM cuadrillas c
            WHERE c.activo = 1 AND (c.nombre LIKE ? OR c.clave LIKE ?)
            LIMIT ?
            """,
            (like, like, limite),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def buscar_equipo_por_nombre(nombre: str, limite: int = 5) -> list[dict]:
    con = conectar_ro()
    try:
        like = "%" + "%".join(normalizar_texto(nombre).split()[:3]) + "%"
        cur = con.execute(
            """
            SELECT e.clave AS equipo_clave, e.nombre AS equipo_nombre, e.marca, e.modelo
            FROM equipos e
            WHERE e.activo = 1 AND (e.nombre LIKE ? OR e.clave LIKE ?)
            LIMIT ?
            """,
            (like, like, limite),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def validar_clave_existe(clave: str, tabla: str = "insumos") -> bool:
    """Verifica si una clave existe en la tabla indicada de canonico_lab.db."""
    tablas_validas = {"insumos", "cuadrillas", "equipos", "apus"}
    if tabla not in tablas_validas:
        raise ValueError(f"Tabla no válida: {tabla}")
    con = conectar_ro()
    try:
        if tabla == "insumos":
            cur = con.execute("SELECT 1 FROM insumos WHERE clave = ? AND activo = 1 LIMIT 1", (clave,))
        elif tabla == "cuadrillas":
            cur = con.execute("SELECT 1 FROM cuadrillas WHERE clave = ? AND activo = 1 LIMIT 1", (clave,))
        elif tabla == "equipos":
            cur = con.execute("SELECT 1 FROM equipos WHERE clave = ? AND activo = 1 LIMIT 1", (clave,))
        else:  # apus
            cur = con.execute("SELECT 1 FROM apus WHERE codigo = ? AND es_vigente = 1 LIMIT 1", (clave,))
        return cur.fetchone() is not None
    finally:
        con.close()
