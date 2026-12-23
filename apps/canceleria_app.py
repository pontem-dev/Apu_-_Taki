"""
apps/canceleria_app.py
=======================
Interfaz Streamlit del módulo de cancelería paramétrica y APU (sin LLM).

Ejecutar:
    python -m streamlit run apps/canceleria_app.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from src.canceleria import apu as canc_apu
from src.canceleria import model as canc_model
from src.canceleria.export_excel import exportar_libro_canceleria

st.set_page_config(page_title="Cancelería PONTEM", layout="wide")


@st.cache_data(show_spinner="Cargando cancelería desde canonico_lab.db...")
def cargar_datos():
    partidas = canc_model.cargar_partidas()
    auditadas = canc_model.auditar_partidas(partidas)
    subtotales = canc_model.validar_subtotales(auditadas)
    modelo = canc_model.calibrar_modelo(auditadas)
    jornales = canc_apu.obtener_jornales_referencia()
    return auditadas, subtotales, modelo, jornales


st.title("Cancelería paramétrica y APU")
st.caption(
    "Fuente única: `canonico_lab.db` → `canceleria_items` (9 cotizaciones, 102 partidas). "
    "Este módulo no usa LLM ni modifica la base canónica."
)

try:
    partidas, subtotales, modelo, jornales = cargar_datos()
except Exception as exc:
    st.error(f"No se pudo cargar `canceleria_items` desde canonico_lab.db: {exc}")
    st.stop()

if not partidas:
    st.warning("La tabla canceleria_items está vacía.")
    st.stop()

df = pd.DataFrame(partidas)
df["banderas_txt"] = df["banderas"].apply(lambda xs: ", ".join(xs or []))
df["observaciones_txt"] = df["observaciones"].apply(lambda xs: "; ".join(xs or []))

# ---------------------------------------------------------------------------
# Sidebar: respaldos y recarga
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("Respaldo de datos")
    st.caption("Descarga las 102 partidas para respaldo o análisis externo.")
    st.download_button(
        "Descargar respaldo CSV",
        data=df.drop(columns=["banderas", "observaciones", "banderas_txt", "observaciones_txt"]).to_csv(index=False).encode("utf-8-sig"),
        file_name="canceleria_items_respaldo.csv",
        mime="text/csv",
    )
    st.download_button(
        "Descargar respaldo JSON",
        data=df.drop(columns=["banderas", "observaciones", "banderas_txt", "observaciones_txt"]).to_json(orient="records", force_ascii=False, indent=2).encode("utf-8"),
        file_name="canceleria_items_respaldo.json",
        mime="application/json",
    )
    if st.button("Recargar desde canonico_lab.db"):
        st.cache_data.clear()
        st.rerun()
    st.divider()
    st.caption(
        f"Jornal referencia aluminero: {((jornales.get('aluminero') or {}).get('nombre') or 'N/D')}\n\n"
        f"Jornal referencia vidriero: {((jornales.get('vidriero') or {}).get('nombre') or 'N/D')}"
    )

# ---------------------------------------------------------------------------
# Pestañas
# ---------------------------------------------------------------------------
tab_aud, tab_sim = st.tabs(["Auditoría de cotizaciones", "Simulador de partida y APU"])

with tab_aud:
    st.subheader("Auditoría de las 9 cotizaciones y 102 partidas")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Partidas", len(df))
    c2.metric("Folios", df["folio"].nunique())
    c3.metric("Piezas", f"{df['cant'].sum():,.0f}")
    c4.metric("Área total (m²)", f"{df['area_t_m2'].sum():,.2f}")
    c5.metric("Importe total", f"${df['importe'].sum():,.2f}")

    con_banderas = int((df["banderas"].apply(len) > 0).sum())
    subtotales_ok = sum(1 for s in subtotales if s["cuadra"])
    st.caption(
        f"Partidas con banderas de revisión: **{con_banderas}** · "
        f"Folios con subtotal válido (±$0.05): **{subtotales_ok}/{len(subtotales)}**"
    )

    st.markdown("**Filtros**")
    f1, f2, f3, f4, f5 = st.columns(5)
    archivos = ["Todos"] + sorted(df["archivo_pdf"].dropna().unique().tolist())
    folios = ["Todos"] + sorted(df["folio"].dropna().unique().tolist())
    perfiles = ["Todos"] + sorted(df["perfil"].dropna().unique().tolist())
    acrist = ["Todos"] + sorted(df["acristalamiento"].dropna().unique().tolist())
    banderas_opts = sorted({b for xs in df["banderas"] for b in (xs or [])})
    sel_archivo = f1.selectbox("Archivo PDF", archivos, key="f_archivo")
    sel_folio = f2.selectbox("Folio", folios, key="f_folio")
    sel_perfil = f3.selectbox("Perfil", perfiles, key="f_perfil")
    sel_acrist = f4.selectbox("Acristalamiento", acrist, key="f_acrist")
    sel_bandera = f5.selectbox("Bandera", ["Todas"] + banderas_opts, key="f_bandera")

    vista = df.copy()
    if sel_archivo != "Todos":
        vista = vista[vista["archivo_pdf"] == sel_archivo]
    if sel_folio != "Todos":
        vista = vista[vista["folio"] == sel_folio]
    if sel_perfil != "Todos":
        vista = vista[vista["perfil"] == sel_perfil]
    if sel_acrist != "Todos":
        vista = vista[vista["acristalamiento"] == sel_acrist]
    if sel_bandera != "Todas":
        vista = vista[vista["banderas"].apply(lambda xs: sel_bandera in (xs or []))]

    columnas_vista = [
        "folio", "no", "referencia", "descripcion", "familia", "perfil", "cristal",
        "acristalamiento", "ancho_m", "alto_m", "cant", "area_t_m2", "perim_t_ml",
        "p_unitario", "importe", "precio_m2", "banderas_txt", "observaciones_txt",
    ]
    st.dataframe(
        vista[columnas_vista],
        hide_index=True,
        width="stretch",
        alt="Tabla de auditoría de las 102 partidas de cancelería con banderas de revisión",
    )
    st.caption(f"Mostrando {len(vista)} de {len(df)} partidas.")

    st.markdown("**Validación de subtotales por folio (PDF vs suma de partidas, ±$0.05 MXN)**")
    df_sub = pd.DataFrame(subtotales)
    st.dataframe(
        df_sub[["folio", "archivo_pdf", "lineas", "piezas", "subtotal_pdf", "subtotal_calculado", "diferencia", "cuadra"]],
        hide_index=True,
        width="stretch",
        alt="Tabla de validación de subtotales por folio contra el PDF",
    )

    st.markdown("**Banderas de auditoría detectadas**")
    if banderas_opts:
        conteo = pd.DataFrame(
            [{"bandera": b, "partidas": int(df["banderas"].apply(lambda xs: b in (xs or [])).sum())} for b in banderas_opts]
        ).sort_values("partidas", ascending=False)
        st.bar_chart(conteo, x="bandera", y="partidas", alt="Conteo de banderas de auditoría por tipo")
    else:
        st.info("Sin banderas de auditoría.")

with tab_sim:
    st.subheader("Simulador de nueva partida (grupo técnico exacto)")
    st.caption(
        "Regla estricta similares-con-similares: solo se cotiza con un grupo exacto "
        "(perfil, cristal, acristalamiento, familia). No se promedian grupos distintos."
    )
    perfiles = sorted(df["perfil"].dropna().unique().tolist())
    cristales = sorted(df["cristal"].dropna().unique().tolist())
    acristalamientos = sorted(df["acristalamiento"].dropna().unique().tolist())
    familias = sorted(df["familia"].dropna().unique().tolist())

    grupo_default = sorted(modelo.grupos.values(), key=lambda g: (-g.n, g.familia, g.perfil))[0]
    s1, s2, s3, s4 = st.columns(4)
    sel_perfil = s1.selectbox(
        "Perfil", perfiles, index=perfiles.index(grupo_default.perfil), key="sim_perfil"
    )
    sel_cristal = s2.selectbox(
        "Cristal", cristales, index=cristales.index(grupo_default.cristal), key="sim_cristal"
    )
    sel_acrist = s3.selectbox(
        "Acristalamiento", acristalamientos, index=acristalamientos.index(grupo_default.acristalamiento), key="sim_acrist"
    )
    sel_familia = s4.selectbox(
        "Familia / tipo", familias, index=familias.index(grupo_default.familia), key="sim_familia"
    )

    m1, m2, m3 = st.columns(3)
    ancho = m1.number_input("Ancho (m)", min_value=0.05, value=1.20, step=0.01, format="%.2f", key="sim_ancho")
    alto = m2.number_input("Alto (m)", min_value=0.05, value=1.50, step=0.01, format="%.2f", key="sim_alto")
    cantidad = m3.number_input("Cantidad (piezas)", min_value=1.0, value=1.0, step=1.0, format="%.0f", key="sim_cant")

    coef = modelo.coeficientes(sel_perfil, sel_cristal, sel_acrist, sel_familia)
    if coef is None:
        st.warning(
            "No hay cotizaciones históricas para esta combinación técnica exacta. "
            "No se promedia con otros grupos; selecciona una combinación existente."
        )
        pred = None
    else:
        pred = modelo.predecir(sel_perfil, sel_cristal, sel_acrist, sel_familia, ancho, alto, cantidad)
        st.success(
            f"Grupo exacto encontrado: **{coef.familia}** · {coef.perfil} · {coef.acristalamiento} · "
            f"{coef.n} cotizaciones · método {coef.metodo} · error medio {coef.error_medio_pct:.2f}%"
        )

    p1, p2, p3, p4, p5 = st.columns(5)
    if pred:
        p1.metric("Precio paramétrico sin IVA (pieza)", f"${pred['precio_unitario_sin_iva']:,.2f}")
        p2.metric("Rango confianza ±10%", f"${pred['rango_min']:,.2f} – ${pred['rango_max']:,.2f}")
        p3.metric("Total sin IVA", f"${pred['precio_total_sin_iva']:,.2f}")
        p4.metric("Área total (m²)", f"{pred['area_t_m2']:.4f}")
        p5.metric("Perímetro total (ml)", f"{pred['perim_t_ml']:.2f}")
    else:
        p1.metric("Precio paramétrico sin IVA (pieza)", "—")
        p2.metric("Rango confianza ±10%", "—")
        p3.metric("Total sin IVA", "—")
        p4.metric("Área total (m²)", f"{ancho * alto * cantidad:.4f}")
        p5.metric("Perímetro total (ml)", f"{2 * (ancho + alto) * cantidad:.2f}")

    st.divider()
    st.subheader("Desglose APU editable")
    st.caption(
        "Las cantidades y jornadas son independientes del salario. "
        "Cambia salarios, porcentajes o costos de materiales para recalcular el APU."
    )

    jornal_alum = float((jornales.get("aluminero") or {}).get("costo_jornal") or canc_apu.ParametrosAPU().salario_jornada_aluminero)
    jornal_vid = float((jornales.get("vidriero") or {}).get("costo_jornal") or canc_apu.ParametrosAPU().salario_jornada_vidriero)

    with st.container(border=True):
        a1, a2, a3 = st.columns(3)
        sal_alum = a1.number_input(
            "Salario / jornada aluminero ($)",
            min_value=0.0, value=round(jornal_alum, 2), step=50.0, key="apu_sal_alum",
            help=f"Referencia editable desde v_cuadrilla_costo_jornal ({(jornales.get('aluminero') or {}).get('clave') or 'N/D'})",
        )
        sal_vid = a2.number_input(
            "Salario / jornada vidriero ($)",
            min_value=0.0, value=round(jornal_vid, 2), step=50.0, key="apu_sal_vid",
            help=f"Referencia editable desde v_cuadrilla_costo_jornal ({(jornales.get('vidriero') or {}).get('clave') or 'N/D'})",
        )
        costo_perfil = a3.number_input("Costo perfil ($/ml)", min_value=0.0, value=0.0, step=10.0, key="apu_c_perfil")

        b1, b2, b3, b4 = st.columns(4)
        costo_vidrio = b1.number_input("Costo vidrio ($/m²)", min_value=0.0, value=0.0, step=50.0, key="apu_c_vidrio")
        herr_pct = b2.number_input("Herramienta menor (%)", min_value=0.0, value=3.0, step=0.5, key="apu_herr")
        ind_pct = b3.number_input("Indirectos (%)", min_value=0.0, value=10.0, step=1.0, key="apu_ind")
        util_pct = b4.number_input("Utilidad (%)", min_value=0.0, value=10.0, step=1.0, key="apu_util")
        iva_pct = st.number_input("IVA (%)", min_value=0.0, value=16.0, step=1.0, key="apu_iva")

        with st.expander("Rendimientos híbridos configurables (jor/m² y piso por pieza)"):
            r1, r2, r3, r4 = st.columns(4)
            jor_m2_alum = r1.number_input("Jor/m² aluminero", min_value=0.0, value=0.167, step=0.001, format="%.3f", key="apu_jm2a")
            piso_alum = r2.number_input("Piso jor/pieza aluminero", min_value=0.0, value=0.25, step=0.01, key="apu_pa")
            jor_m2_vid = r3.number_input("Jor/m² vidriero", min_value=0.0, value=0.08, step=0.001, format="%.3f", key="apu_jm2v")
            piso_vid = r4.number_input("Piso jor/pieza vidriero", min_value=0.0, value=0.125, step=0.01, key="apu_pv")

    params = canc_apu.ParametrosAPU(
        salario_jornada_aluminero=float(sal_alum),
        salario_jornada_vidriero=float(sal_vid),
        herramienta_menor_pct=float(herr_pct) / 100.0,
        indirectos_pct=float(ind_pct) / 100.0,
        utilidad_pct=float(util_pct) / 100.0,
        iva_pct=float(iva_pct) / 100.0,
        jor_m2_aluminero=float(jor_m2_alum),
        jor_pieza_min_aluminero=float(piso_alum),
        jor_m2_vidriero=float(jor_m2_vid),
        jor_pieza_min_vidriero=float(piso_vid),
        costo_perfil_ml=float(costo_perfil),
        costo_vidrio_m2=float(costo_vidrio),
    )
    apu_res = canc_apu.calcular_apu(ancho, alto, cantidad, params)
    cant = apu_res["cantidades"]

    q1, q2, q3, q4, q5 = st.columns(5)
    q1.metric("Área total (m²)", f"{cant['area_m2']:.4f}")
    q2.metric("Perímetro total (ml)", f"{cant['perim_ml']:.2f}")
    q3.metric("Jornadas aluminero", f"{cant['jornadas_aluminero']:.3f}")
    q4.metric("Jornadas vidriero", f"{cant['jornadas_vidriero']:.3f}")
    q5.metric("Precio APU sin IVA", f"${apu_res['precio_sin_iva']:,.2f}")

    t1, t2, t3 = st.columns(3)
    t1.metric("Mano de obra", f"${apu_res['costo_mano_obra']:,.2f}")
    t2.metric("Materiales", f"${apu_res['costo_materiales']:,.2f}")
    t3.metric("Precio con IVA", f"${apu_res['precio_con_iva']:,.2f}")

    df_apu = pd.DataFrame(apu_res["lineas"])
    st.dataframe(df_apu, hide_index=True, width="stretch", alt="Desglose APU editable de la partida simulada")

    # Exportación Excel de 4 hojas
    try:
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            ruta_xlsx = tmp.name
        exportar_libro_canceleria(partidas, modelo, ruta_xlsx, params=params)
        st.download_button(
            "Descargar Excel de cancelería (4 hojas)",
            data=Path(ruta_xlsx).read_bytes(),
            file_name="cancelería_catalogo_apu.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        try:
            Path(ruta_xlsx).unlink(missing_ok=True)
        except Exception:
            pass
    except Exception as exc:
        st.warning(f"No se pudo generar el Excel: {exc}")
