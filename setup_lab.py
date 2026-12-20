import sqlite3
import shutil
import os
import csv
import re
from collections import defaultdict

DB_ORIGEN = r'C:\Pontem_dev\costeo\costos_canonico.db'
LAB_DIR = r'C:\Pontem_dev\PU_LAB'
DB_LAB = os.path.join(LAB_DIR, 'canonico_lab.db')
DATA_DIR = os.path.join(LAB_DIR, 'data')

os.makedirs(DATA_DIR, exist_ok=True)

# ----------------------------------------------------------------
# 1. Clonar la BD canónica a la BD aislada de pruebas del lab
# ----------------------------------------------------------------
if os.path.exists(DB_LAB):
    os.remove(DB_LAB)
shutil.copy2(DB_ORIGEN, DB_LAB)
print(f"[OK] BD clonada: {DB_LAB}")

con = sqlite3.connect(DB_LAB)
con.row_factory = sqlite3.Row
cur = con.cursor()

# ----------------------------------------------------------------
# CSV 1: Conceptos SIN APU vigente (ni desglose de insumos)
# Son los candidatos a que el sistema arme un borrador de APU.
# ----------------------------------------------------------------
cur.execute('''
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
    c.precio_unitario_manual,
    c.precio_unitario_publicado,
    c.publicado_en,
    c.nota_publicado,
    c.notas,
    v.origen_precio,
    v.precio_unitario AS pu_actual
FROM conceptos c
LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
LEFT JOIN v_concepto_pu v ON v.concepto_id = c.id
WHERE c.activo = 1
  AND a.id IS NULL
ORDER BY c.paquete, c.nivel_1, c.nivel_2, c.clave
''')
rows = cur.fetchall()
csv1 = os.path.join(DATA_DIR, 'conceptos_sin_apu.csv')
with open(csv1, 'w', newline='', encoding='utf-8') as f:
    w = csv.writer(f)
    w.writerow([d[0] for d in cur.description])
    for r in rows:
        w.writerow([r[k] for k in r.keys()])
print(f"[OK] CSV 1 conceptos sin APU: {csv1}  ({len(rows)} conceptos)")

# ----------------------------------------------------------------
# CSV 2: APUs similares
# Agrupa APUs por rubro (nivel_1) y por "familia textual" (primeros
# tokens significativos de la descripcion normalizada), para identificar
# clusters de APUs que comparten patron y pueden usarse como plantilla
# al armar borradores de conceptos nuevos.
# ----------------------------------------------------------------
def tokens_normalizados(texto):
    if not texto:
        return []
    t = texto.lower()
    t = re.sub(r'[^a-z0-9\s]', ' ', t)
    toks = [x for x in t.split() if len(x) > 2]
    # stop words simples de construccion
    stop = {'con','para','por','del','de','la','las','los','el','en','y','a','o','sin','cm','mm','m2','m3','ml','pza','kg','lt'}
    return [x for x in toks if x not in stop]

cur.execute('''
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
    a.region,
    r.costo_directo,
    r.precio_unitario AS apu_pu,
    r.materiales,
    r.mano_obra,
    r.equipos,
    r.auxiliares,
    r.servicios,
    r.otros
FROM apus a
JOIN conceptos c ON c.id = a.concepto_id
JOIN v_apu_resumen r ON r.apu_id = a.id
WHERE c.activo = 1
  AND a.es_vigente = 1
  AND COALESCE(r.costo_directo, 0) > 0
ORDER BY c.nivel_1, c.descripcion
''')
apus = cur.fetchall()

# clave de grupo = (nivel_1, primeros 2 tokens significativos)
grupos = defaultdict(list)
for r in apus:
    toks = tokens_normalizados(r['concepto_descripcion'])
    clave_grupo = (r['nivel_1'] or 'SIN_RUBRO', tuple(toks[:2]))
    grupos[clave_grupo].append(dict(r))

# Solo conservar grupos con mas de un APU (estos son los "similares")
similares = [(k, v) for k, v in grupos.items() if len(v) > 1]
similares.sort(key=lambda kv: (kv[0][0], -len(kv[1])))

csv2 = os.path.join(DATA_DIR, 'apus_similares.csv')
with open(csv2, 'w', newline='', encoding='utf-8') as f:
    w = csv.writer(f)
    w.writerow([
        'nivel_1','grupo_tokens','concepto_clave','concepto_descripcion',
        'concepto_unidad','paquete','nivel_2','apu_codigo','apu_nombre',
        'apu_version','region','costo_directo','apu_precio_unitario',
        'materiales','mano_obra','equipos','auxiliares','servicios','otros',
        'total_apus_en_grupo'
    ])
    for (nivel, toks), items in similares:
        grupo_str = ' '.join(toks)
        n = len(items)
        for it in items:
            w.writerow([
                nivel, grupo_str, it['concepto_clave'], it['concepto_descripcion'],
                it['concepto_unidad'], it['paquete'], it['nivel_2'],
                it['apu_codigo'], it['apu_nombre'], it['apu_version'],
                it['region'], it['costo_directo'], it['apu_pu'],
                it['materiales'], it['mano_obra'], it['equipos'],
                it['auxiliares'], it['servicios'], it['otros'], n
            ])
print(f"[OK] CSV 2 APUs similares: {csv2}  ({len(similares)} grupos, {sum(len(v) for _,v in similares)} APUs)")

con.close()
print("\nListo. Archivos en", DATA_DIR)
