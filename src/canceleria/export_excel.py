"""
src/canceleria/export_excel.py
==============================
Exporta el libro de cancelería a Excel con 4 hojas y fórmulas dinámicas:
  1. Resumen
  2. Catálogo 102 Partidas
  3. Paramétrico por Grupo
  4. Calculadora APU
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.canceleria.apu import ParametrosAPU, obtener_jornales_referencia
from src.canceleria.model import (
    SUBTOTALES_PDF_ESPERADOS,
    ModeloParametrico,
    TOLERANCIA_SUBTOTAL,
    validar_subtotales,
)

_HEADER_FILL = PatternFill("solid", start_color="1F4E78", end_color="1F4E78")
_HEADER_FONT = Font(color="FFFFFF", bold=True)
_FLAG_FILL = PatternFill("solid", start_color="FFF2CC", end_color="FFF2CC")
_OK_FILL = PatternFill("solid", start_color="C6EFCE", end_color="C6EFCE")
_BAD_FILL = PatternFill("solid", start_color="FFC7CE", end_color="FFC7CE")
_TITLE_FONT = Font(bold=True, size=14, color="1F4E78")
_SUBTITLE_FONT = Font(bold=True, size=11, color="1F4E78")
_CURRENCY = '"$"#,##0.00'


def _encabezado(ws, fila: int, columnas: list[str]) -> None:
    for idx, nombre in enumerate(columnas, start=1):
        c = ws.cell(row=fila, column=idx, value=nombre)
        c.fill = _HEADER_FILL
        c.font = _HEADER_FONT
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _anchos(ws, anchos: dict[str, float]) -> None:
    for idx, nombre in enumerate([ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)], start=1):
        if isinstance(nombre, str) and nombre in anchos:
            ws.column_dimensions[get_column_letter(idx)].width = anchos[nombre]


def _hoja_catalogo(wb, partidas: list[dict[str, Any]]):
    ws = wb.create_sheet("Catálogo 102 Partidas")
    columnas = [
        "archivo_pdf", "folio", "no", "referencia", "descripcion", "familia",
        "perfil", "cristal", "acristalamiento", "ancho_m", "alto_m",
        "area_u_m2", "area_t_m2", "perim_t_ml", "cant", "uni",
        "p_unitario", "importe", "precio_m2", "banderas", "observaciones",
        "clave_concepto",
    ]
    _encabezado(ws, 1, columnas)
    for i, p in enumerate(partidas, start=2):
        ws.cell(row=i, column=1, value=p.get("archivo_pdf"))
        ws.cell(row=i, column=2, value=p.get("folio"))
        ws.cell(row=i, column=3, value=p.get("no"))
        ws.cell(row=i, column=4, value=p.get("referencia"))
        ws.cell(row=i, column=5, value=p.get("descripcion"))
        ws.cell(row=i, column=6, value=p.get("familia"))
        ws.cell(row=i, column=7, value=p.get("perfil"))
        ws.cell(row=i, column=8, value=p.get("cristal"))
        ws.cell(row=i, column=9, value=p.get("acristalamiento"))
        ws.cell(row=i, column=10, value=float(p.get("ancho_m") or 0.0))
        ws.cell(row=i, column=11, value=float(p.get("alto_m") or 0.0))
        ws.cell(row=i, column=12, value=f"=J{i}*K{i}")  # area_u_m2
        ws.cell(row=i, column=13, value=f"=L{i}*O{i}")  # area_t_m2
        ws.cell(row=i, column=14, value=f"=2*(J{i}+K{i})*O{i}")  # perim_t_ml
        ws.cell(row=i, column=15, value=float(p.get("cant") or 0.0))
        ws.cell(row=i, column=16, value=p.get("uni"))
        ws.cell(row=i, column=17, value=float(p.get("p_unitario") or 0.0))
        ws.cell(row=i, column=18, value=f"=O{i}*Q{i}")  # importe
        ws.cell(row=i, column=19, value=f'=IF(L{i}>0,Q{i}/L{i},"")')  # precio_m2
        banderas = ", ".join(p.get("banderas") or [])
        ws.cell(row=i, column=20, value=banderas)
        ws.cell(row=i, column=21, value="; ".join(p.get("observaciones") or []))
        ws.cell(row=i, column=22, value=p.get("clave_concepto"))
        for col in (10, 11, 12, 13, 14, 15, 19):
            ws.cell(row=i, column=col).number_format = "0.0000" if col in (10, 11, 12, 13) else "0.00"
        for col in (17, 18):
            ws.cell(row=i, column=col).number_format = _CURRENCY
        if banderas:
            ws.cell(row=i, column=20).fill = _FLAG_FILL
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:V{max(ws.max_row, 1)}"
    _anchos(
        ws,
        {
            "archivo_pdf": 30, "folio": 18, "no": 6, "referencia": 20,
            "descripcion": 38, "familia": 28, "perfil": 12, "cristal": 36,
            "acristalamiento": 14, "ancho_m": 9, "alto_m": 9, "area_u_m2": 10,
            "area_t_m2": 10, "perim_t_ml": 10, "cant": 7, "uni": 6,
            "p_unitario": 12, "importe": 12, "precio_m2": 11,
            "banderas": 42, "observaciones": 55, "clave_concepto": 24,
        },
    )
    return ws


def _hoja_resumen(wb, partidas: list[dict[str, Any]], last_row: int):
    ws = wb.create_sheet("Resumen", 0)
    ws["A1"] = "Cancelería PONTEM — Resumen de auditoría"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = "Fuente: canonico_lab.db → canceleria_items (9 cotizaciones, 102 partidas)"
    ws["A2"].font = Font(italic=True, color="666666")

    ws["A4"] = "Indicadores"
    ws["A4"].font = _SUBTITLE_FONT
    indicadores = [
        ("Partidas", f"=COUNTA('Catálogo 102 Partidas'!B2:B{last_row})"),
        ("Folios", f"=SUMPRODUCT(('Catálogo 102 Partidas'!B2:B{last_row}<>\"\")/COUNTIF('Catálogo 102 Partidas'!B2:B{last_row},'Catálogo 102 Partidas'!B2:B{last_row}&\"\"))"),
        ("Piezas", f"=SUM('Catálogo 102 Partidas'!O2:O{last_row})"),
        ("Área total (m2)", f"=SUM('Catálogo 102 Partidas'!M2:M{last_row})"),
        ("Importe total", f"=SUM('Catálogo 102 Partidas'!R2:R{last_row})"),
        ("Partidas con banderas", f"=COUNTIF('Catálogo 102 Partidas'!T2:T{last_row},\"<>\"&\"\")"),
    ]
    for i, (label, formula) in enumerate(indicadores, start=5):
        ws.cell(row=i, column=1, value=label).font = Font(bold=True)
        c = ws.cell(row=i, column=2, value=formula)
        if label == "Importe total":
            c.number_format = _CURRENCY
        if label == "Área total (m2)":
            c.number_format = "0.0000"

    ws["D4"] = "Validación de subtotales por folio (PDF vs suma de partidas, tolerancia ±$0.05)"
    ws["D4"].font = _SUBTITLE_FONT
    headers = ["Folio", "Archivo", "Líneas", "Subtotal PDF", "Subtotal calculado", "Diferencia", "¿Cuadra?", "Revisión"]
    for idx, h in enumerate(headers, start=4):
        c = ws.cell(row=5, column=idx, value=h)
        c.fill = _HEADER_FILL
        c.font = _HEADER_FONT
        c.alignment = Alignment(horizontal="center", wrap_text=True)
    subtotales = validar_subtotales(partidas)
    for r_idx, s in enumerate(subtotales, start=6):
        ws.cell(row=r_idx, column=4, value=s["folio"])
        ws.cell(row=r_idx, column=5, value=s.get("archivo_pdf"))
        ws.cell(row=r_idx, column=6, value=f"=COUNTIF('Catálogo 102 Partidas'!$B$2:$B${last_row},D{r_idx})")
        ws.cell(row=r_idx, column=7, value=float(s.get("subtotal_pdf") or 0.0)).number_format = _CURRENCY
        ws.cell(
            row=r_idx, column=8,
            value=f"=SUMIF('Catálogo 102 Partidas'!$B$2:$B${last_row},D{r_idx},'Catálogo 102 Partidas'!$R$2:$R${last_row})",
        ).number_format = _CURRENCY
        ws.cell(row=r_idx, column=9, value=f"=H{r_idx}-G{r_idx}").number_format = _CURRENCY
        ws.cell(row=r_idx, column=10, value=f'=IF(ABS(I{r_idx})<={TOLERANCIA_SUBTOTAL},"SÍ","NO")')
        ws.cell(row=r_idx, column=11, value="OK" if s["cuadra"] else "Revisar subtotal")
        ws.cell(row=r_idx, column=10).fill = _OK_FILL if s["cuadra"] else _BAD_FILL

    # Conteo de banderas
    fila_flag = 6 + len(subtotales) + 2
    ws.cell(row=fila_flag, column=1, value="Banderas de auditoría").font = _SUBTITLE_FONT
    codigos = sorted({b for p in partidas for b in (p.get("banderas") or [])})
    for i, codigo in enumerate(codigos, start=fila_flag + 1):
        ws.cell(row=i, column=1, value=codigo)
        ws.cell(
            row=i, column=2,
            value=f"=COUNTIF('Catálogo 102 Partidas'!$T$2:$T${last_row},\"*{codigo}*\")",
        )

    for col, ancho in {"A": 26, "B": 16, "C": 12, "D": 18, "E": 30, "F": 22, "G": 16, "H": 18, "I": 12, "J": 10, "K": 16}.items():
        ws.column_dimensions[col].width = ancho
    return ws


def _hoja_paramétrico(wb, modelo: ModeloParametrico, partidas: list[dict[str, Any]]):
    ws = wb.create_sheet("Paramétrico por Grupo")
    columnas = [
        "perfil", "cristal", "acristalamiento", "familia", "n",
        "C_tipo", "C_perfil_ml", "C_perfil_m2", "C_vidrio_m2",
        "C_area_total", "error_medio_pct", "metodo", "folios",
    ]
    _encabezado(ws, 1, columnas)
    grupos = modelo.listar_grupos()
    for i, g in enumerate(grupos, start=2):
        ws.cell(row=i, column=1, value=g["perfil"])
        ws.cell(row=i, column=2, value=g["cristal"])
        ws.cell(row=i, column=3, value=g["acristalamiento"])
        ws.cell(row=i, column=4, value=g["familia"])
        ws.cell(row=i, column=5, value=g["n"])
        ws.cell(row=i, column=6, value=g["C_tipo"]).number_format = _CURRENCY
        ws.cell(row=i, column=7, value=g["C_perfil_ml"]).number_format = _CURRENCY
        ws.cell(row=i, column=8, value=g["C_perfil_m2"]).number_format = _CURRENCY
        ws.cell(row=i, column=9, value=g["C_vidrio_m2"]).number_format = _CURRENCY
        ws.cell(row=i, column=10, value=f"=H{i}+I{i}").number_format = _CURRENCY
        ws.cell(row=i, column=11, value=g["error_medio_pct"])
        ws.cell(row=i, column=12, value=g["metodo"])
        ws.cell(row=i, column=13, value=g["folios"])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:M{max(ws.max_row, 1)}"
    _anchos(
        ws,
        {
            "perfil": 16, "cristal": 38, "acristalamiento": 14, "familia": 32,
            "n": 6, "C_tipo": 14, "C_perfil_ml": 14, "C_perfil_m2": 14,
            "C_vidrio_m2": 14, "C_area_total": 14, "error_medio_pct": 14,
            "metodo": 14, "folios": 40,
        },
    )
    fila_nota = max(ws.max_row, 1) + 2
    ws.cell(row=fila_nota, column=1, value=(
        "Ecuación: PU_sin_IVA = C_tipo + 2*(ancho+alto)*C_perfil_ml + "
        "(ancho*alto)*(C_perfil_m2 + C_vidrio_m2). WLS con peso = 1/PU; "
        "agrupación estricta por (perfil, cristal, acristalamiento, familia)."
    )).font = Font(italic=True)
    error_global = modelo.error_medio_global_pct(partidas)
    ws.cell(row=fila_nota + 1, column=1, value=f"Error medio global del modelo: {error_global:.3f}%")
    return ws


def _hoja_calculadora(
    wb,
    params: ParametrosAPU,
    modelo: Optional[ModeloParametrico] = None,
):
    ws = wb.create_sheet("Calculadora APU")
    ws["A1"] = "Calculadora APU de cancelería (fórmulas dinámicas)"
    ws["A1"].font = _TITLE_FONT
    ws["A2"] = "Edita las celdas amarillas (B4:B6 y B9:B20); las cantidades, costos y totales se recalculan."
    ws["A2"].font = Font(italic=True, color="666666")

    ws["A4"] = "Datos de la pieza"
    ws["A4"].font = _SUBTITLE_FONT
    ws["A5"] = "Ancho (m)"
    ws["B5"] = 1.20
    ws["A6"] = "Alto (m)"
    ws["B6"] = 1.50
    ws["A7"] = "Cantidad (piezas)"
    ws["B7"] = 1.0

    ws["A9"] = "Variables APU editables"
    ws["A9"].font = _SUBTITLE_FONT
    variables = [
        (10, "Salario jornada aluminero ($/jor)", float(params.salario_jornada_aluminero)),
        (11, "Salario jornada vidriero ($/jor)", float(params.salario_jornada_vidriero)),
        (12, "Herramienta menor (%)", float(params.herramienta_menor_pct)),
        (13, "Indirectos (%)", float(params.indirectos_pct)),
        (14, "Utilidad (%)", float(params.utilidad_pct)),
        (15, "IVA (%)", float(params.iva_pct)),
        (16, "Jornadas aluminero por m2 (jor/m2)", float(params.jor_m2_aluminero)),
        (17, "Piso aluminero por pieza (jor/pza)", float(params.jor_pieza_min_aluminero)),
        (18, "Jornadas vidriero por m2 (jor/m2)", float(params.jor_m2_vidriero)),
        (19, "Piso vidriero por pieza (jor/pza)", float(params.jor_pieza_min_vidriero)),
        (20, "Costo perfil ($/ml, editable)", float(params.costo_perfil_ml)),
        (21, "Costo vidrio ($/m2, editable)", float(params.costo_vidrio_m2)),
    ]
    for r, label, val in variables:
        ws.cell(row=r, column=1, value=label)
        c = ws.cell(row=r, column=2, value=val)
        c.fill = _FLAG_FILL
        if r in (12, 13, 14, 15):
            c.number_format = "0.00%"
        else:
            c.number_format = "0.0000" if r in (16, 17, 18, 19) else "#,##0.00"

    ws["A23"] = "Cantidades y rendimientos (independientes del salario)"
    ws["A23"].font = _SUBTITLE_FONT
    cantidades = [
        (24, "Área unitaria (m2)", "=B5*B6", "0.0000"),
        (25, "Área total (m2)", "=B24*B7", "0.0000"),
        (26, "Perímetro total (ml)", "=2*(B5+B6)*B7", "0.00"),
        (27, "Jornadas aluminero (jor)", "=MAX(B7*B17,B25*B16)", "0.0000"),
        (28, "Jornadas vidriero (jor)", "=MAX(B7*B19,B25*B18)", "0.0000"),
    ]
    for r, label, formula, fmt in cantidades:
        ws.cell(row=r, column=1, value=label)
        ws.cell(row=r, column=2, value=formula).number_format = fmt

    ws["A30"] = "Desglose APU"
    ws["A30"].font = _SUBTITLE_FONT
    headers = ["Concepto", "Tipo", "Unidad", "Cantidad", "Precio unitario", "Importe"]
    for idx, h in enumerate(headers, start=1):
        c = ws.cell(row=31, column=idx, value=h)
        c.fill = _HEADER_FILL
        c.font = _HEADER_FONT
    lineas = [
        (32, "Perfil de aluminio", "material", "ml", "=B26", "=B20", "=D32*E32"),
        (33, "Vidrio", "material", "m2", "=B25", "=B21", "=D33*E33"),
        (34, "Mano de obra aluminero", "mano_obra", "jor", "=B27", "=B10", "=D34*E34"),
        (35, "Mano de obra vidriero", "mano_obra", "jor", "=B28", "=B11", "=D35*E35"),
        (36, "Herramienta menor", "herramienta", "%MO", "=B12", "=F34+F35", "=D36*E36"),
    ]
    for r, concepto, tipo, unidad, cant_f, pu_f, imp_f in lineas:
        ws.cell(row=r, column=1, value=concepto)
        ws.cell(row=r, column=2, value=tipo)
        ws.cell(row=r, column=3, value=unidad)
        ws.cell(row=r, column=4, value=cant_f).number_format = "0.0000"
        ws.cell(row=r, column=5, value=pu_f).number_format = _CURRENCY
        ws.cell(row=r, column=6, value=imp_f).number_format = _CURRENCY

    ws["A38"] = "Totales"
    ws["A38"].font = _SUBTITLE_FONT
    totales = [
        (39, "Costo mano de obra", "=F34+F35"),
        (40, "Costo materiales", "=F32+F33"),
        (41, "Herramienta menor", "=F36"),
        (42, "Subtotal directo", "=B39+B40+B41"),
        (43, "Indirectos", "=B42*B13"),
        (44, "Utilidad", "=(B42+B43)*B14"),
        (45, "Precio sin IVA", "=B42+B43+B44"),
        (46, "IVA", "=B45*B15"),
        (47, "Precio con IVA", "=B45+B46"),
        (48, "Precio por m2 sin IVA", '=IF(B25>0,B45/B25,"")'),
    ]
    for r, label, formula in totales:
        ws.cell(row=r, column=1, value=label)
        ws.cell(row=r, column=2, value=formula).number_format = _CURRENCY

    if modelo is not None:
        ws["A50"] = "Referencia paramétrica (grupos calibrados)"
        ws["A50"].font = _SUBTITLE_FONT
        ws["A51"] = "Grupo exacto (perfil/cristal/acristalamiento/familia)"
        ws["B51"] = "(seleccionar en la app Streamlit)"
        ws["A52"] = "Grupos calibrados"
        ws["B52"] = len(modelo.grupos)
        ws["A53"] = "Error medio global (%)"
        ws["B53"] = modelo.error_medio_global_pct() if not modelo.grupos else round(
            sum(g.error_medio_pct * g.n for g in modelo.grupos.values())
            / max(sum(g.n for g in modelo.grupos.values()), 1), 3
        )

    ws.column_dimensions["A"].width = 38
    ws.column_dimensions["B"].width = 18
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 14
    ws.column_dimensions["E"].width = 16
    ws.column_dimensions["F"].width = 16
    return ws


def exportar_libro_canceleria(
    partidas: list[dict[str, Any]],
    modelo: Optional[ModeloParametrico],
    ruta: Path | str,
    params: Optional[ParametrosAPU] = None,
) -> str:
    """Genera el Excel de 4 hojas y devuelve la ruta."""
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    if params is None:
        ref = obtener_jornales_referencia()
        params = ParametrosAPU(
            salario_jornada_aluminero=float((ref.get("aluminero") or {}).get("costo_jornal") or 2702.81),
            salario_jornada_vidriero=float((ref.get("vidriero") or {}).get("costo_jornal") or 2430.60),
        )
    if modelo is None:
        from src.canceleria.model import calibrar_modelo
        modelo = calibrar_modelo(partidas)

    wb = openpyxl.Workbook()
    ws_cat = _hoja_catalogo(wb, partidas)
    wb.remove(wb.active)
    last_row = max(ws_cat.max_row, 2)
    _hoja_resumen(wb, partidas, last_row)
    _hoja_paramétrico(wb, modelo, partidas)
    _hoja_calculadora(wb, params, modelo)
    # Orden requerido: Resumen, Catálogo 102 Partidas, Paramétrico por Grupo, Calculadora APU
    wb.save(ruta)
    return str(ruta)


# Alias corto para la app y pruebas
exportar_catalogo_excel = exportar_libro_canceleria
