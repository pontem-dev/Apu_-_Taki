"""
setup_lab.py
============
Sincroniza el laboratorio APU con la base canónica de producción:

1. Clona `C:\\Pontem_dev\\costeo\\costos_canonico.db` -> `canonico_lab.db`
   (solo lectura, incluyendo todas las tablas y vistas nuevas).
2. Regenera `data/exports/apus_similares.csv` con todos los APUs vigentes,
   SIN columnas financieras.
3. Regenera `data/exports/conceptos_sin_apu.csv` (conceptos activos sin APU,
   excluyendo OCR, cancelería y descripciones < 25 caracteres).
4. Crea `data/exports/cola_grupo_c.csv` con los remanentes de
   CATALOGO_CONSOLIDADO_2026.xlsx y del catálogo ACUEDUCTO CUCHILLO II TRAMO 3,
   priorizando descripciones > 60 caracteres.

Uso:
    python setup_lab.py
"""

from __future__ import annotations

import csv
import os
import re
import sqlite3
from collections import defaultdict

DB_ORIGEN = r"C:\Pontem_dev\costeo\costos_canonico.db"
LAB_DIR = r"C:\Pontem_dev\PU_LAB"
DB_LAB = os.path.join(LAB_DIR, "canonico_lab.db")
DATA_DIR = os.path.join(LAB_DIR, "data")
EXPORTS_DIR = os.path.join(DATA_DIR, "exports")

os.makedirs(EXPORTS_DIR, exist_ok=True)

FUENTE_CONSOLIDADO = "CATALOGO_CONSOLIDADO_2026.xlsx"
FUENTE_ACUEDUCTO = "616304363-Catalogo-de-Conceptos-ACUEDUCTO-CUCHILLO-II-TRAMO-3.pdf"
FUENTES_GRUPO_C = (FUENTE_CONSOLIDADO, FUENTE_ACUEDUCTO)
FUENTES_EXCLUIDAS_SIN_APU = ("OCR_SOLO_CONCEPTOS", "OCR_CATALAGO_2026", "OCR_CATALOGO_2026")
LONGITUD_MIN_CONCEPTOS_SIN_APU = 25
LONGITUD_PRIORITARIA_GRUPO_C = 60


def clonar_canonico(destino: str = DB_LAB, origen: str = DB_ORIGEN) -> None:
    """Copia consistente (backup API) de producción al clon aislado del lab."""
    if not os.path.exists(origen):
        raise FileNotFoundError(f"No existe la BD canónica: {origen}")
    for sufijo in ("", "-wal", "-shm", "-journal"):
        ruta = destino + sufijo
        if os.path.exists(ruta):
            try:
                os.remove(ruta)
            except PermissionError:
                # Si hay un proceso con la BD abierta, sqlite backup sobreescribe
                # el archivo principal; los -wal/-shm se limpian al reconectar.
                pass
    src = sqlite3.connect(f"file:{origen.replace(os.sep, '/')}?mode=ro", uri=True)
    dst = sqlite3.connect(destino)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    print(f"[OK] BD clonada: {destino}")


def tokens_normalizados(texto: str) -> list[str]:
    if not texto:
        return []
    t = texto.lower()
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    toks = [x for x in t.split() if len(x) > 2]
    stop = {
        "con", "para", "por", "del", "de", "la", "las", "los", "el", "en", "y",
        "a", "o", "sin", "cm", "mm", "m2", "m3", "ml", "pza", "kg", "lt", "mts",
        "mt",
    }
    return [x for x in toks if x not in stop]


def generar_apus_similares(cur: sqlite3.Cursor, ruta_csv: str) -> int:
    """CSV RAG de APUs vigentes; columnas estrictamente NO financieras."""
    cur.execute(
        """
        SELECT
            c.clave AS concepto_clave,
            c.descripcion AS concepto_descripcion,
            c.unidad AS concepto_unidad,
            c.paquete,
            c.nivel_1,
            c.nivel_2,
            a.codigo AS apu_codigo,
            a.nombre AS apu_nombre,
            a.version AS apu_version,
            a.region
        FROM apus a
        JOIN conceptos c ON c.id = a.concepto_id
        WHERE c.activo = 1
          AND a.es_vigente = 1
        ORDER BY c.nivel_1, c.descripcion, a.id
        """
    )
    apus = cur.fetchall()
    grupos: dict[tuple, list[sqlite3.Row]] = defaultdict(list)
    for r in apus:
        toks = tokens_normalizados(r["concepto_descripcion"])
        clave_grupo = (r["nivel_1"] or "SIN_RUBRO", tuple(toks[:2]))
        grupos[clave_grupo].append(r)

    columnas = [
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
        "total_apus_en_grupo",
    ]
    total = 0
    with open(ruta_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(columnas)
        for (nivel, toks), items in sorted(grupos.items(), key=lambda kv: (str(kv[0][0]), -len(kv[1]))):
            grupo_str = " ".join(toks)
            n = len(items)
            for it in items:
                w.writerow(
                    [
                        nivel,
                        grupo_str,
                        it["concepto_clave"],
                        it["concepto_descripcion"],
                        it["concepto_unidad"],
                        it["paquete"],
                        it["nivel_2"],
                        it["apu_codigo"],
                        it["apu_nombre"],
                        it["apu_version"],
                        it["region"],
                        n,
                    ]
                )
                total += 1
    print(f"[OK] CSV apus_similares (sin columnas financieras): {ruta_csv}  ({total} APUs vigentes)")
    return total


def generar_conceptos_sin_apu(cur: sqlite3.Cursor, ruta_csv: str) -> int:
    """Conceptos activos sin APU, excluyendo OCR, cancelería y textos cortos."""
    marcas = ",".join("?" for _ in FUENTES_EXCLUIDAS_SIN_APU)
    sql = f"""
        SELECT
            c.clave AS concepto_clave,
            c.descripcion AS concepto_descripcion,
            c.unidad AS concepto_unidad,
            c.paquete,
            c.nivel_1,
            c.nivel_2,
            c.nivel_3,
            c.nivel_4,
            c.aplicacion,
            c.procedencia,
            c.fuente,
            LENGTH(TRIM(c.descripcion)) AS longitud_descripcion
        FROM conceptos c
        LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
        WHERE c.activo = 1
          AND a.id IS NULL
          AND COALESCE(c.fuente, '') NOT IN ({marcas})
          AND NOT EXISTS (
              SELECT 1 FROM canceleria_items ci WHERE ci.clave_concepto = c.clave
          )
          AND LENGTH(TRIM(c.descripcion)) >= ?
        ORDER BY c.paquete, c.nivel_1, c.nivel_2, c.clave
    """
    cur.execute(sql, (*FUENTES_EXCLUIDAS_SIN_APU, LONGITUD_MIN_CONCEPTOS_SIN_APU))
    rows = cur.fetchall()
    with open(ruta_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow([d[0] for d in cur.description])
        for r in rows:
            w.writerow([r[k] for k in r.keys()])
    print(f"[OK] CSV conceptos_sin_apu: {ruta_csv}  ({len(rows)} conceptos)")
    return len(rows)


def generar_cola_grupo_c(cur: sqlite3.Cursor, ruta_csv: str) -> int:
    """Cola de conceptos remanentes Grupo C (CONSOLIDADO 2026 + ACUEDUCTO)."""
    marcas = ",".join("?" for _ in FUENTES_GRUPO_C)
    cur.execute(
        f"""
        SELECT
            c.clave AS concepto_clave,
            c.descripcion AS concepto_descripcion,
            c.unidad AS concepto_unidad,
            c.paquete,
            c.nivel_1,
            c.nivel_2,
            c.nivel_3,
            c.nivel_4,
            c.aplicacion,
            c.procedencia,
            c.fuente,
            LENGTH(TRIM(c.descripcion)) AS longitud_descripcion
        FROM conceptos c
        LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
        WHERE c.activo = 1
          AND a.id IS NULL
          AND c.fuente IN ({marcas})
        ORDER BY c.fuente, c.clave
        """,
        FUENTES_GRUPO_C,
    )
    rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        r["prioridad"] = 1 if (r["longitud_descripcion"] or 0) > LONGITUD_PRIORITARIA_GRUPO_C else 0
        r["grupo_fuente"] = "CONSOLIDADO_2026" if r["fuente"] == FUENTE_CONSOLIDADO else "ACUEDUCTO_CUCHILLO_II_T3"
    orden_fuente = {"CONSOLIDADO_2026": 0, "ACUEDUCTO_CUCHILLO_II_T3": 1}
    rows.sort(
        key=lambda r: (
            -r["prioridad"],
            orden_fuente.get(r["grupo_fuente"], 9),
            r["paquete"] or "",
            r["concepto_clave"],
        )
    )
    columnas = [
        "prioridad",
        "grupo_fuente",
        "concepto_clave",
        "concepto_descripcion",
        "concepto_unidad",
        "paquete",
        "nivel_1",
        "nivel_2",
        "nivel_3",
        "nivel_4",
        "aplicacion",
        "procedencia",
        "fuente",
        "longitud_descripcion",
    ]
    with open(ruta_csv, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=columnas)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in columnas})
    conteo_por_grupo = defaultdict(int)
    for r in rows:
        conteo_por_grupo[r["grupo_fuente"]] += 1
    priorizadas = sum(1 for r in rows if r["prioridad"] == 1)
    print(
        f"[OK] CSV cola_grupo_c: {ruta_csv}  ({len(rows)} conceptos: "
        f"{dict(conteo_por_grupo)}, {priorizadas} con descripción > {LONGITUD_PRIORITARIA_GRUPO_C} chars)"
    )
    return len(rows)


def main() -> None:
    clonar_canonico()
    con = sqlite3.connect(DB_LAB)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    try:
        generar_apus_similares(cur, os.path.join(EXPORTS_DIR, "apus_similares.csv"))
        generar_conceptos_sin_apu(cur, os.path.join(EXPORTS_DIR, "conceptos_sin_apu.csv"))
        generar_cola_grupo_c(cur, os.path.join(EXPORTS_DIR, "cola_grupo_c.csv"))
        n_con = con.execute("SELECT COUNT(*) FROM conceptos WHERE activo=1").fetchone()[0]
        n_apus = con.execute("SELECT COUNT(*) FROM apus WHERE es_vigente=1").fetchone()[0]
        n_aux = con.execute("SELECT COUNT(*) FROM apus WHERE es_vigente=1 AND insumo_id IS NOT NULL").fetchone()[0]
        n_canc = con.execute("SELECT COUNT(*) FROM canceleria_items").fetchone()[0]
        print(
            f"[OK] Clon sincronizado: {n_con} conceptos activos, {n_apus} APUs vigentes "
            f"({n_aux} ligados a insumo auxiliar), {n_canc} partidas de cancelería"
        )
    finally:
        con.close()
    print("\nListo. Archivos en", EXPORTS_DIR)


if __name__ == "__main__":
    main()
