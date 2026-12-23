"""
scripts/promocionar_apu.py
==========================
Promociona un APU aprobado del laboratorio hacia la base canonica de produccion
(costeo / costos_canonico.db).

Seguridad:
- Transaccion atomica: BEGIN/COMMIT/ROLLBACK en produccion
- ATTACH de ruta canonica con validacion y escape (no acepta :param)
- Verifica estado 'aprobado' antes de promover
- Depreca APU vigente anterior antes de insertar el nuevo
- region y moneda configurables via parametros
- Valida claves contra la BD de produccion (no contra el clon)
- pct_indirecto_* se toman de parametro del sistema (el LLM no puede emitirlos)

Uso:
    python scripts/promocionar_apu.py BR-PRE-0023 --aprobado-por "Ingeniero Juan Perez"
    python scripts/promocionar_apu.py --lista-aprobados
    python scripts/promocionar_apu.py --ruta-canonica "C:\\Pontem_dev\\costeo\\costos_canonico.db" --region CDMX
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

import src
sys.path.insert(0, str(LAB_DIR))

from src.apu_repository import (
    conectar_laboratorio,
    obtener_borrador_por_codigo,
    resolver_insumo_id,
    resolver_o_crear_insumo_auxiliar,
    es_clave_apu_auxiliar,
    resolver_o_crear_insumo_auxiliar_catalogo,
    es_clave_auxiliar_catalogo,
    ahora_iso,
)


def _clean_param(val: Any) -> Any:
    """Convierte dicts/lists a string JSON para evitar errores de binding en SQLite."""
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    return val


def _validar_ruta_canonica(ruta: str) -> str:
    """Valida y normaliza la ruta a la BD canonica. Previene inyeccion en ATTACH."""
    ruta = os.path.abspath(ruta)
    if not ruta.endswith(".db"):
        raise ValueError(f"La ruta debe terminar en .db: {ruta}")
    if not os.path.exists(ruta):
        raise FileNotFoundError(f"No se encontro la BD canonica: {ruta}")
    return ruta


def promover(
    borrador_codigo: str,
    aprobado_por: str,
    ruta_canonica: Optional[str] = None,
    region: str = "CHIHUAHUA",
    moneda: str = "MXN",
    pct_indirecto_campo: float = 0.0,
    pct_indirecto_oficina: float = 0.0,
    pct_financiamiento: float = 0.0,
    pct_utilidad: float = 0.0,
) -> dict[str, Any]:
    """Promueve un borrador aprobado a costos_canonico.db con transaccion atomica."""
    if ruta_canonica is None:
        ruta_canonica = str(CANONICO_DB_DEFAULT)
    ruta_canonica = _validar_ruta_canonica(ruta_canonica)

    # 1. Validar borrador
    borrador = obtener_borrador_por_codigo(borrador_codigo)
    if not borrador:
        raise ValueError(f"Borrador no encontrado: {borrador_codigo}")

    if borrador["estado"] != "aprobado":
        raise ValueError(
            f"El borrador esta en estado '{borrador['estado']}', no 'aprobado'. No se puede promover."
        )

    if not borrador.get("clave_concepto"):
        raise ValueError(
            "El borrador no tiene clave_concepto. Ejecute /apu con clave PRE-XXXX o regenere el borrador."
        )

    # 2. Verificacion pre-promocion (hook): estado, claves contra produccion e insumos pendientes
    from src.apu_hooks import HooksApu
    pre = HooksApu(sesion_id="promocion").verificar_pre_promocion(
        borrador, ruta_canonica=ruta_canonica
    )
    if not pre["puede_promover"]:
        raise ValueError(
            "Verificacion pre-promocion fallo:\n"
            + "\n".join(f"  - {e}" for e in pre["errores"])
        )
    advertencias = list(pre.get("advertencias") or [])

    payload = json.loads(borrador["payload_json"])

    # A-03/A-04: revalidar dimensiones con Pydantic antes de escribir en produccion
    # (cantidad > 0 si modo_cantidad='cantidad'; rendimiento > 0 si 'rendimiento').
    # apu_lineas no existe en laboratorio_apu.db, asi que el CHECK se aplica en
    # esta frontera de promocion (ademas de los guardrails de generacion).
    from src.apu_models import BorradorAPU
    try:
        borrador_val = BorradorAPU(**payload)
    except Exception as e:
        raise ValueError(f"Payload del borrador no cumple el contrato (cantidad/rendimiento): {e}")
    componentes = [c.model_dump() for c in borrador_val.componentes]

    # 4. Conectar a produccion con ATTACH seguro
    ruta_escapada = ruta_canonica.replace("'", "''")
    con_lab = conectar_laboratorio()
    try:
        # ATTACH con ruta escapada (literal, no parametro)
        con_lab.execute(f"ATTACH DATABASE '{ruta_escapada}' AS produccion")
        con_lab.execute("PRAGMA foreign_keys = ON")

        # Iniciar transaccion
        con_lab.execute("BEGIN")

        try:
            # 4a. Resolver concepto: usar el existente o insertarlo (clave nueva PRE-XXXX)
            clave_concepto = _clean_param(borrador.get("clave_concepto"))
            cur = con_lab.execute(
                "SELECT id FROM produccion.conceptos WHERE clave = ?",
                (clave_concepto,),
            )
            row = cur.fetchone()
            if row:
                concepto_id_produccion = row["id"]
            else:
                cur = con_lab.execute(
                    """
                    INSERT INTO produccion.conceptos
                    (clave, descripcion, unidad, paquete, nivel_1, nivel_2, nivel_3, nivel_4,
                     aplicacion, procedencia, moneda, region, activo, notas, creado_en, actualizado_en)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))
                    """,
                    (
                        clave_concepto,
                        _clean_param(borrador.get("concepto")),
                        _clean_param(borrador.get("unidad")),
                        _clean_param(payload.get("paquete") or borrador.get("paquete") or ""),
                        _clean_param(payload.get("nivel_1") or ""),
                        _clean_param(payload.get("nivel_2") or ""),
                        _clean_param(payload.get("nivel_3") or ""),
                        _clean_param(payload.get("nivel_4") or ""),
                        _clean_param(payload.get("aplicacion") or borrador.get("aplicacion") or "general"),
                        _clean_param(payload.get("procedencia") or borrador.get("procedencia") or "manual"),
                        moneda,
                        region,
                        1,
                        _clean_param(borrador.get("notas") or ""),
                    ),
                )
                concepto_id_produccion = cur.lastrowid
                if not concepto_id_produccion:
                    raise ValueError("No se pudo obtener concept_id despues de insertar")

            # 4c. Deprecar APU vigente anterior (si existe) y conservar su
            # vinculo de insumo auxiliar (si este APU se usa como auxiliar).
            cur_prev = con_lab.execute(
                """
                SELECT insumo_id FROM produccion.apus
                WHERE concepto_id = ? AND es_vigente = 1
                LIMIT 1
                """,
                (concepto_id_produccion,),
            )
            prev_aux = cur_prev.fetchone()
            insumo_auxiliar_previo = int(prev_aux["insumo_id"]) if prev_aux and prev_aux["insumo_id"] else None
            con_lab.execute(
                """
                UPDATE produccion.apus
                SET es_vigente = 0
                WHERE concepto_id = ? AND es_vigente = 1
                """,
                (concepto_id_produccion,),
            )

            # 4c-bis. Calcular la siguiente version (UNIQUE(concepto_id, version))
            cur_ver = con_lab.execute(
                "SELECT COALESCE(MAX(version), 0) + 1 AS siguiente FROM produccion.apus WHERE concepto_id = ?",
                (concepto_id_produccion,),
            )
            version_nueva = cur_ver.fetchone()["siguiente"]

            # 4d. Insertar nuevo APU vigente
            cur = con_lab.execute(
                """
                INSERT INTO produccion.apus
                (codigo, nombre, concepto_id, insumo_id, version, es_vigente, region, moneda,
                 pct_indirecto_campo, pct_indirecto_oficina, pct_financiamiento, pct_utilidad,
                 fecha_vigencia_desde, notas, creado_en)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?,
                        ?, ?, ?, ?,
                        date('now'), ?, datetime('now'))
                """,
                (
                    _clean_param(borrador.get("borrador_codigo")),
                    _clean_param(borrador.get("concepto")),
                    concepto_id_produccion,
                    insumo_auxiliar_previo,
                    version_nueva,
                    region,
                    moneda,
                    pct_indirecto_campo,
                    pct_indirecto_oficina,
                    pct_financiamiento,
                    pct_utilidad,
                    _clean_param(payload.get("notas") or borrador.get("notas") or "Promovido desde laboratorio APU"),
                ),
            )
            apu_id_produccion = cur.lastrowid

            # 4e. Insertar lineas del APU
            for idx, comp in enumerate(componentes, start=1):
                clave = comp.get("clave")
                if not clave:
                    insumo_id = None
                elif es_clave_apu_auxiliar(clave):
                    if comp.get("tipo") != "auxiliar":
                        raise ValueError(
                            f"Componente {idx}: la clave '{clave}' referencia un APU auxiliar y requiere tipo='auxiliar'"
                        )
                    insumo_id = resolver_o_crear_insumo_auxiliar(con_lab, clave)
                elif es_clave_auxiliar_catalogo(clave):
                    if comp.get("tipo") != "auxiliar":
                        raise ValueError(
                            f"Componente {idx}: la clave '{clave}' referencia un auxiliar de catálogo y requiere tipo='auxiliar'"
                        )
                    insumo_id = resolver_o_crear_insumo_auxiliar_catalogo(
                        con_lab, clave, region=region
                    )
                else:
                    insumo_id = resolver_insumo_id(con_lab, clave, comp.get("tipo"))
                if not insumo_id:
                    raise ValueError(
                        f"Componente {idx} ('{comp.get('descripcion','')}'): no se pudo resolver insumo_id para clave '{clave}'"
                    )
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
                    cantidad_db = cantidad
                elif modo == "rendimiento":
                    cantidad_db = None
                    rendimiento_db = rendimiento
                else:
                    cantidad_db = cantidad
                    rendimiento_db = None

                con_lab.execute(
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

            # 4f. Marcar borrador como promovido en el laboratorio (misma transaccion)
            ahora = ahora_iso()
            con_lab.execute(
                """
                UPDATE apu_borrador
                SET estado = 'promovido', promovido_en = ?, aprobado_por = ?,
                    promovido_apu_id = ?, actualizado_en = ?
                WHERE borrador_codigo = ?
                """,
                (ahora, aprobado_por, str(apu_id_produccion), ahora, borrador_codigo),
            )

            # 4g. Commit atomico (produccion + laboratorio)
            con_lab.execute("COMMIT")

        except Exception:
            con_lab.execute("ROLLBACK")
            raise

        # A-02: registrar evento de promoción en bitácora de eventos
        try:
            from src.apu_repository import registrar_evento
            registrar_evento(
                evento="promocion",
                actor=aprobado_por,
                borrador_id=borrador["id"],
                borrador_codigo=borrador_codigo,
                detalle={
                    "concepto_id_produccion": concepto_id_produccion,
                    "apu_id_produccion": apu_id_produccion,
                    "componentes_insertados": len(componentes),
                    "region": region,
                    "moneda": moneda,
                    "ruta_canonica": ruta_canonica,
                },
            )
        except Exception:
            pass

        return {
            "ok": True,
            "borrador_codigo": borrador_codigo,
            "concepto_id_produccion": concepto_id_produccion,
            "apu_id_produccion": apu_id_produccion,
            "version": version_nueva,
            "componentes_insertados": len(componentes),
            "aprobado_por": aprobado_por,
            "promovido_en": ahora,
            "ruta_canonica": ruta_canonica,
            "region": region,
            "moneda": moneda,
            "advertencias": advertencias,
        }
    finally:
        try:
            con_lab.execute("DETACH DATABASE produccion")
        except Exception:
            pass
        con_lab.close()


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
        "--ruta-canonica", required=False,
        help=f"Ruta a costos_canonico.db (default: {CANONICO_DB_DEFAULT})",
    )
    parser.add_argument("--region", default="CHIHUAHUA", help="Region (default: CHIHUAHUA)")
    parser.add_argument("--moneda", default="MXN", help="Moneda (default: MXN)")
    parser.add_argument("--indirecto-campo", type=float, default=0.0, help="% indirecto campo (decimal)")
    parser.add_argument("--indirecto-oficina", type=float, default=0.0, help="% indirecto oficina (decimal)")
    parser.add_argument("--financiamiento", type=float, default=0.0, help="% financiamiento (decimal)")
    parser.add_argument("--utilidad", type=float, default=0.0, help="% utilidad (decimal)")
    parser.add_argument(
        "--lista-aprobados", action="store_true",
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
            region=args.region,
            moneda=args.moneda,
            pct_indirecto_campo=args.indirecto_campo,
            pct_indirecto_oficina=args.indirecto_oficina,
            pct_financiamiento=args.financiamiento,
            pct_utilidad=args.utilidad,
        )
        print(f"[OK] Borrador promovido: {resultado['borrador_codigo']}")
        print(f"     Concepto ID:     {resultado['concepto_id_produccion']}")
        print(f"     APU ID:          {resultado['apu_id_produccion']}")
        print(f"     Componentes:     {resultado['componentes_insertados']}")
        print(f"     Aprobado por:    {resultado['aprobado_por']}")
        print(f"     Region:          {resultado['region']}")
        print(f"     Ruta:            {resultado['ruta_canonica']}")
        for adv in resultado.get("advertencias", []):
            print(f"     [ADVERTENCIA] {adv}")
    except Exception as e:
        print(f"[ERROR] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()