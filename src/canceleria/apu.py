"""
src/canceleria/apu.py
=====================
Motor APU de cancelería (sin LLM).

Cantidades y rendimientos independientes del salario:
- area_m2
- perim_ml
- jornadas_aluminero
- jornadas_vidriero (regla híbrida: piso por pieza chica y por m2)

Los salarios, porcentajes y costos de materiales son variables editables.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

LAB_DIR = Path(__file__).resolve().parent.parent.parent
CANONICO_LAB = LAB_DIR / "canonico_lab.db"


@dataclass
class ParametrosAPU:
    salario_jornada_aluminero: float = 2702.81
    salario_jornada_vidriero: float = 2430.60
    herramienta_menor_pct: float = 0.03
    indirectos_pct: float = 0.10
    utilidad_pct: float = 0.10
    iva_pct: float = 0.16
    # Rendimientos híbridos configurables (por m2 y piso mínimo por pieza)
    jor_m2_aluminero: float = 0.167
    jor_pieza_min_aluminero: float = 0.25
    jor_m2_vidriero: float = 0.08
    jor_pieza_min_vidriero: float = 0.125
    # Costos de materiales opcionales/editables (0 por defecto)
    costo_perfil_ml: float = 0.0
    costo_vidrio_m2: float = 0.0

    def como_dict(self) -> dict[str, Any]:
        return asdict(self)


def obtener_jornales_referencia(db_path: Optional[Path | str] = None) -> dict[str, Any]:
    """Consulta v_cuadrilla_costo_jornal en canonico_lab.db como valor inicial editable."""
    ruta = Path(db_path) if db_path else CANONICO_LAB
    salida: dict[str, Any] = {
        "aluminero": None,
        "vidriero": None,
        "fuente": str(ruta),
    }
    if not ruta.exists():
        return salida
    con = sqlite3.connect(f"file:{ruta.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        filas = [dict(r) for r in con.execute(
            "SELECT clave, nombre, costo_jornal, costo_hora FROM v_cuadrilla_costo_jornal ORDER BY nombre"
        )]
    except Exception:
        filas = []
    finally:
        con.close()

    def _buscar(candidatos: list[str]) -> Optional[dict[str, Any]]:
        for token in candidatos:
            for f in filas:
                if token in str(f.get("nombre") or "").upper():
                    return f
        return None

    alum = _buscar(["ALUMINI"])
    vid = _buscar(["VIDRIERO", "CRISTALERO", "COLOCADOR"])
    if alum is None:
        alum = _buscar(["COLOCADOR", "OFICIAL"])
    if vid is None:
        vid = alum
    salida["aluminero"] = alum
    salida["vidriero"] = vid
    return salida


def calcular_cantidades(
    ancho_m: float,
    alto_m: float,
    cantidad: float = 1.0,
    params: Optional[ParametrosAPU] = None,
) -> dict[str, float]:
    """Calcula cantidades y jornadas sin depender de salarios."""
    params = params or ParametrosAPU()
    ancho = float(ancho_m or 0.0)
    alto = float(alto_m or 0.0)
    cant = float(cantidad if cantidad is not None else 1.0)
    if ancho <= 0 or alto <= 0:
        raise ValueError("ancho_m y alto_m deben ser mayores que 0")
    if cant <= 0:
        raise ValueError("cantidad debe ser mayor que 0")

    area_u = ancho * alto
    area_m2 = area_u * cant
    perim_ml = 2.0 * (ancho + alto) * cant
    jornadas_alum = max(cant * float(params.jor_pieza_min_aluminero), area_m2 * float(params.jor_m2_aluminero))
    jornadas_vid = max(cant * float(params.jor_pieza_min_vidriero), area_m2 * float(params.jor_m2_vidriero))
    return {
        "area_u_m2": round(area_u, 4),
        "area_m2": round(area_m2, 4),
        "perim_ml": round(perim_ml, 2),
        "jornadas_aluminero": round(jornadas_alum, 4),
        "jornadas_vidriero": round(jornadas_vid, 4),
        "piezas": round(cant, 4),
    }


def calcular_apu(
    ancho_m: float,
    alto_m: float,
    cantidad: float = 1.0,
    params: Optional[ParametrosAPU] = None,
) -> dict[str, Any]:
    """Devuelve cantidades, líneas y totales APU editables."""
    params = params or ParametrosAPU()
    cantidades = calcular_cantidades(ancho_m, alto_m, cantidad, params)
    area_m2 = cantidades["area_m2"]
    perim_ml = cantidades["perim_ml"]
    jor_alum = cantidades["jornadas_aluminero"]
    jor_vid = cantidades["jornadas_vidriero"]

    costo_alum = jor_alum * float(params.salario_jornada_aluminero)
    costo_vid = jor_vid * float(params.salario_jornada_vidriero)
    costo_mano_obra = costo_alum + costo_vid
    costo_perfil = perim_ml * float(params.costo_perfil_ml)
    costo_vidrio = area_m2 * float(params.costo_vidrio_m2)
    costo_materiales = costo_perfil + costo_vidrio
    herramienta_menor = costo_mano_obra * float(params.herramienta_menor_pct)
    costo_mano_obra_r = round(costo_mano_obra, 2)
    costo_materiales_r = round(costo_materiales, 2)
    herramienta_menor_r = round(herramienta_menor, 2)
    subtotal_directo_r = round(costo_mano_obra_r + costo_materiales_r + herramienta_menor_r, 2)
    indirectos_r = round(subtotal_directo_r * float(params.indirectos_pct), 2)
    utilidad_r = round((subtotal_directo_r + indirectos_r) * float(params.utilidad_pct), 2)
    precio_sin_iva_r = round(subtotal_directo_r + indirectos_r + utilidad_r, 2)
    iva_r = round(precio_sin_iva_r * float(params.iva_pct), 2)
    precio_con_iva_r = round(precio_sin_iva_r + iva_r, 2)

    lineas = [
        {
            "concepto": "Perfil de aluminio",
            "tipo": "material",
            "unidad": "ml",
            "cantidad": perim_ml,
            "precio_unitario": round(float(params.costo_perfil_ml), 2),
            "importe": round(costo_perfil, 2),
        },
        {
            "concepto": "Vidrio",
            "tipo": "material",
            "unidad": "m2",
            "cantidad": area_m2,
            "precio_unitario": round(float(params.costo_vidrio_m2), 2),
            "importe": round(costo_vidrio, 2),
        },
        {
            "concepto": "Mano de obra aluminero",
            "tipo": "mano_obra",
            "unidad": "jor",
            "cantidad": jor_alum,
            "precio_unitario": round(float(params.salario_jornada_aluminero), 2),
            "importe": round(costo_alum, 2),
        },
        {
            "concepto": "Mano de obra vidriero",
            "tipo": "mano_obra",
            "unidad": "jor",
            "cantidad": jor_vid,
            "precio_unitario": round(float(params.salario_jornada_vidriero), 2),
            "importe": round(costo_vid, 2),
        },
        {
            "concepto": "Herramienta menor",
            "tipo": "herramienta",
            "unidad": "%MO",
            "cantidad": round(float(params.herramienta_menor_pct), 4),
            "precio_unitario": round(costo_mano_obra, 2),
            "importe": round(herramienta_menor, 2),
        },
    ]
    return {
        "cantidades": cantidades,
        "lineas": lineas,
        "parametros": params.como_dict(),
        "costo_mano_obra": costo_mano_obra_r,
        "costo_materiales": costo_materiales_r,
        "costo_directo": round(costo_mano_obra_r + costo_materiales_r, 2),
        "herramienta_menor": herramienta_menor_r,
        "subtotal_directo": subtotal_directo_r,
        "indirectos": indirectos_r,
        "utilidad": utilidad_r,
        "precio_sin_iva": precio_sin_iva_r,
        "iva": iva_r,
        "precio_con_iva": precio_con_iva_r,
        "formulas": {
            "jornadas": "max(piezas * piso_jor_pieza, area_m2 * jor_por_m2)",
            "herramienta_menor": "mano_obra * herramienta_menor_pct",
            "indirectos": "subtotal_directo * indirectos_pct",
            "utilidad": "(subtotal_directo + indirectos) * utilidad_pct",
            "iva": "precio_sin_iva * iva_pct",
        },
    }
