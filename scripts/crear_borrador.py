"""
crear_borrador.py

Genera un borrador de APU (estado borrador_ia) para un concepto que no tiene APU,
usando como base los datos de canonico_lab.db y, cuando existe, un APU similar
de mismo nivel_1 como plantilla de estructura (cuadrilla, unidad, criterio de
aplicacion).

Uso:
    python scripts\\crear_borrador.py PRE-0023
    python scripts\\crear_borrador.py PRE-0023 --salida data\\borradores\\BR-PRE-0023.json

El borrador se guarda en data/borradores/ con nombre BR-<clave>.json por defecto.
"""

import sqlite3
import json
import os
import sys
from datetime import datetime, timezone

DB = r"C:\Pontem_dev\PU_LAB\canonico_lab.db"
BORRADORES_DIR = r"C:\Pontem_dev\PU_LAB\data\borradores"


def obtener_concepto(cur, clave):
    cur.execute("""
        SELECT c.id, c.clave, c.descripcion, c.unidad, c.paquete,
               c.nivel_1, c.nivel_2, c.nivel_3, c.nivel_4,
               c.aplicacion, c.procedencia, c.precio_unitario_manual,
               c.precio_unitario_publicado,
               v.origen_precio, v.precio_unitario AS pu_actual
        FROM conceptos c
        LEFT JOIN v_concepto_pu v ON v.concepto_id = c.id
        WHERE c.clave = ?
    """, (clave,))
    return cur.fetchone()


def ya_tiene_apu(cur, concepto_id):
    cur.execute("""
        SELECT COUNT(*) FROM apus
        WHERE concepto_id = ? AND es_vigente = 1
    """, (concepto_id,))
    return cur.fetchone()[0] > 0


def buscar_apu_similar(cur, nivel_1, descripcion, excluir_clave=None):
    """
    Busca un APU vigente del mismo nivel_1 cuya descripcion comparta tokens
    con la descripcion del concepto objetivo. Devuelve el primero como plantilla.
    """
    import re
    stop = {'con','para','por','del','de','la','las','los','el','en','y','a','o',
            'sin','cm','mm','m2','m3','ml','pza','kg','lt','mts','mt','incluye'}
    def toks(t):
        t = (t or '').lower()
        t = re.sub(r'[^a-z0-9\s]', ' ', t)
        return [x for x in t.split() if len(x) > 2 and x not in stop]

    objetivo = set(toks(descripcion))
    if not objetivo or not nivel_1:
        return None

    cur.execute("""
        SELECT c.clave, c.descripcion, c.unidad, a.codigo, a.nombre,
               r.costo_directo, r.precio_unitario, r.materiales, r.mano_obra,
               r.equipos, r.auxiliares, r.servicios, r.otros
        FROM apus a
        JOIN conceptos c ON c.id = a.concepto_id
        JOIN v_apu_resumen r ON r.apu_id = a.id
        WHERE c.activo = 1 AND a.es_vigente = 1
          AND (c.nivel_1 = ? OR ? IS NULL)
          AND COALESCE(r.costo_directo, 0) > 0
    """, (nivel_1, nivel_1))

    mejor = None
    mejor_score = 0
    for row in cur.fetchall():
        if row['clave'] == excluir_clave:
            continue
        cand = set(toks(row['descripcion']))
        inter = len(objetivo & cand)
        if inter > mejor_score:
            mejor_score = inter
            mejor = dict(row)
    return mejor if mejor_score > 0 else None


def armar_borrador(concepto, apu_similar):
    ahora = datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')
    borrador = {
        "borrador_id": f"BR-{concepto['clave']}-{ahora[:10].replace('-','')}",
        "concepto": {
            "clave": concepto['clave'],
            "descripcion": concepto['descripcion'],
            "unidad": concepto['unidad'],
            "paquete": concepto['paquete'],
            "nivel_1": concepto['nivel_1'],
            "nivel_2": concepto['nivel_2'],
            "nivel_3": concepto['nivel_3'],
            "nivel_4": concepto['nivel_4'],
            "aplicacion": concepto['aplicacion'],
            "procedencia": concepto['procedencia'],
        },
        "pu_actual": concepto['pu_actual'],
        "origen_precio": concepto['origen_precio'],
        "origen": "concepto_sin_apu",
        "estado": "borrador_ia",
        "creado_en": ahora,
        "plantilla_usada": apu_similar['clave'] if apu_similar else None,
        "desglose_propuesto": [],
        "totales_estimados": {
            "materiales": 0, "mano_obra": 0, "equipos": 0,
            "auxiliares": 0, "servicios": 0, "otros": 0,
            "costo_directo": 0, "pu_estimado": None
        },
        "feedback": None
    }
    return borrador


def main():
    if len(sys.argv) < 2:
        print("Uso: python scripts\\crear_borrador.py <clave_concepto> [--salida <ruta.json>]")
        sys.exit(2)

    clave = sys.argv[1]
    salida = None
    if "--salida" in sys.argv:
        i = sys.argv.index("--salida")
        salida = sys.argv[i + 1]

    os.makedirs(BORRADORES_DIR, exist_ok=True)

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    concepto = obtener_concepto(cur, clave)
    if not concepto:
        print(f"[ERROR] Concepto no encontrado: {clave}")
        con.close()
        sys.exit(1)

    if ya_tiene_apu(cur, concepto['id']):
        print(f"[INFO] El concepto {clave} ya tiene APU vigente. No se crea borrador.")
        con.close()
        sys.exit(0)

    apu_similar = buscar_apu_similar(cur, concepto['nivel_1'], concepto['descripcion'], excluir_clave=clave)
    con.close()

    borrador = armar_borrador(dict(concepto), apu_similar)

    if apu_similar:
        print(f"[OK] Plantilla similar encontrada: {apu_similar['clave']} ({apu_similar['descripcion'][:60]}...)")
    else:
        print("[INFO] No se encontro APU similar de mismo rubro; borrador sin plantilla.")

    if salida:
        ruta = salida
    else:
        os.makedirs(BORRADORES_DIR, exist_ok=True)
        ruta = os.path.join(BORRADORES_DIR, f"BR-{clave}.json")

    with open(ruta, 'w', encoding='utf-8') as f:
        json.dump(borrador, f, ensure_ascii=False, indent=2)

    print(f"[OK] Borrador guardado: {ruta}")
    print(f"     estado = {borrador['estado']}  |  plantilla = {borrador['plantilla_usada'] or '(ninguna)'}")


if __name__ == "__main__":
    main()
