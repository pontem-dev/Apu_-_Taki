"""
validar_apu.py

Aplica las guardias de vigilancia a un borrador de APU antes de aprobarlo.
Lee un JSON de borrador en data/borradores/ y reporta:

1. Coherencia de unidades y cantidades (no infladas ni invertidas).
2. Comparacion contra vecinos / medianas del mismo nivel_1 (outliers de PU).
3. Insumos completos y trazables (ningun insumo 'estimado_faltante' sin nota).

Uso:
    python scripts\\validar_apu.py data\\borradores\\BR-PRE-0023.json

Devuelve codigo de salida 0 si pasa todas las guardias, 1 si hay fallos.
"""

import json
import os
import sys
import sqlite3
from statistics import median
from datetime import datetime, timezone

DB = r"C:\Pontem_dev\PU_LAB\canonico_lab.db"

# Umbrales de guardia (ajustables)
DESVIACION_MAX_PU_VECINOS = 0.50  # 50% sobre la mediana del rubro = outlier


def cargar_borrador(ruta):
    with open(ruta, encoding='utf-8') as f:
        return json.load(f)


def guardar_feedback(ruta, fallos):
    """Agrega/actualiza el bloque feedback del borrador."""
    borrador = cargar_borrador(ruta)
    borrador['estado'] = 'en_revision' if not fallos else 'borrador_ia'
    borrador['feedback'] = {
        "revisado_en": datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
        "fallos": fallos,
        "aprobado": not fallos,
    }
    with open(ruta, 'w', encoding='utf-8') as f:
        json.dump(borrador, f, ensure_ascii=False, indent=2)
    return borrador


def guardia_unidades_cantidades(lineas):
    """Coherencia de unidades y cantidades: cantidades negativas o nulas,
    o rendimiento <= 0."""
    fallos = []
    for l in lineas:
        modo = l.get('modo_cantidad', 'cantidad')
        cant = l.get('cantidad')
        rendimiento = l.get('rendimiento')
        if modo == 'cantidad' and (cant is None or cant <= 0):
            fallos.append({
                "linea": l.get('orden'),
                "insumo": l.get('insumo_clave'),
                "tipo_fallo": "cantidad_invalida",
                "detalle": f"cantidad {cant} no valida para modo cantidad",
            })
        if modo == 'rendimiento' and (rendimiento is None or rendimiento <= 0):
            fallos.append({
                "linea": l.get('orden'),
                "insumo": l.get('insumo_clave'),
                "tipo_fallo": "rendimiento_invalido",
                "detalle": f"rendimiento {rendimiento} no valido",
            })
        # unidad incompatible heuristica: MO sin rendimiento/cuadrilla
        if l.get('tipo') == 'mano_obra' and not l.get('cuadrilla_clave') and modo != 'rendimiento':
            fallos.append({
                "linea": l.get('orden'),
                "insumo": l.get('insumo_clave'),
                "tipo_fallo": "unidad_incompatible",
                "detalle": "mano de obra sin cuadrilla ni rendimiento",
            })
    return fallos


def guardia_vecinos_mediana(borrador):
    """Compara el PU estimado del borrador contra la mediana de PU de conceptos
    activos con APU del mismo nivel_1. Marca outlier si se desvia mas del umbral."""
    nivel = borrador['concepto'].get('nivel_1')
    if not nivel:
        return []

    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cur.execute("""
        SELECT v.precio_unitario
        FROM v_concepto_pu v
        JOIN conceptos c ON c.id = v.concepto_id
        WHERE c.activo = 1
          AND c.nivel_1 = ?
          AND v.origen_precio = 'apu'
          AND v.precio_unitario IS NOT NULL
          AND v.precio_unitario > 0
    """, (nivel,))
    precios = [r['precio_unitario'] for r in cur.fetchall()]
    con.close()

    if len(precios) < 3:
        return []  # no hay suficientes vecinos para comparar

    med = median(precios)
    pu_estimado = borrador.get('totales_estimados', {}).get('pu_estimado')
    if pu_estimado is None or pu_estimado <= 0:
        return []

    desviacion = abs(pu_estimado - med) / med
    if desviacion > DESVIACION_MAX_PU_VECINOS:
        return [{
            "linea": None,
            "insumo": None,
            "tipo_fallo": "costo_atipico",
            "detalle": f"PU estimado {pu_estimado:.2f} se desvia {desviacion:.0%} de la mediana del rubro ({med:.2f})",
        }]
    return []


def guardia_insumos_trazables(lineas):
    """Cada renglón debe apuntar a un insumo real o estar marcado estimado_faltante."""
    fallos = []
    for l in lineas:
        proc = l.get('procedencia_insumo')
        if proc == 'estimado_faltante' and not l.get('notas'):
            fallos.append({
                "linea": l.get('orden'),
                "insumo": l.get('insumo_clave'),
                "tipo_fallo": "insumo_inexistente",
                "detalle": "insumo estimado/faltante sin nota de lo que falta cotizar",
            })
        if not l.get('insumo_clave') and not l.get('insumo_descripcion'):
            fallos.append({
                "linea": l.get('orden'),
                "insumo": None,
                "tipo_fallo": "insumo_inexistente",
                "detalle": "linea sin insumo identificado",
            })
    return fallos


def main():
    if len(sys.argv) < 2:
        print("Uso: python scripts\\validar_apu.py <ruta_borrador.json>")
        sys.exit(2)

    ruta = sys.argv[1]
    if not os.path.exists(ruta):
        print(f"[ERROR] No existe el archivo: {ruta}")
        sys.exit(1)

    borrador = cargar_borrador(ruta)
    lineas = borrador.get('desglose_propuesto', [])

    fallos = []
    fallos += guardia_unidades_cantidades(lineas)
    fallos += guardia_insumos_trazables(lineas)
    fallos += guardia_vecinos_mediana(borrador)

    borrador_actualizado = guardar_feedback(ruta, fallos)

    if fallos:
        print(f"[FALLO] El borrador NO pasa la vigilancia ({len(fallos)} problema{'s' if len(fallos)>1 else ''}):")
        for f in fallos:
            print(f"  - linea {f['linea']} | {f['tipo_fallo']}: {f['detalle']}")
        print(f"    Estado ahora: {borrador_actualizado['estado']}")
        sys.exit(1)
    else:
        print("[OK] El borrador pasa todas las guardias de vigilancia.")
        print(f"    Estado ahora: {borrador_actualizado['estado']}")
        print("    Listo para pasar a 'aprobado' y, despues, promover a la SQL canonica.")
        sys.exit(0)


if __name__ == "__main__":
    main()
