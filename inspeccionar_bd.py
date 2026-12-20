import sqlite3
import json
import os

DB_ORIGEN = r'C:\Pontem_dev\costeo\costos_canonico.db'

con = sqlite3.connect(DB_ORIGEN)
con.row_factory = sqlite3.Row
cur = con.cursor()

print("=== CONTEOS CLAVE ===")
for t in ['esquema_meta','conceptos','apus','apu_lineas','insumos','insumo_precios',
          'cuadrillas','categorias_mo','equipos','concepto_alias','canceleria_items']:
    try:
        cur.execute(f'SELECT COUNT(*) FROM {t}')
        print(f"{t:30s} -> {cur.fetchone()[0]}")
    except Exception as e:
        print(f"{t:30s} -> ERROR {e}")

print("\n=== METADATOS ESQUEMA ===")
cur.execute('SELECT clave, valor FROM esquema_meta')
for row in cur.fetchall():
    print(f"  {row['clave']}: {row['valor']}")

print("\n=== CONCEPTOS ACTIVOS: CON/SIN APU VIGENTE ===")
cur.execute('''
SELECT COUNT(*) c_total,
       SUM(CASE WHEN a.id IS NOT NULL THEN 1 ELSE 0 END) c_con_apu,
       SUM(CASE WHEN a.id IS NULL THEN 1 ELSE 0 END) c_sin_apu
FROM conceptos c
LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
WHERE c.activo = 1
''')
r = cur.fetchone()
print(f"  total activos   : {r['c_total']}")
print(f"  con APU vigente : {r['c_con_apu']}")
print(f"  sin APU         : {r['c_sin_apu']}")

print("\n=== ORIGEN DEL PU (conceptos activos) ===")
cur.execute('''
SELECT v.origen_precio, COUNT(*) n
FROM v_concepto_pu v
JOIN conceptos c ON c.id = v.concepto_id
WHERE c.activo = 1
GROUP BY v.origen_precio
ORDER BY n DESC
''')
for row in cur.fetchall():
    print(f"  {row['origen_precio']:20s} -> {row['n']}")

print("\n=== CONCEPTOS SIN APU (muestra 60) ===")
cur.execute('''
SELECT c.clave, c.descripcion, c.unidad, c.paquete, c.nivel_1, c.nivel_2,
       c.precio_unitario_manual, c.precio_unitario_publicado
FROM conceptos c
LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
WHERE c.activo = 1 AND a.id IS NULL
ORDER BY c.paquete, c.nivel_1, c.nivel_2, c.clave
LIMIT 60
''')
print(f"  {'clave':12s} {'descripcion':45s} {'unidad':8s} {'paquete':12s} {'nivel_1':20s} {'manual':10s} {'publicado':10s}")
for row in cur.fetchall():
    print(f"  {str(row['clave']):12s} {str(row['descripcion'])[:43]:45s} {str(row['unidad']):8s} {str(row['paquete']):12s} {str(row['nivel_1']):20s} {str(row['precio_unitario_manual']):10s} {str(row['precio_unitario_publicado']):10s}")

con.close()
print("\nListo.")
