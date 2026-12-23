"""
scripts/generar_lote_grupo_c.py
===============================
Genera borradores de APU para la cola Grupo C (CONSOLIDADO 2026 + ACUEDUCTO)
usando el agente Apu (LLM + herramientas + guardrails), y produce un Excel de
revisión con un oráculo silencioso calculado 100% en Python (fuera del LLM).

El LLM nunca recibe precios. El oráculo solo lee canonico_lab.db para valuar
el borrador y compararlo contra conceptos.precio_unitario_manual.

Uso:
    python scripts/generar_lote_grupo_c.py --limite 3 --concurrencia 2 --reanudar
    python scripts/generar_lote_grupo_c.py --paquete "OBRA CIVIL" --limite 10

Salida:
    data/exports/revision_lote_grupo_c.xlsx (ordenado por semáforo)
    Borradores persistidos en laboratorio_apu.db (sin promover a producción).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sqlite3
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

LAB_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LAB_DIR))

from src import apu_repository as repo
from src.apu_cli import cargar_config
from src.apu_builder import ApuBuilder

EXPORTS_DIR = LAB_DIR / "data" / "exports"
COLA_CSV = EXPORTS_DIR / "cola_grupo_c.csv"
REVISION_XLSX = EXPORTS_DIR / "revision_lote_grupo_c.xlsx"
CANONICO_DB = LAB_DIR / "canonico_lab.db"

SEMAFORO_PRIORIDAD = {"ROJO": 0, "AMARILLO": 1, "VERDE": 2}


def _ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _norm(texto: Any) -> str:
    base = unicodedata.normalize("NFKD", str(texto or ""))
    base = base.encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"[.'’`]", "", base)
    return " ".join(re.findall(r"[a-z0-9]+", base))


# ---------------------------------------------------------------------------
# Semáforo silencioso
# ---------------------------------------------------------------------------
def asignar_semaforo(
    *,
    id_temporales: int,
    bloqueos: list[str],
    desviacion_pct: Optional[float],
    precio_manual_ref: Optional[float],
    sin_costo: bool = False,
) -> str:
    """Regla determinista:
    - ROJO: id_temporal pendiente, bloqueo guardrail, sin costo resoluble o
      desviación > ±40%.
    - VERDE: 0 id_temporal, 0 bloqueos, precio manual de referencia y
      desviación ≤ ±20%.
    - AMARILLO: resto (desviación ±20%–40% o sin precio manual de referencia).
    """
    if id_temporales > 0 or bloqueos or sin_costo:
        return "ROJO"
    if precio_manual_ref is None or precio_manual_ref <= 0:
        return "AMARILLO"
    if desviacion_pct is None:
        return "AMARILLO"
    if abs(desviacion_pct) > 40.0:
        return "ROJO"
    if abs(desviacion_pct) <= 20.0:
        return "VERDE"
    return "AMARILLO"


def _costo_unidad_por_clave(con: sqlite3.Connection, clave: str) -> Optional[float]:
    """Resuelve costo unitario en canonico_lab.db SIN exponerlo al LLM."""
    if not clave:
        return None
    if repo.es_clave_apu_auxiliar(clave):
        apu = repo.resolver_referencia_apu(con, clave)
        if not apu:
            return None
        # Preferir APU vigente vinculado; si no, costo directo del APU.
        row = con.execute(
            "SELECT costo_directo FROM v_apu_resumen WHERE apu_id = ?", (apu["id"],)
        ).fetchone()
        if row and row["costo_directo"] is not None:
            return float(row["costo_directo"])
        row = con.execute(
            "SELECT costo_directo FROM v_apu_costo_expandido WHERE apu_id = ?",
            (apu["id"],),
        ).fetchone()
        return float(row["costo_directo"]) if row and row["costo_directo"] is not None else None
    if repo.es_clave_auxiliar_catalogo(clave):
        ref = repo.resolver_referencia_auxiliar_catalogo(con, clave)
        if ref:
            precio = ref.get("precio_unitario_manual")
            if precio is None:
                precio = ref.get("precio_unitario_publicado")
            if precio is not None:
                return float(precio)
        # Si la promoción previa materializó el insumo AUX:
        row = con.execute(
            "SELECT i.id FROM insumos i WHERE i.clave = ? AND i.activo = 1 LIMIT 1",
            (clave,),
        ).fetchone()
        if row:
            precio_row = con.execute(
                "SELECT precio FROM v_insumo_precio_actual WHERE insumo_id = ?",
                (row["id"],),
            ).fetchone()
            if precio_row and precio_row["precio"] is not None:
                return float(precio_row["precio"])
        return None

    # Insumo/cuadrilla/equipo normal
    row = con.execute(
        "SELECT costo_unitario FROM v_insumo_costo_base WHERE clave = ? LIMIT 1",
        (clave,),
    ).fetchone()
    if row and row["costo_unitario"] is not None:
        return float(row["costo_unitario"])
    row = con.execute(
        "SELECT costo_jornal FROM v_cuadrilla_costo_jornal WHERE clave = ? LIMIT 1",
        (clave,),
    ).fetchone()
    if row and row["costo_jornal"] is not None:
        return float(row["costo_jornal"])
    try:
        row = con.execute(
            "SELECT costo_hora FROM v_equipo_costo_hora WHERE clave = ? LIMIT 1",
            (clave,),
        ).fetchone()
        if row and row["costo_hora"] is not None:
            return float(row["costo_hora"])
    except Exception:
        pass
    return None


def valuar_borrador(
    payload: dict[str, Any], con: sqlite3.Connection
) -> dict[str, Any]:
    """Valuación silenciosa de un borrador contra canonico_lab.db.

    Devuelve costo calculado, subtotales por tipo, componentes sin costo,
    id_temporales detectados y detalle por línea."""
    componentes = payload.get("componentes", []) or []
    subtotales: dict[str, float] = {}
    porcentuales: list[dict[str, Any]] = []
    detalle: list[dict[str, Any]] = []
    sin_costo: list[str] = []
    id_temporales: list[str] = []

    for comp in componentes:
        clave = comp.get("clave")
        id_temp = comp.get("id_temporal")
        tipo = str(comp.get("tipo") or "otro").lower()
        if id_temp:
            id_temporales.append(id_temp)
        if not clave:
            if not id_temp:
                id_temporales.append("<sin_clave>")
            continue
        if comp.get("es_porcentual"):
            porcentuales.append(comp)
            continue
        costo_u = _costo_unidad_por_clave(con, str(clave))
        if costo_u is None:
            sin_costo.append(f"{clave} ({comp.get('descripcion','')[:50]})")
            continue
        if comp.get("modo_cantidad") == "rendimiento":
            rend = float(comp.get("rendimiento") or 0)
            if rend <= 0:
                sin_costo.append(f"{clave} (rendimiento inválido)")
                continue
            cantidad_calc = (1.0 / rend) * (1.0 + float(comp.get("factor_desperdicio") or 0))
        else:
            cant = comp.get("cantidad")
            if cant is None or float(cant) <= 0:
                sin_costo.append(f"{clave} (cantidad inválida)")
                continue
            cantidad_calc = float(cant) * (1.0 + float(comp.get("factor_desperdicio") or 0))
        importe = cantidad_calc * costo_u
        subtotales[tipo] = subtotales.get(tipo, 0.0) + importe
        detalle.append(
            {
                "clave": clave,
                "tipo": tipo,
                "cantidad_calculada": round(cantidad_calc, 6),
                "importe": round(importe, 2),
            }
        )

    # Porcentuales: herramienta menor / seguridad se aplican sobre MO si su
    # unidad/descripción lo indica; %eq sobre equipo; resto sobre subtotal directo.
    for comp in porcentuales:
        clave = comp.get("clave")
        if not clave:
            continue
        pct = float(comp.get("cantidad") or 0)
        if pct <= 0:
            continue
        texto = _norm(
            f"{comp.get('unidad','')} {comp.get('descripcion','')} {comp.get('nota','')}"
        )
        if "%mo" in texto or "mano de obra" in texto or "herramienta" in texto or "seguridad" in texto or str(comp.get("tipo")) == "herramienta":
            base = subtotales.get("mano_obra", 0.0)
        elif "%eq" in texto or "equipo" in texto:
            base = subtotales.get("equipo", 0.0)
        else:
            base = sum(subtotales.values())
        importe = pct * base
        tipo = str(comp.get("tipo") or "herramienta").lower()
        subtotales[tipo] = subtotales.get(tipo, 0.0) + importe
        detalle.append(
            {
                "clave": clave,
                "tipo": tipo,
                "cantidad_calculada": round(pct, 6),
                "importe": round(importe, 2),
            }
        )

    costo_total = sum(subtotales.values())
    return {
        "costo_calculado": round(costo_total, 2),
        "subtotales": {k: round(v, 2) for k, v in subtotales.items()},
        "sin_costo": sin_costo,
        "id_temporales": id_temporales,
        "detalle": detalle,
    }


def evaluar_borrador(
    datos_borrador: dict[str, Any],
    con_canonico: sqlite3.Connection,
    precio_manual_ref: Optional[float] = None,
) -> dict[str, Any]:
    """Evalúa un borrador persistido y devuelve campos para el Excel."""
    payload = json.loads(datos_borrador["payload_json"])
    val = valuar_borrador(payload, con_canonico)

    # Guardrails reconstruidos (sin LLM)
    bloqueos: list[str] = []
    advertencias: list[str] = []
    try:
        builder = ApuBuilder(modelo="", base_url="", api_key="", sesion_id="oracle")
        res = builder.validar_borrador_existente(datos_borrador["borrador_codigo"])
        bloqueos.extend(res.get("bloqueos") or [])
        advertencias.extend(res.get("advertencias") or [])
    except Exception as e:
        bloqueos.append(f"validación guardrails falló: {e}")

    if val["sin_costo"]:
        bloqueos.append("sin costo resoluble: " + "; ".join(val["sin_costo"][:5]))

    if precio_manual_ref is None:
        clave_concepto = datos_borrador.get("clave_concepto")
        if clave_concepto:
            row = con_canonico.execute(
                "SELECT precio_unitario_manual FROM conceptos WHERE clave = ?",
                (clave_concepto,),
            ).fetchone()
            if row and row["precio_unitario_manual"] is not None:
                precio_manual_ref = float(row["precio_unitario_manual"])

    desviacion_pct: Optional[float] = None
    if precio_manual_ref and precio_manual_ref > 0:
        desviacion_pct = round(
            (val["costo_calculado"] - precio_manual_ref) / precio_manual_ref * 100.0, 2
        )
    semaforo = asignar_semaforo(
        id_temporales=len(val["id_temporales"]),
        bloqueos=bloqueos,
        desviacion_pct=desviacion_pct,
        precio_manual_ref=precio_manual_ref,
        sin_costo=bool(val["sin_costo"]),
    )
    return {
        "semáforo": semaforo,
        "id_temporales": len(val["id_temporales"]),
        "bloqueos": bloqueos,
        "advertencias": advertencias,
        "costo_calculado": val["costo_calculado"],
        "subtotales": val["subtotales"],
        "precio_manual_ref": precio_manual_ref,
        "desviacion_pct": desviacion_pct,
        "sin_costo": val["sin_costo"],
    }


# ---------------------------------------------------------------------------
# Cola y ejecución
# ---------------------------------------------------------------------------
def leer_cola(paquete: Optional[str] = None) -> list[dict[str, Any]]:
    if not COLA_CSV.exists():
        raise FileNotFoundError(
            f"No existe la cola Grupo C: {COLA_CSV}. Ejecute primero python setup_lab.py"
        )
    with open(COLA_CSV, "r", encoding="utf-8-sig", newline="") as f:
        filas = list(csv.DictReader(f))
    if paquete:
        filtro = _norm(paquete)
        filas = [
            r
            for r in filas
            if filtro in _norm(
                " ".join(
                    str(r.get(k) or "")
                    for k in ("paquete", "nivel_1", "nivel_2", "grupo_fuente")
                )
            )
        ]
    return filas


def _claves_con_borrador() -> dict[str, list[str]]:
    con = repo.conectar_laboratorio()
    try:
        rows = con.execute(
            "SELECT clave_concepto, estado, borrador_codigo FROM apu_borrador WHERE clave_concepto IS NOT NULL"
        ).fetchall()
        salida: dict[str, list[str]] = {}
        for r in rows:
            salida.setdefault(r["clave_concepto"], []).append(r["estado"])
        return salida
    finally:
        con.close()


def _procesar_una(
    fila: dict[str, Any],
    indice: int,
    run_id: str,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    sesion_id = f"loteC-{run_id}-{indice:04d}"
    builder = ApuBuilder(
        modelo=cfg["modelo"],
        base_url=cfg["base_url"],
        api_key=cfg["api_key"],
        sesion_id=sesion_id,
    )
    try:
        res = builder.generar_borrador(
            concepto=fila["concepto_descripcion"],
            unidad=fila.get("concepto_unidad") or "pza",
            alcance="suministro_colocacion",
            clave_concepto=fila["concepto_clave"],
        )
        return {
            "ok": True,
            "clave_concepto": fila["concepto_clave"],
            "borrador_codigo": res["borrador_codigo"],
            "confianza_global": res.get("confianza_global"),
            "componentes": res.get("componentes"),
        }
    except Exception as e:
        return {
            "ok": False,
            "clave_concepto": fila["concepto_clave"],
            "error": f"{type(e).__name__}: {e}",
        }


# ---------------------------------------------------------------------------
# Exportación Excel de revisión
# ---------------------------------------------------------------------------
def exportar_revision(
    filas_cola: list[dict[str, Any]],
    fallos: list[dict[str, Any]],
    ruta_xlsx: Path = REVISION_XLSX,
    canonico_db: Path = CANONICO_DB,
) -> dict[str, Any]:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    cola_por_clave = {r["concepto_clave"]: r for r in filas_cola}
    con_can = sqlite3.connect(f"file:{canonico_db.as_posix()}?mode=ro", uri=True)
    con_can.row_factory = sqlite3.Row
    con_lab = repo.conectar_laboratorio()
    registros: list[dict[str, Any]] = []
    try:
        placeholders = ",".join("?" for _ in cola_por_clave)
        drafts = []
        if cola_por_clave:
            drafts = con_lab.execute(
                f"SELECT * FROM apu_borrador WHERE clave_concepto IN ({placeholders}) ORDER BY creado_en, id",
                list(cola_por_clave.keys()),
            ).fetchall()
        for d in drafts:
            row = dict(d)
            clave = row.get("clave_concepto")
            cola = cola_por_clave.get(clave, {})
            ev = evaluar_borrador(row, con_can)
            registros.append(
                {
                    "semáforo": ev["semáforo"],
                    "clave_concepto": clave,
                    "concepto": row.get("concepto"),
                    "unidad": row.get("unidad"),
                    "paquete": cola.get("paquete"),
                    "grupo_fuente": cola.get("grupo_fuente"),
                    "prioridad": cola.get("prioridad"),
                    "borrador_codigo": row.get("borrador_codigo"),
                    "estado": row.get("estado"),
                    "confianza_global": row.get("confianza_global"),
                    "componentes": len(json.loads(row["payload_json"]).get("componentes", [])),
                    "id_temporales": ev["id_temporales"],
                    "bloqueos": "; ".join(ev["bloqueos"]),
                    "advertencias": "; ".join(ev["advertencias"][:6]),
                    "costo_calculado": ev["costo_calculado"],
                    "precio_manual_ref": ev["precio_manual_ref"],
                    "desviacion_pct": ev["desviacion_pct"],
                    "error_generacion": "",
                }
            )
    finally:
        con_lab.close()
        con_can.close()

    for f in fallos:
        cola = cola_por_clave.get(f.get("clave_concepto"), {})
        registros.append(
            {
                "semáforo": "ROJO",
                "clave_concepto": f.get("clave_concepto"),
                "concepto": cola.get("concepto_descripcion"),
                "unidad": cola.get("concepto_unidad"),
                "paquete": cola.get("paquete"),
                "grupo_fuente": cola.get("grupo_fuente"),
                "prioridad": cola.get("prioridad"),
                "borrador_codigo": "",
                "estado": "error_generacion",
                "confianza_global": None,
                "componentes": None,
                "id_temporales": 0,
                "bloqueos": "",
                "advertencias": "",
                "costo_calculado": None,
                "precio_manual_ref": None,
                "desviacion_pct": None,
                "error_generacion": f.get("error"),
            }
        )

    registros.sort(
        key=lambda r: (
            SEMAFORO_PRIORIDAD.get(r["semáforo"], 9),
            str(r.get("clave_concepto") or ""),
            str(r.get("borrador_codigo") or ""),
        )
    )

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Revision"
    columnas = [
        "semáforo", "clave_concepto", "concepto", "unidad", "paquete",
        "grupo_fuente", "prioridad", "borrador_codigo", "estado",
        "confianza_global", "componentes", "id_temporales", "bloqueos",
        "advertencias", "costo_calculado", "precio_manual_ref",
        "desviacion_pct", "error_generacion",
    ]
    ws.append(columnas)
    for c in range(1, len(columnas) + 1):
        cell = ws.cell(row=1, column=c)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", start_color="1F4E78", end_color="1F4E78")
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
    fills = {
        "VERDE": PatternFill("solid", start_color="C6EFCE", end_color="C6EFCE"),
        "AMARILLO": PatternFill("solid", start_color="FFEB9C", end_color="FFEB9C"),
        "ROJO": PatternFill("solid", start_color="FFC7CE", end_color="FFC7CE"),
    }
    for r in registros:
        ws.append([r.get(c) for c in columnas])
        fila = ws.max_row
        for c in range(1, len(columnas) + 1):
            ws.cell(row=fila, column=c).alignment = Alignment(vertical="top", wrap_text=True)
        ws.cell(row=fila, column=1).fill = fills.get(r["semáforo"], PatternFill())

    anchos = {
        "semáforo": 10, "clave_concepto": 18, "concepto": 60, "unidad": 8,
        "paquete": 24, "grupo_fuente": 20, "prioridad": 8, "borrador_codigo": 16,
        "estado": 14, "confianza_global": 10, "componentes": 10,
        "id_temporales": 10, "bloqueos": 45, "advertencias": 55,
        "costo_calculado": 14, "precio_manual_ref": 16, "desviacion_pct": 12,
        "error_generacion": 35,
    }
    for idx, nombre in enumerate(columnas, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = anchos.get(nombre, 16)

    ws_res = wb.create_sheet("Resumen")
    ws_res["A1"] = "Revisión lote Grupo C"
    ws_res["A1"].font = Font(bold=True, size=13)
    ws_res["A3"] = "Semáforo"
    ws_res["B3"] = "Borradores"
    conteo = {"VERDE": 0, "AMARILLO": 0, "ROJO": 0}
    for r in registros:
        conteo[r["semáforo"]] = conteo.get(r["semáforo"], 0) + 1
    for i, sem in enumerate(("ROJO", "AMARILLO", "VERDE"), start=4):
        ws_res[f"A{i}"] = sem
        ws_res[f"B{i}"] = conteo.get(sem, 0)
        ws_res[f"A{i}"].fill = fills[sem]
    ws_res["A8"] = "Total"
    ws_res["B8"] = len(registros)
    ws_res["A10"] = "Nota"
    ws_res["B10"] = "Semáforo calculado fuera del LLM; no promueve automáticamente a producción."

    ruta_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(ruta_xlsx)
    return {"ruta": str(ruta_xlsx), "total": len(registros), "conteo": conteo}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="Genera lote Grupo C y exporta revisión con oráculo silencioso")
    parser.add_argument("--limite", type=int, default=None, help="Máximo de conceptos a procesar")
    parser.add_argument("--concurrencia", type=int, default=1, help="Número de workers concurrentes")
    parser.add_argument("--reanudar", action="store_true", help="Saltar conceptos que ya tienen borrador")
    parser.add_argument("--paquete", default=None, help="Filtro opcional por paquete/nivel/grupo")
    args = parser.parse_args()

    cfg = cargar_config()
    if not cfg.get("api_key"):
        print("ERROR: Falta PONTEM_API_KEY en .secrets/.env")
        sys.exit(1)

    cola = leer_cola(args.paquete)
    if args.reanudar:
        existentes = _claves_con_borrador()
        cola = [
            r for r in cola
            if not any(est != "rechazado" for est in existentes.get(r["concepto_clave"], []))
        ]
    if args.limite is not None:
        cola = cola[: max(args.limite, 0)]
    print(f"[LOTE GRUPO C] a procesar: {len(cola)} conceptos (concurrencia={args.concurrencia})")

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    resultados: list[dict[str, Any]] = []
    fallos: list[dict[str, Any]] = []
    if cola:
        if args.concurrencia and args.concurrencia > 1:
            with ThreadPoolExecutor(max_workers=args.concurrencia) as pool:
                futuros = {
                    pool.submit(_procesar_una, fila, idx, run_id, cfg): fila
                    for idx, fila in enumerate(cola, start=1)
                }
                for fut in as_completed(futuros):
                    res = fut.result()
                    resultados.append(res)
                    if res.get("ok"):
                        print(f"  [OK] {res['clave_concepto']} -> {res['borrador_codigo']}")
                    else:
                        print(f"  [ERROR] {res['clave_concepto']}: {res['error']}")
        else:
            for idx, fila in enumerate(cola, start=1):
                res = _procesar_una(fila, idx, run_id, cfg)
                resultados.append(res)
                if res.get("ok"):
                    print(f"  [OK] {res['clave_concepto']} -> {res['borrador_codigo']}")
                else:
                    print(f"  [ERROR] {res['clave_concepto']}: {res['error']}")

    for r in resultados:
        if not r.get("ok"):
            fallos.append({"clave_concepto": r["clave_concepto"], "error": r["error"]})

    export = exportar_revision(leer_cola(None), fallos)
    print(
        f"[OK] Revisión exportada: {export['ruta']} "
        f"(total={export['total']}, conteo={export['conteo']})"
    )


if __name__ == "__main__":
    main()
