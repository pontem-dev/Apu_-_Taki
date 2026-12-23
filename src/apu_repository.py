"""
src/apu_repository.py
=====================
Capa de acceso a datos del laboratorio APU (v2.1.0).

Dos bases estrictamente separadas:

A) canonico_lab.db  -> SOLO LECTURA (clon aislado de costos_canonico.db)
   Modo: sqlite3.connect("file:...?mode=ro", uri=True)

B) laboratorio_apu.db -> ESCRITURA CONTROLADA (base de trabajo del laboratorio)
   Tablas: apu_borrador, insumo_pendiente, llm_bitacora, apu_correccion
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from src.apu_models import ApuBorradorDB

LAB_DIR = Path(__file__).resolve().parent.parent
CANONICO_DB = LAB_DIR / "canonico_lab.db"
PRODUCCION_DB = LAB_DIR.parent / "costeo" / "costos_canonico.db"
LABORATORIO_DB = LAB_DIR / "laboratorio_apu.db"

# Flag para asegurar tablas solo una vez por proceso
_tablas_aseguradas = False


def ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Conexiones
# ---------------------------------------------------------------------------

def conectar_canonico_ro(ruta: Optional[str] = None) -> sqlite3.Connection:
    """Conecta a canonico_lab.db (o a la ruta indicada) en modo SOLO LECTURA.
    Si se pasa ruta (p. ej. costos_canonico.db de producción) se abre esa BD."""
    db_path = Path(ruta) if ruta else CANONICO_DB
    uri = f"file:{db_path.as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def conectar_laboratorio() -> sqlite3.Connection:
    """Conecta a laboratorio_apu.db (lectura/escritura). Crea tablas si faltan."""
    global _tablas_aseguradas
    con = sqlite3.connect(str(LABORATORIO_DB), timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 30000")
    if not _tablas_aseguradas:
        _asegurar_tablas(con)
        _tablas_aseguradas = True
    return con


def _asegurar_tablas(con: sqlite3.Connection) -> None:
    """Ejecuta el esquema de laboratorio_apu.db si las tablas no existen.
    Además aplica migraciones idempotentes sobre BD existentes."""
    schema_path = LAB_DIR / "sql" / "esquema_laboratorio_apu.sql"
    if schema_path.exists():
        schema_sql = schema_path.read_text(encoding="utf-8")
        con.executescript(schema_sql)
        con.commit()
    # Migración v2.3.0 (A-01): columnas de auditoría LLM en llm_bitacora
    columnas = {r["name"] for r in con.execute("PRAGMA table_info(llm_bitacora)").fetchall()}
    if "prompt_enviado" not in columnas:
        con.execute("ALTER TABLE llm_bitacora ADD COLUMN prompt_enviado TEXT")
    if "respuesta_cruda" not in columnas:
        con.execute("ALTER TABLE llm_bitacora ADD COLUMN respuesta_cruda TEXT")
    con.commit()


# ---------------------------------------------------------------------------
# Utilidad de búsqueda LIKE flexible (orden independiente de tokens)
# ---------------------------------------------------------------------------

def _construir_like_flexible(texto: str) -> list[str]:
    """Arma una lista de tokens para búsqueda LIKE flexible (AND de tokens).
    Ej: 'concreto 250' coincide con '250 concreto' y 'f'c=250'.
    Siempre devuelve list[str] para evitar bugs de tipo."""
    tokens = re.findall(r"[a-z0-9áéíóúñ]+", texto.lower())
    stop = {"de","del","la","las","los","el","en","y","a","o","con","por","para","sin",
            "cm","mm","m2","m3","ml","pza","kg","lt","mts","mt","incluye","incluido"}
    tokens = [t for t in tokens if len(t) > 2 and t not in stop]
    return tokens


def _aplicar_like_flexible(sql_base: str, tokens: list[str], params: list[Any],
                           columnas: list[str]) -> tuple[str, list[Any]]:
    """Agrega condiciones LIKE para que CADA token aparezca en ALGUNA de las columnas."""
    for tok in tokens:
        like = f"%{tok}%"
        condiciones = " OR ".join([f"{col} LIKE ?" for col in columnas])
        sql_base += f" AND ({condiciones})"
        params.extend([like] * len(columnas))
    return sql_base, params


# ---------------------------------------------------------------------------
# Consultas de lectura a canonico_lab.db (solo lectura)
# SIN precios: el LLM nunca debe ver costos.
# ---------------------------------------------------------------------------

def buscar_concepto(clave: str) -> Optional[dict]:
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT c.id, c.clave, c.descripcion, c.unidad, c.paquete,
                   c.nivel_1, c.nivel_2, c.nivel_3, c.nivel_4,
                   c.aplicacion, c.procedencia
            FROM conceptos c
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
                   c.aplicacion, c.procedencia
            FROM conceptos c
            LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
            WHERE c.activo = 1 AND a.id IS NULL
        """
        params: list[Any] = []
        if filtro:
            tokens = _construir_like_flexible(filtro)
            columnas = ["c.descripcion", "c.clave"]
            sql, params = _aplicar_like_flexible(sql, tokens, params, columnas)
        sql += " ORDER BY c.paquete, c.nivel_1, c.clave LIMIT ?"
        params.append(limite)
        cur = con.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def _normalizar_sin_acentos(texto: Any) -> str:
    normalizado = unicodedata.normalize("NFKD", str(texto or ""))
    return normalizado.encode("ascii", "ignore").decode("ascii").lower()


def es_clave_apu_auxiliar(clave: Any) -> bool:
    """True si la clave referencia a un APU usado como auxiliar (APU:<codigo>)."""
    return isinstance(clave, str) and clave.strip().upper().startswith("APU:")


def es_clave_auxiliar_catalogo(clave: Any) -> bool:
    """True si la clave referencia a un auxiliar de catálogo con precio (AUX:<clave>)."""
    return isinstance(clave, str) and clave.strip().upper().startswith("AUX:")


def _normalizar_busqueda(texto: Any) -> str:
    base = _normalizar_sin_acentos(texto)
    base = re.sub(r"[.'’`]", "", base)
    return " ".join(re.findall(r"[a-z0-9]+", base))


def _tokens_busqueda(texto: Any) -> list[str]:
    stop = {
        "de", "del", "la", "las", "los", "el", "en", "y", "a", "o", "con", "por",
        "para", "sin", "cm", "mm", "m2", "m3", "ml", "pza", "kg", "lt", "mts",
        "mt", "incluye", "incluido", "hecho", "obra", "tipo",
    }
    return [
        t for t in _normalizar_busqueda(texto).split()
        if len(t) > 2 and t not in stop
    ]


def buscar_auxiliares_catalogo(texto: str, limite: int = 10) -> list[dict]:
    """Busca conceptos sin APU que traen precio de catálogo (p. ej. PU2026).

    Se exponen como auxiliares de catálogo con clave `AUX:<clave>` sin revelar
    el precio al LLM; el precio solo lo usan las vistas de costo en producción."""
    tokens = _tokens_busqueda(texto)
    con = conectar_canonico_ro()
    try:
        filas = con.execute(
            """
            SELECT c.id, c.clave, c.descripcion, c.unidad,
                   c.precio_unitario_manual, c.precio_unitario_publicado
            FROM conceptos c
            LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
            WHERE c.activo = 1
              AND a.id IS NULL
              AND (c.precio_unitario_manual IS NOT NULL OR c.precio_unitario_publicado IS NOT NULL)
              AND NOT EXISTS (
                  SELECT 1 FROM insumos i WHERE i.clave = c.clave AND i.activo = 1
              )
            """
        ).fetchall()
        encontrados: list[tuple[int, dict]] = []
        for r in filas:
            texto_fila = _normalizar_busqueda(
                f"{r['clave']} {r['descripcion']} {r['unidad']}"
            )
            if tokens and not all(t in texto_fila for t in tokens):
                continue
            score = sum(texto_fila.count(t) for t in tokens) if tokens else 1
            encontrados.append(
                (
                    score,
                    {
                        "clave": f"AUX:{r['clave']}",
                        "descripcion": r["descripcion"],
                        "tipo": "auxiliar",
                        "unidad": r["unidad"] or "",
                        "familia": "auxiliar_catalogo",
                        "subfamilia": None,
                        "fuente": "catalogo_con_precio",
                        "concepto_clave": r["clave"],
                    },
                )
            )
        encontrados.sort(key=lambda par: (-par[0], str(par[1]["concepto_clave"] or "")))
        return [item for _, item in encontrados[:limite]]
    finally:
        con.close()


def resolver_referencia_auxiliar_catalogo(
    con_canonico: sqlite3.Connection, clave: Any
) -> Optional[dict]:
    """Resuelve `AUX:<clave_concepto>` a un concepto con precio de catálogo."""
    if not es_clave_auxiliar_catalogo(clave):
        return None
    ref = str(clave).split(":", 1)[1].strip()
    if not ref:
        return None
    row = con_canonico.execute(
        """
        SELECT c.id, c.clave, c.descripcion, c.unidad,
               c.precio_unitario_manual, c.precio_unitario_publicado
        FROM conceptos c
        WHERE c.clave = ? AND c.activo = 1
          AND (c.precio_unitario_manual IS NOT NULL OR c.precio_unitario_publicado IS NOT NULL)
        LIMIT 1
        """,
        (ref,),
    ).fetchone()
    return dict(row) if row else None


def resolver_o_crear_insumo_auxiliar_catalogo(
    con_prod: sqlite3.Connection,
    clave: Any,
    region: str = "CHIHUAHUA",
) -> Optional[int]:
    """Devuelve/crea un insumo auxiliar con precio para `AUX:<clave>`.

    El precio se copia del concepto en producción a `insumo_precios` (nunca
    pasa por el LLM). Si el insumo `AUX:<clave>` ya existe, se reutiliza.
    Debe llamarse dentro de la transacción de promoción."""
    if not es_clave_auxiliar_catalogo(clave):
        return None
    ref = resolver_referencia_auxiliar_catalogo(con_prod, clave)
    if not ref:
        raise ValueError(f"Auxiliar de catálogo no encontrado o sin precio: {clave}")
    clave_insumo = str(clave).strip()
    row_ins = con_prod.execute(
        "SELECT id, tipo FROM insumos WHERE clave = ?", (clave_insumo,)
    ).fetchone()
    precio = ref.get("precio_unitario_manual")
    if precio is None:
        precio = ref.get("precio_unitario_publicado")
    unidad = ref.get("unidad") or "pza"
    if row_ins:
        if row_ins["tipo"] != "auxiliar":
            raise ValueError(
                f"La clave '{clave_insumo}' existe en insumos con tipo '{row_ins['tipo']}', no 'auxiliar'"
            )
        aux_id = int(row_ins["id"])
        tiene_precio = con_prod.execute(
            "SELECT 1 FROM insumo_precios WHERE insumo_id = ? LIMIT 1", (aux_id,)
        ).fetchone()
        if not tiene_precio:
            con_prod.execute(
                """
                INSERT INTO insumo_precios
                (insumo_id, precio, unidad, moneda, region, fuente,
                 fecha_vigencia_desde, notas, creado_en)
                VALUES (?, ?, ?, 'MXN', ?, 'catalogo_con_precio',
                        date('now'), ?, datetime('now'))
                """,
                (
                    aux_id,
                    float(precio),
                    unidad,
                    region,
                    f"Precio tomado del concepto {ref['clave']} al promover",
                ),
            )
        return aux_id

    cur = con_prod.execute(
        """
        INSERT INTO insumos
        (clave, descripcion, tipo, unidad, es_canonico, factor_unidad_base,
         moneda, activo, familia, notas, creado_en)
        VALUES (?, ?, 'auxiliar', ?, 0, 1, 'MXN', 1, 'auxiliar', ?, datetime('now'))
        """,
        (
            clave_insumo,
            ref.get("descripcion") or ref.get("clave"),
            unidad,
            f"Auxiliar de catálogo vinculado al concepto {ref['clave']}",
        ),
    )
    aux_id = int(cur.lastrowid)
    con_prod.execute(
        """
        INSERT INTO insumo_precios
        (insumo_id, precio, unidad, moneda, region, fuente,
         fecha_vigencia_desde, notas, creado_en)
        VALUES (?, ?, ?, 'MXN', ?, 'catalogo_con_precio',
                date('now'), ?, datetime('now'))
        """,
        (
            aux_id,
            float(precio),
            unidad,
            region,
            f"Precio tomado del concepto {ref['clave']} al promover",
        ),
    )
    return aux_id


def buscar_apus_auxiliares(texto: str, limite: int = 10) -> list[dict]:
    """Busca APUs vigentes que puedan usarse como componente auxiliar.

    Cualquier APU existente puede ser un auxiliar: la mano de obra e insumos
    del subproceso viven dentro de ese APU. Devuelve la referencia con formato
    `APU:<codigo>` (sin precios)."""
    tokens = _tokens_busqueda(texto)
    con = conectar_canonico_ro()
    try:
        filas = con.execute(
            """
            SELECT a.id, a.codigo, a.nombre, a.insumo_id,
                   c.clave AS concepto_clave, c.descripcion AS concepto_descripcion,
                   c.unidad AS concepto_unidad, i.clave AS aux_insumo_clave
            FROM apus a
            JOIN conceptos c ON c.id = a.concepto_id
            LEFT JOIN insumos i ON i.id = a.insumo_id
            WHERE a.es_vigente = 1 AND a.concepto_id IS NOT NULL
            """
        ).fetchall()
        encontrados: list[tuple[int, dict]] = []
        for r in filas:
            ref = r["codigo"] or r["concepto_clave"]
            if not ref:
                continue
            texto_fila = _normalizar_busqueda(
                " ".join(
                    [
                        str(r["nombre"] or ""),
                        str(r["codigo"] or ""),
                        str(r["concepto_clave"] or ""),
                        str(r["concepto_descripcion"] or ""),
                    ]
                )
            )
            if tokens and not all(t in texto_fila for t in tokens):
                continue
            if tokens:
                score = sum(texto_fila.count(t) for t in tokens)
            else:
                score = 1
            clave = f"APU:{ref}"
            encontrados.append(
                (
                    score,
                    {
                        "clave": clave,
                        "descripcion": r["concepto_descripcion"] or r["nombre"] or ref,
                        "nombre_apu": r["nombre"] or ref,
                        "tipo": "auxiliar",
                        "unidad": r["concepto_unidad"] or "",
                        "familia": "apu_existente",
                        "subfamilia": None,
                        "fuente": "apu_existente",
                        "codigo_apu": r["codigo"],
                        "concepto_clave": r["concepto_clave"],
                        "aux_insumo_clave": r["aux_insumo_clave"],
                    },
                )
            )
        encontrados.sort(key=lambda par: (-par[0], str(par[1]["codigo_apu"] or "")))
        return [item for _, item in encontrados[:limite]]
    finally:
        con.close()


def resolver_referencia_apu(con_canonico: sqlite3.Connection, clave: Any) -> Optional[dict]:
    """Resuelve `APU:<codigo>` (o `APU:<clave_concepto>`) a un APU vigente."""
    if not es_clave_apu_auxiliar(clave):
        return None
    ref = str(clave).split(":", 1)[1].strip()
    if not ref:
        return None
    row = con_canonico.execute(
        """
        SELECT a.id, a.codigo, a.nombre, a.insumo_id, a.concepto_id,
               c.clave AS concepto_clave, c.descripcion AS concepto_descripcion,
               c.unidad AS concepto_unidad, i.clave AS aux_insumo_clave,
               i.tipo AS aux_insumo_tipo
        FROM apus a
        LEFT JOIN conceptos c ON c.id = a.concepto_id
        LEFT JOIN insumos i ON i.id = a.insumo_id
        WHERE a.es_vigente = 1 AND (a.codigo = ? OR c.clave = ?)
        ORDER BY CASE WHEN a.codigo = ? THEN 0 ELSE 1 END, a.id
        LIMIT 1
        """,
        (ref, ref, ref),
    ).fetchone()
    return dict(row) if row else None


def resolver_o_crear_insumo_auxiliar(con_prod: sqlite3.Connection, clave: Any) -> Optional[int]:
    """Devuelve el insumo_id auxiliar para una referencia `APU:<codigo>`.

    Si el APU ya tiene un insumo auxiliar vinculado, lo reutiliza. Si no,
    crea el insumo `tipo='auxiliar'` con clave `APU:<codigo>` y vincula el APU
    (`apus.insumo_id`), de modo que las vistas de costo expandan su estructura.
    Debe llamarse dentro de la transacción de promoción."""
    if not es_clave_apu_auxiliar(clave):
        return None
    apu = resolver_referencia_apu(con_prod, clave)
    if not apu:
        raise ValueError(f"APU auxiliar no encontrado o no vigente: {clave}")
    if apu.get("insumo_id"):
        row_ins = con_prod.execute(
            "SELECT id, tipo FROM insumos WHERE id = ?", (apu["insumo_id"],)
        ).fetchone()
        if row_ins and row_ins["tipo"] == "auxiliar":
            return int(row_ins["id"])
    clave_insumo = str(clave).strip()
    row_ins = con_prod.execute(
        "SELECT id, tipo FROM insumos WHERE clave = ?", (clave_insumo,)
    ).fetchone()
    if row_ins:
        if row_ins["tipo"] != "auxiliar":
            raise ValueError(
                f"La clave '{clave_insumo}' existe en insumos con tipo '{row_ins['tipo']}', no 'auxiliar'"
            )
        aux_id = int(row_ins["id"])
    else:
        descripcion = apu.get("nombre") or apu.get("concepto_descripcion") or str(clave)
        unidad = apu.get("concepto_unidad") or "pza"
        cur = con_prod.execute(
            """
            INSERT INTO insumos
            (clave, descripcion, tipo, unidad, es_canonico, factor_unidad_base,
             moneda, activo, notas, creado_en)
            VALUES (?, ?, 'auxiliar', ?, 0, 1, 'MXN', 1, ?, datetime('now'))
            """,
            (
                clave_insumo,
                descripcion,
                unidad,
                f"Insumo auxiliar vinculado al APU {apu.get('codigo') or apu.get('concepto_clave')}",
            ),
        )
        aux_id = int(cur.lastrowid)
    con_prod.execute(
        "UPDATE apus SET insumo_id = ? WHERE id = ?", (aux_id, apu["id"])
    )
    return aux_id


def generar_clave_concepto_provisional() -> str:
    """Genera la siguiente clave provisional PRE-XXXX disponible.

    Considera las claves existentes en canonico_lab.db, todas las emitidas en
    borradores del laboratorio (para no reutilizar PRE-XXXX ya promovidas) y,
    si existe, las ya presentes en la BD de produccion."""
    max_n = 0

    def _considerar(clave: Any) -> None:
        nonlocal max_n
        m = re.match(r"^PRE-(\d+)$", str(clave or "").strip())
        if m:
            max_n = max(max_n, int(m.group(1)))

    con = conectar_canonico_ro()
    try:
        for r in con.execute("SELECT clave FROM conceptos WHERE clave LIKE 'PRE-%'"):
            _considerar(r["clave"])
    finally:
        con.close()

    con_lab = conectar_laboratorio()
    try:
        for r in con_lab.execute(
            "SELECT clave_concepto FROM apu_borrador WHERE clave_concepto LIKE 'PRE-%'"
        ):
            _considerar(r["clave_concepto"])
    finally:
        con_lab.close()

    if PRODUCCION_DB.exists():
        try:
            con_prod = conectar_canonico_ro(str(PRODUCCION_DB))
            try:
                for r in con_prod.execute(
                    "SELECT clave FROM conceptos WHERE clave LIKE 'PRE-%'"
                ):
                    _considerar(r["clave"])
            finally:
                con_prod.close()
        except Exception:
            pass

    return f"PRE-{max_n + 1:04d}"


def buscar_insumos_catalogo(
    texto: str,
    limite: int = 50,
    tipo_opcional: Optional[str] = None,
    unidad_opcional: Optional[str] = None,
) -> list[dict]:
    """Busca insumos en canonico_lab.db por descripción/familia (solo lectura).
    NUNCA devuelve precios: el LLM no debe ver costos."""
    con = conectar_canonico_ro()
    try:
        sql = """
            SELECT i.clave, i.descripcion, i.tipo, i.unidad, i.familia,
                   i.subfamilia
            FROM insumos i
            WHERE i.activo = 1
        """
        params: list[Any] = []
        if texto and len(texto) >= 2:
            tokens = _construir_like_flexible(texto)
            columnas = ["i.descripcion", "i.familia", "i.subfamilia"]
            sql, params = _aplicar_like_flexible(sql, tokens, params, columnas)
        if tipo_opcional:
            if tipo_opcional == "herramienta":
                # El canónico no tiene tipo 'herramienta'; la herramienta menor
                # y porcentuales viven como 'servicio' (ej. HERR-MENOR).
                sql += " AND (i.tipo = 'servicio' OR i.descripcion LIKE '%herramienta%')"
            else:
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


def buscar_cuadrillas(limite: int = 50) -> list[dict]:
    """TODAS las cuadrillas activas; el filtrado por texto se hace en Python
    para no perderse cuadrillas por un LIMIT 10 prematuro."""
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT c.clave AS cuadrilla_clave, c.nombre AS cuadrilla_nombre,
                   c.pct_herramienta_menor, c.horas_jornada
            FROM cuadrillas c
            WHERE c.activo = 1
            ORDER BY c.nombre
            """
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def buscar_equipos(limite: int = 50) -> list[dict]:
    """TODOS los equipos activos; el filtrado por texto se hace en Python."""
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT e.clave AS equipo_clave, e.nombre AS equipo_nombre,
                   e.marca, e.modelo
            FROM equipos e
            WHERE e.activo = 1
            ORDER BY e.nombre
            """
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def filtrar_por_texto(items: list[dict], texto: str, columnas: list[str]) -> list[dict]:
    """Filtra una lista de diccionarios en Python (sin acentos, orden libre)."""
    if not items:
        return items
    tokens = _tokens_busqueda(texto) if texto and len(texto) >= 2 else []
    if not tokens:
        return items
    resultado = []
    for item in items:
        texto_combinado = _normalizar_busqueda(
            " ".join(str(item.get(c, "")) for c in columnas)
        )
        if all(tok in texto_combinado for tok in tokens):
            resultado.append(item)
    return resultado


def buscar_apu_similar_por_concepto(clave_concepto: str) -> Optional[dict]:
    """Devuelve el APU vigente de un concepto si existe (para uso como base).
    NUNCA devuelve precios: solo estructura (componentes, cantidades, rendimientos)."""
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT a.id, a.codigo, a.nombre, a.version, a.es_vigente
            FROM apus a
            JOIN conceptos c ON c.id = a.concepto_id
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


APUS_SIMILARES_CSV = LAB_DIR / "data" / "exports" / "apus_similares.csv"

# Columnas NO financieras que sí pueden exponerse al LLM (RAG estructural)
_COLUMNAS_RAG_SEGURAS = (
    "nivel_1",
    "grupo_tokens",
    "concepto_clave",
    "concepto_descripcion",
    "concepto_unidad",
    "paquete",
    "nivel_2",
    "apu_codigo",
    "apu_nombre",
    "apu_version",
    "region",
)


def buscar_apus_similares(concepto: str, limite: int = 5) -> list[dict]:
    """RAG de similitud: busca APUs análogos en data/exports/apus_similares.csv
    por coincidencia de tokens con el concepto del usuario.

    NUNCA devuelve columnas financieras (costo_directo, apu_precio_unitario,
    materiales, mano_obra, etc.). Solo estructura e identificación."""
    import csv

    if not APUS_SIMILARES_CSV.exists():
        return []
    tokens_consulta = set(_construir_like_flexible(concepto or ""))
    if not tokens_consulta:
        return []

    por_codigo: dict[str, dict] = {}
    try:
        with open(APUS_SIMILARES_CSV, "r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                texto = " ".join(str(row.get(c, "") or "") for c in (
                    "concepto_descripcion", "apu_nombre", "nivel_1", "nivel_2",
                    "grupo_tokens", "concepto_clave", "apu_codigo",
                )).lower()
                tokens_doc = set(re.findall(r"[a-z0-9áéíóúñ]+", texto))
                coincidencias = len(tokens_consulta & tokens_doc)
                if coincidencias == 0:
                    continue
                score = round(coincidencias / len(tokens_consulta), 3)
                item = {k: row.get(k) for k in _COLUMNAS_RAG_SEGURAS}
                item["score"] = score
                codigo = item.get("apu_codigo") or ""
                if codigo not in por_codigo or score > por_codigo[codigo]["score"]:
                    por_codigo[codigo] = item
    except Exception:
        return []

    resultados = sorted(por_codigo.values(), key=lambda x: x["score"], reverse=True)
    return resultados[:limite]


def obtener_estructura_apu_similar(clave_concepto: str, limite_lineas: int = 40) -> Optional[dict]:
    """Devuelve la estructura (componentes SIN PRECIOS) del APU vigente de un
    concepto en canonico_lab.db. Se usa como contexto RAG estructural."""
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT a.id, a.codigo, a.nombre, a.version, c.clave AS clave_concepto
            FROM apus a
            JOIN conceptos c ON c.id = a.concepto_id
            WHERE c.clave = ? AND a.es_vigente = 1
            ORDER BY a.version DESC
            LIMIT 1
            """,
            (clave_concepto,),
        )
        row = cur.fetchone()
        if not row:
            return None
        apu = dict(row)
        cur = con.execute(
            """
            SELECT l.orden, l.descripcion, l.modo_cantidad, l.cantidad, l.rendimiento,
                   l.unidad_rendimiento, l.factor_desperdicio,
                   i.clave AS insumo_clave, i.descripcion AS insumo_descripcion,
                   i.unidad AS insumo_unidad
            FROM apu_lineas l
            LEFT JOIN insumos i ON i.id = l.insumo_id
            WHERE l.apu_id = ?
            ORDER BY l.orden
            LIMIT ?
            """,
            (apu["id"], limite_lineas),
        )
        componentes = [dict(r) for r in cur.fetchall()]
        return {
            "apu_codigo": apu["codigo"],
            "apu_nombre": apu["nombre"],
            "apu_version": apu["version"],
            "clave_concepto": apu["clave_concepto"],
            "componentes": componentes,
        }
    finally:
        con.close()


def obtener_referencias_analogas(clave_concepto: str) -> dict[str, dict[str, float]]:
    """Devuelve valores típicos (promedio) de cantidad/rendimiento por clave de insumo
    a partir de APUs de conceptos del mismo nivel_3 en canonico_lab.db.
    Se usa para anti-outliers (0.33x-3.0x). NUNCA incluye precios ni costos."""
    con = conectar_canonico_ro()
    try:
        cur = con.execute(
            """
            SELECT i.clave AS clave,
                   AVG(CASE WHEN l.modo_cantidad = 'cantidad' THEN l.cantidad END) AS cantidad,
                   AVG(CASE WHEN l.modo_cantidad = 'rendimiento' THEN l.rendimiento END) AS rendimiento
            FROM conceptos c
            JOIN apus a ON a.concepto_id = c.id
            JOIN apu_lineas l ON l.apu_id = a.id
            JOIN insumos i ON i.id = l.insumo_id
            WHERE c.nivel_3 = (SELECT nivel_3 FROM conceptos WHERE clave = ?)
              AND c.clave != ?
              AND c.nivel_3 IS NOT NULL
            GROUP BY i.clave
            """,
            (clave_concepto, clave_concepto),
        )
        refs: dict[str, dict[str, float]] = {}
        for r in cur.fetchall():
            valores: dict[str, float] = {}
            if r["cantidad"] is not None and r["cantidad"] > 0:
                valores["cantidad"] = float(r["cantidad"])
            if r["rendimiento"] is not None and r["rendimiento"] > 0:
                valores["rendimiento"] = float(r["rendimiento"])
            if valores:
                refs[r["clave"]] = valores
        return refs
    finally:
        con.close()


def validar_clave_existe(clave: str, tabla: str = "insumos") -> bool:
    """Verifica si una clave existe en la tabla indicada de canonico_lab.db."""
    tablas_validas = {"insumos", "cuadrillas", "equipos", "apus"}
    if tabla not in tablas_validas:
        raise ValueError(f"Tabla no válida: {tabla}")
    con = conectar_canonico_ro()
    try:
        if tabla == "insumos":
            if es_clave_apu_auxiliar(clave):
                return resolver_referencia_apu(con, clave) is not None
            if es_clave_auxiliar_catalogo(clave):
                return resolver_referencia_auxiliar_catalogo(con, clave) is not None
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


# ---------------------------------------------------------------------------
# Escritura en laboratorio_apu.db
# ---------------------------------------------------------------------------

def crear_borrador_db(borrador: ApuBorradorDB) -> int:
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            """
            INSERT INTO apu_borrador
            (borrador_codigo, clave_concepto, sesion_id, proveedor_llm, modelo_llm,
             concepto, unidad, alcance, base_similar_id, rendimiento_ref_valor,
             rendimiento_ref_unidad, confianza_global, estado, payload_json,
             archivo_espejo, creado_en, actualizado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                borrador.borrador_codigo,
                borrador.clave_concepto,
                borrador.sesion_id,
                borrador.proveedor_llm,
                borrador.modelo_llm,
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


def listar_correcciones(borrador_id: int) -> list[dict]:
    """Devuelve las correcciones humanas registradas para un borrador (para /diff)."""
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            "SELECT * FROM apu_correccion WHERE borrador_id = ? ORDER BY creado_en ASC, id ASC",
            (borrador_id,),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def listar_eventos_borrador(borrador_id: int) -> list[dict]:
    """Devuelve la bitácora de eventos humanos de un borrador (para /estado)."""
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            "SELECT * FROM evento_bitacora WHERE borrador_id = ? ORDER BY creado_en ASC, id ASC",
            (borrador_id,),
        )
        return [dict(r) for r in cur.fetchall()]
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


# ---------------------------------------------------------------------------
# Bitácora unificada (único lugar que escribe en llm_bitacora)
# ---------------------------------------------------------------------------

_contador_paso_global = 0


def registrar_bitacora(
    sesion_id: str,
    evento: str,
    borrador_id: Optional[int] = None,
    paso: Optional[int] = None,
    nombre_tool: Optional[str] = None,
    args_json: Optional[str] = None,
    resultado_json: Optional[str] = None,
    prompt_enviado: Optional[str] = None,
    respuesta_cruda: Optional[str] = None,
) -> int:
    """Única función que escribe en llm_bitacora. Devuelve el paso asignado."""
    global _contador_paso_global
    if paso is None:
        _contador_paso_global += 1
        paso = _contador_paso_global
    con = conectar_laboratorio()
    try:
        con.execute(
            """
            INSERT INTO llm_bitacora
            (sesion_id, borrador_id, paso, evento, nombre_tool, args_json, resultado_json,
             prompt_enviado, respuesta_cruda, creado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sesion_id,
                borrador_id,
                paso,
                evento,
                nombre_tool,
                args_json,
                resultado_json,
                prompt_enviado,
                respuesta_cruda,
                ahora_iso(),
            ),
        )
        con.commit()
        return paso
    finally:
        con.close()


def registrar_evento(
    evento: str,
    actor: Optional[str] = None,
    borrador_id: Optional[int] = None,
    borrador_codigo: Optional[str] = None,
    sesion_id: Optional[str] = None,
    detalle: Optional[Any] = None,
) -> int:
    """Registra un evento humano (aprobación, rechazo, promoción, revisión, importación)
    en evento_bitacora (A-02). Devuelve el id del registro."""
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            """
            INSERT INTO evento_bitacora
            (sesion_id, borrador_id, borrador_codigo, evento, actor, detalle_json, creado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sesion_id,
                borrador_id,
                borrador_codigo,
                evento,
                actor,
                json.dumps(detalle, ensure_ascii=False) if detalle is not None else None,
                ahora_iso(),
            ),
        )
        con.commit()
        return cur.lastrowid
    finally:
        con.close()


def obtener_insumos_pendientes(borrador_id: int) -> list[dict]:
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            "SELECT * FROM insumo_pendiente WHERE borrador_id = ? AND estado = 'pendiente'",
            (borrador_id,),
        )
        return [dict(r) for r in cur.fetchall()]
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


def generar_id_temporal_pendiente(sesion_id: str, inicio: int = 1) -> str:
    """Devuelve el siguiente id_temporal libre tmp-<sesion>-NNN."""
    con = conectar_laboratorio()
    try:
        n = max(inicio, 1)
        while True:
            candidato = f"tmp-{sesion_id}-{n:03d}"
            existe = con.execute(
                "SELECT 1 FROM insumo_pendiente WHERE id_temporal = ?", (candidato,)
            ).fetchone()
            if not existe:
                return candidato
            n += 1
    finally:
        con.close()


def asociar_insumos_pendientes_sesion(sesion_id: str, borrador_id: int) -> int:
    """Asocia al borrador los insumos propuestos durante su generación.

    Las tools se ejecutan antes de que exista el borrador en BD, por lo que
    insumo_pendiente se crea con borrador_id NULL y se enlaza al persistirlo."""
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            """
            UPDATE insumo_pendiente
            SET borrador_id = ?, actualizado_en = ?
            WHERE sesion_id = ? AND borrador_id IS NULL
            """,
            (borrador_id, ahora_iso(), sesion_id),
        )
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def listar_insumos_pendientes(
    borrador_id: Optional[int] = None,
    estado: Optional[str] = "pendiente",
) -> list[dict]:
    """Lista insumos pendientes (de un borrador o de todo el laboratorio)."""
    con = conectar_laboratorio()
    try:
        sql = "SELECT * FROM insumo_pendiente WHERE 1=1"
        params: list[Any] = []
        if borrador_id is not None:
            sql += " AND borrador_id = ?"
            params.append(borrador_id)
        if estado:
            sql += " AND estado = ?"
            params.append(estado)
        sql += " ORDER BY creado_en ASC, id_temporal ASC"
        return [dict(r) for r in con.execute(sql, params).fetchall()]
    finally:
        con.close()


def resolver_insumo_pendiente(
    id_temporal: str,
    clave_oficial: str,
    estado: str = "aprobado",
) -> dict:
    """Asigna una clave oficial a un insumo temporal y lo marca resuelto.

    Actualiza el insumo_pendiente y, si el borrador asociado lo usa, reemplaza
    id_temporal por la clave oficial en su payload_json."""
    if estado not in ("aprobado", "fusionado", "descartado"):
        raise ValueError(f"Estado inválido para insumo pendiente: {estado}")
    if not clave_oficial:
        raise ValueError("clave_oficial es obligatoria")
    if not validar_clave_existe(clave_oficial, "insumos"):
        # También puede ser una cuadrilla o equipo
        if not (
            validar_clave_existe(clave_oficial, "cuadrillas")
            or validar_clave_existe(clave_oficial, "equipos")
        ):
            raise ValueError(f"La clave oficial '{clave_oficial}' no existe en el catálogo canónico")

    con = conectar_laboratorio()
    try:
        row = con.execute(
            "SELECT * FROM insumo_pendiente WHERE id_temporal = ?", (id_temporal,)
        ).fetchone()
        if not row:
            raise ValueError(f"Insumo pendiente no encontrado: {id_temporal}")
        ahora = ahora_iso()
        con.execute(
            """
            UPDATE insumo_pendiente
            SET clave_oficial_asignada = ?, estado = ?, actualizado_en = ?
            WHERE id_temporal = ?
            """,
            (clave_oficial, estado, ahora, id_temporal),
        )

        payload_actualizado = False
        if row["borrador_id"]:
            clave_previa = row["clave_oficial_asignada"]
            brow = con.execute(
                "SELECT * FROM apu_borrador WHERE id = ?", (row["borrador_id"],)
            ).fetchone()
            if brow and brow["payload_json"]:
                payload = json.loads(brow["payload_json"])
                cambios = 0
                for comp in payload.get("componentes", []):
                    coincide = comp.get("id_temporal") == id_temporal
                    if (
                        not coincide
                        and clave_previa
                        and comp.get("clave") == clave_previa
                        and comp.get("tipo") == row["tipo"]
                    ):
                        # Reasignación de una clave ya resuelta previamente
                        coincide = True
                    if coincide:
                        comp["id_temporal"] = None
                        comp["clave"] = clave_oficial
                        if es_clave_apu_auxiliar(clave_oficial) or es_clave_auxiliar_catalogo(clave_oficial):
                            comp["tipo"] = "auxiliar"
                        cambios += 1
                if cambios:
                    con.execute(
                        "UPDATE apu_borrador SET payload_json = ?, actualizado_en = ? WHERE id = ?",
                        (json.dumps(payload, ensure_ascii=False, indent=2), ahora, row["borrador_id"]),
                    )
                    payload_actualizado = True
        con.commit()
        return {
            "id_temporal": id_temporal,
            "clave_oficial": clave_oficial,
            "estado": estado,
            "payload_actualizado": payload_actualizado,
        }
    finally:
        con.close()


def actualizar_payload_borrador(
    borrador_codigo: str,
    payload: dict,
    confianza_global: Optional[float] = None,
) -> None:
    """Persiste un payload revisado (validado por quien llama) en apu_borrador."""
    con = conectar_laboratorio()
    try:
        ahora = ahora_iso()
        if confianza_global is None:
            con.execute(
                "UPDATE apu_borrador SET payload_json = ?, actualizado_en = ? WHERE borrador_codigo = ?",
                (json.dumps(payload, ensure_ascii=False, indent=2), ahora, borrador_codigo),
            )
        else:
            con.execute(
                "UPDATE apu_borrador SET payload_json = ?, confianza_global = ?, actualizado_en = ? "
                "WHERE borrador_codigo = ?",
                (
                    json.dumps(payload, ensure_ascii=False, indent=2),
                    confianza_global,
                    ahora,
                    borrador_codigo,
                ),
            )
        con.commit()
    finally:
        con.close()


def obtener_sesion_actual() -> str:
    """Devuelve un ID de sesión basado en fecha/hora."""
    return datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")


def resolver_insumo_id(
    con_canonico: sqlite3.Connection,
    clave: Optional[str],
    tipo: Optional[str],
) -> Optional[int]:
    """Dada una clave, devuelve el insumo_id en canonico_lab.db (insumos, cuadrillas o equipos)."""
    if not clave:
        return None
    if es_clave_apu_auxiliar(clave):
        apu = resolver_referencia_apu(con_canonico, clave)
        if apu and apu.get("insumo_id"):
            return int(apu["insumo_id"])
        return None
    if es_clave_auxiliar_catalogo(clave):
        row = con_canonico.execute(
            "SELECT id FROM insumos WHERE clave = ? AND activo = 1 LIMIT 1",
            (str(clave).strip(),),
        ).fetchone()
        return int(row["id"]) if row else None
    cur = con_canonico.execute(
        "SELECT id FROM insumos WHERE clave = ? AND activo = 1 LIMIT 1",
        (clave,),
    )
    row = cur.fetchone()
    if row:
        return row["id"]
    cur = con_canonico.execute(
        "SELECT id FROM cuadrillas WHERE clave = ? AND activo = 1 LIMIT 1",
        (clave,),
    )
    row = cur.fetchone()
    if row:
        return row["id"]
    cur = con_canonico.execute(
        "SELECT id FROM equipos WHERE clave = ? AND activo = 1 LIMIT 1",
        (clave,),
    )
    row = cur.fetchone()
    if row:
        return row["id"]
    return None


def validar_claves_borrador(
    borrador: dict,
    con_canonico: sqlite3.Connection,
) -> list[str]:
    """Valida que todos los componentes tengan clave valida en canonico
    o id_temporal resuelto. Devuelve lista de errores."""
    errores: list[str] = []
    payload = json.loads(borrador["payload_json"])
    componentes = payload.get("componentes", [])
    for i, comp in enumerate(componentes):
        clave = comp.get("clave")
        id_temporal = comp.get("id_temporal")
        if not clave and not id_temporal:
            errores.append(
                f"Componente {i+1} ('{comp.get('descripcion','')}'): sin clave oficial ni id_temporal"
            )
            continue
        if not clave and id_temporal:
            errores.append(
                f"Componente {i+1} ('{comp.get('descripcion','')}'): id_temporal '{id_temporal}' sin clave oficial asignada (use /resolver)"
            )
            continue
        if clave and es_clave_apu_auxiliar(clave):
            if comp.get("tipo") != "auxiliar":
                errores.append(
                    f"Componente {i+1} ('{comp.get('descripcion','')}'): la clave '{clave}' referencia un APU auxiliar y requiere tipo='auxiliar'"
                )
            elif not resolver_referencia_apu(con_canonico, clave):
                errores.append(
                    f"Componente {i+1} ('{comp.get('descripcion','')}'): APU auxiliar '{clave}' no existe o no está vigente"
                )
            continue
        if clave and es_clave_auxiliar_catalogo(clave):
            if comp.get("tipo") != "auxiliar":
                errores.append(
                    f"Componente {i+1} ('{comp.get('descripcion','')}'): la clave '{clave}' referencia un auxiliar de catálogo y requiere tipo='auxiliar'"
                )
            elif not resolver_referencia_auxiliar_catalogo(con_canonico, clave):
                errores.append(
                    f"Componente {i+1} ('{comp.get('descripcion','')}'): auxiliar de catálogo '{clave}' no existe o no tiene precio"
                )
            continue
        if clave and not resolver_insumo_id(con_canonico, clave, comp.get("tipo")):
            errores.append(
                f"Componente {i+1} ('{comp.get('descripcion','')}'): clave '{clave}' no existe en la BD canónica"
            )
    return errores
