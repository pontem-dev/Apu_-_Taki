"""
scripts/promocionar_apu.py
==========================
Promociona un APU aprobado del laboratorio hacia la base canonica de produccion
(costeo / costos_canonico.db).

Uso:
    python scripts/promocionar_apu.py BR-PRE-0023 --aprobado-por "Ingeniero Juan Perez"
    python scripts/promocionar_apu.py --lista-aprobados
    python scripts/promocionar_apu.py --ruta-canonica "C:\\Pontem_dev\\costeo\\costos_canonico.db"

Requisitos:
    - El borrador debe estar en estado 'aprobado' en laboratorio_apu.db.
    - Todos los componentes deben tener clave oficial valida en canonico_lab.db
      o id_temporal (insumo pendiente) resuelto.
    - No debe haber insumos pendientes sin resolver.
    - Se ejecuta dentro de una transaccion atomica.

Nunca se escribe directamente en costos_canonico.db sin pasar por este script.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

LAB_DIR = Path(__file__).resolve().parent.parent
CANONICO_DB_DEFAULT = LAB_DIR.parent / "costeo" / "costos_canonico.db"
LABORATORIO_DB = LAB_DIR / "laboratorio_apu.db"
PROMOCION_SQL = LAB_DIR / "sql" / "promocion_apu.sql"

from src.apu_repository import (
    conectar_laboratorio,
    conectar_canonico_ro,
    obtener_borrador_por_codigo,
    obtener_insumos_pendientes,
    resolver_insumo_id,
    validar_claves_borrador,
    ahora_iso,
)


def _clean_param(val: Any) -> Any:
    """Convierte dicts/lists a string JSON para evitar errores de binding en SQLite."""
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    return val


def conectar_canonico_rw(ruta: str) -> sqlite3.Connection:
    con = sqlite3.connect(ruta)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def cargar_sql_promocion() -> str:
    if not PROMOCION_SQL.exists():
        raise FileNotFoundError(f"No se encontro {PROMOCION_SQL}")
    return PROMOCION_SQL.read_text(encoding="utf-8")


def promover(
    borrador_codigo: str,
    aprobado_por: str,
    ruta_canonica: Optional[str] = None,
) -> dict[str, Any]:
    """Promueve un borrador aprobado a costos_canonico.db."""
    if ruta_canonica is None:
        ruta_canonica = str(CANONICO_DB_DEFAULT)
    if not os.path.exists(ruta_canonica):
        raise FileNotFoundError(f"No se encontro la BD canonica: {ruta_canonica}")

    borrador = obtener_borrador_por_codigo(borrador_codigo)
    if not borrador:
        raise ValueError(f"Borrador no encontrado: {borrador_codigo}")

    if borrador["estado"] != "aprobado":
        raise ValueError(
            f"El borrador esta en estado '{borrador['estado']}', no 'aprobado'. No se puede promover."
        )

    # Validar claves en canonico
    con_can_ro = conectar_canonico_ro(ruta_canonica)
    try:
        errores = validar_claves_borrador(borrador, con_can_ro)
    finally:
        con_can_ro.close()

    if errores:
        raise ValueError("Validacion de claves fallo:\n" + "\n".join(f"  - {e}" for e in errores))

    # Verificar insumos pendientes
    pendientes = obtener_insumos_pendientes(borrador["id"])
    if pendientes:
        ids = ", ".join(p["id_temporal"] for p in pendientes)
        raise ValueError(
            f"Hay {len(pendientes)} insumo(s) pendiente(s) sin resolver: {ids}"
        )

    payload = json.loads(borrador["payload_json"])
    componentes = payload.get("componentes", [])

    # Resolver e insertar en produccion
    con_can = conectar_canonico_rw(ruta_canonica)
    try:
        cur = con_can.execute(
            """
            INSERT OR IGNORE INTO produccion.conceptos
            (clave, descripcion, unidad, paquete, nivel_1, nivel_2, nivel_3, nivel_4,
             aplicacion, procedencia, moneda, region, activo, notas, creado_en, actualizado_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
            """,
            (
                _clean_param(borrador.get("clave_concepto")),
                _clean_param(borrador.get("concepto")),
                _clean_param(borrador.get("unidad")),
                _clean_param(payload.get("paquete") or borrador.get("paquete") or ""),
                _clean_param(payload.get("nivel_1") or ""),
                _clean_param(payload.get("nivel_2") or ""),
                _clean_param(payload.get("nivel_3") or ""),
                _clean_param(payload.get("nivel_4") or ""),
                _clean_param(payload.get("aplicacion") or borrador.get("aplicacion") or "general"),
                _clean_param(payload.get("procedencia") or borrador.get("procedencia") or "manual"),
                "MXN",
                "CHIHUAHUA",
                1,
                _clean_param(borrador.get("notas") or ""),
            ),
        )
        cur = con_can.execute(
            "SELECT id FROM produccion.conceptos WHERE clave = ?",
            (borrador.get("clave_concepto"),),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("No se pudo obtener concept_id despues de insertar/buscar")
        concepto_id_produccion = row["id"]

        cur = con_can.execute(
            """
            INSERT INTO produccion.apus
            (codigo, nombre, concepto_id, version, es_vigente, region, moneda,
             pct_indirecto_campo, pct_indirecto_oficina, pct_financiamiento, pct_utilidad,
             fecha_vigencia_desde, notas, creado_en)
            VALUES (?, ?, ?, 1, 1, 'CHIHUAHUA', 'MXN',
                    0, 0, 0, 0, date('now'), ?, datetime('now'))
            """,
            (
                _clean_param(borrador.get("borrador_codigo")),
                _clean_param(borrador.get("concepto")),
                concepto_id_produccion,
                _clean_param(borrador.get("notas") or "Promovido desde laboratorio APU"),
            ),
        )
        apu_id_produccion = cur.lastrowid

        for idx, comp in enumerate(componentes, start=1):
            clave = comp.get("clave")
            insumo_id = resolver_insumo_id(con_can, clave, comp.get("tipo")) if clave else None
            es_porcentual = comp.get("es_porcentual", False)
            modo = comp.get("modo_cantidad", "cantidad")
            cantidad = comp.get("cantidad")
            rendimiento = comp.get("rendimiento")
            factor_desperdicio = comp.get("factor_desperdicio", 0.0)
            unidad = comp.get("unidad")
            unidad_tiempo = comp.get("unidad_tiempo")
            descripcion = comp.get("descripcion", "")
            nota = comp.get("nota") or ""

            if es_porcentual:
                nota = f"[PORCENTUAL] {nota}".strip()
                rendimiento_db = None
            elif modo == "rendimiento":
                cantidad_db = None
                rendimiento_db = rendimiento
            else:
                cantidad_db = cantidad
                rendimiento_db = None

            con_can.execute(
                """
                INSERT INTO produccion.apu_lineas
                (apu_id, orden, insumo_id, descripcion, modo_cantidad, cantidad, rendimiento,
                 unidad_rendimiento, factor_desperdicio, precio_unitario_override, motivo_override, notas)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    apu_id_produccion,
                    idx,
                    insumo_id,
                    _clean_param(descripcion),
                    _clean_param(modo),
                    _clean_param(cantidad_db),
                    _clean_param(rendimiento_db),
                    _clean_param(unidad_tiempo or unidad),
                    _clean_param(factor_desperdicio),
                    _clean_param(nota),
                ),
            )

        con_can.commit()

        # Marcar borrador como promovido en laboratorio
        con_lab = conectar_laboratorio()
        try:
            ahora = ahora_iso()
            con_lab.execute(
                """
                UPDATE apu_borrador
                SET estado = 'promovido', promovido_en = ?, aprobado_por = ?, actualizado_en = ?
                WHERE borrador_codigo = ?
                """,
                (ahora, aprobado_por, ahora, borrador_codigo),
            )
            con_lab.commit()
        finally:
            con_lab.close()

        return {
            "ok": True,
            "borrador_codigo": borrador_codigo,
            "concepto_id_produccion": concepto_id_produccion,
            "apu_id_produccion": apu_id_produccion,
            "componentes_insertados": len(componentes),
            "aprobado_por": aprobado_por,
            "promovido_en": ahora,
            "ruta_canonica": ruta_canonica,
        }
    except Exception:
        con_can.rollback()
        raise
    finally:
        con_can.close()


def listar_aprobados() -> list[dict]:
    con = conectar_laboratorio()
    try:
        cur = con.execute(
            "SELECT * FROM apu_borrador WHERE estado = 'aprobado' ORDER BY creado_en DESC"
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        con.close()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Promociona un APU aprobado a la BD canonica")
    parser.add_argument("borrador_codigo", nargs="?", help="Codigo del borrador (ej. BR-PRE-0023)")
    parser.add_argument("--aprobado-por", required=False, help="Nombre del ingeniero que aprueba")
    parser.add_argument(
        "--ruta-canonica",
        required=False,
        help=f"Ruta a costos_canonico.db (default: {CANONICO_DB_DEFAULT})",
    )
    parser.add_argument(
        "--lista-aprobados",
        action="store_true",
        help="Lista borradores aprobados pendientes de promocion",
    )
    args = parser.parse_args()

    if args.lista_aprobados:
        aprobados = listar_aprobados()
        if not aprobados:
            print("No hay borradores aprobados pendientes de promocion.")
            return
        print("Borradores aprobados pendientes de promocion:")
        for b in aprobados:
            print(f"  {b['borrador_codigo']} | {b['concepto'][:50]} | {b['unidad']} | {b['estado']}")
        return

    if not args.borrador_codigo:
        print("Uso: python scripts/promocionar_apu.py <codigo_borrador> --aprobado-por <nombre>")
        print("       python scripts/promocionar_apu.py --lista-aprobados")
        sys.exit(1)

    if not args.aprobado_por:
        args.aprobado_por = input("Ingeniero que aprueba (nombre): ").strip() or "ingeniero"

    try:
        resultado = promover(
            borrador_codigo=args.borrador_codigo,
            aprobado_por=args.aprobado_por,
            ruta_canonica=args.ruta_canonica,
        )
        print(f"[OK] Borrador promovido: {resultado['borrador_codigo']}")
        print(f"     Concepto ID en produccion: {resultado['concepto_id_produccion']}")
        print(f"     APU ID en produccion: {resultado['apu_id_produccion']}")
        print(f"     Componentes insertados: {resultado['componentes_insertados']}")
        print(f"     Aprobado por: {resultado['aprobado_por']}")
        print(f"     Ruta canonica: {resultado['ruta_canonica']}")
    except Exception as e:
        print(f"[ERROR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
