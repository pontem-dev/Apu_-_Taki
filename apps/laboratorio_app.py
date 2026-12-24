"""
apps/laboratorio_app.py
=======================
Front end Streamlit del Laboratorio PONTEM.

Permite cambiar entre los tres asistentes:
  - Apu  → Análisis de Precios Unitarios (foco principal)
  - Tako → Takeoffs / cuantificación
  - Lain → Generación de DXF a partir de prompts (módulo en preparación)

Ejecutar:
    python -m streamlit run apps/laboratorio_app.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

import pandas as pd
import streamlit as st

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from src import apu_repository as repo
from src.apu_builder import ApuBuilder
from src.apu_cli import cargar_config
from src.apu_excel import exportar_borrador_a_excel, importar_excel_revisado
from src.apu_service import ErrorServicio, promover_staging
from src import apu_manual
from src.lain import service as lain_service
from src.lain.executor import ErrorLain
from src.apu_tools import HerramientasApu
from src.apu_models import BuscarInsumoArgs
from src.apu_guardrails import GuardrailViolation
from src.apu_repository import (
    listar_borradores,
    obtener_borrador_por_codigo,
    listar_insumos_pendientes,
    resolver_insumo_pendiente,
    listar_eventos_borrador,
    listar_correcciones,
    actualizar_estado_borrador,
    registrar_evento,
    conectar_laboratorio,
)

st.set_page_config(
    page_title="PONTEM · Laboratorio de Costos",
    page_icon=":material/architecture:",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ---------------------------------------------------------------------------
# Datos cacheados / utilidades
# ---------------------------------------------------------------------------
@st.cache_data(ttl=15, show_spinner=False)
def estadisticas_canonico() -> dict[str, Any]:
    ruta = repo.CANONICO_DB
    try:
        con = sqlite3.connect(f"file:{ruta.as_posix()}?mode=ro", uri=True)
        try:
            return {
                "conceptos": con.execute("SELECT COUNT(*) FROM conceptos WHERE activo=1").fetchone()[0],
                "apus": con.execute("SELECT COUNT(*) FROM apus WHERE es_vigente=1").fetchone()[0],
                "cuadrillas": con.execute("SELECT COUNT(*) FROM cuadrillas WHERE activo=1").fetchone()[0],
                "equipos": con.execute("SELECT COUNT(*) FROM equipos WHERE activo=1").fetchone()[0],
                "canceleria": con.execute("SELECT COUNT(*) FROM canceleria_items").fetchone()[0],
            }
        finally:
            con.close()
    except Exception:
        return {"conceptos": 0, "apus": 0, "cuadrillas": 0, "equipos": 0, "canceleria": 0}


@st.cache_data(ttl=10, show_spinner=False)
def borradores_cache() -> list[dict[str, Any]]:
    return listar_borradores()


def refrescar_datos() -> None:
    st.cache_data.clear()
    st.rerun()


def _construir_builder(sesion_id: Optional[str] = None) -> ApuBuilder:
    cfg = cargar_config()
    return ApuBuilder(
        modelo=cfg.get("modelo") or "deepseek-flash",
        base_url=cfg.get("base_url") or "https://api.deepseek.com",
        api_key=cfg.get("api_key") or "",
        sesion_id=sesion_id or repo.obtener_sesion_actual(),
    )


def _payload_a_df(payload: dict[str, Any]) -> pd.DataFrame:
    filas = []
    for i, c in enumerate(payload.get("componentes", []) or [], start=1):
        modo = c.get("modo_cantidad")
        if modo == "rendimiento":
            unidad_base = str(c.get("unidad") or "")
            unidad_tiempo = str(c.get("unidad_tiempo") or "")
            if unidad_base and unidad_tiempo and unidad_tiempo != unidad_base and "/" not in unidad_tiempo:
                medida = f"{c.get('rendimiento')} {unidad_base}/{unidad_tiempo}"
            else:
                medida = f"{c.get('rendimiento')} {unidad_tiempo or unidad_base}"
        else:
            medida = f"{c.get('cantidad')} {c.get('unidad') or ''}"
        filas.append(
            {
                "#": i,
                "Tipo": c.get("tipo"),
                "Clave": c.get("clave") or c.get("id_temporal") or "SIN CLAVE",
                "Descripción": c.get("descripcion"),
                "Cantidad / Rend.": medida.strip(),
                "Desperdicio": f"{float(c.get('factor_desperdicio') or 0) * 100:g}%",
                "Confianza": float(c.get("confianza") or 0),
                "Estimado": "Sí" if c.get("es_estimado") else "No",
                "Revisión": "Sí" if c.get("requiere_revision") else "No",
                "Nota": c.get("nota") or "",
            }
        )
    return pd.DataFrame(filas)


def _df_edicion_componentes(payload: dict[str, Any]) -> pd.DataFrame:
    filas = []
    for i, c in enumerate(payload.get("componentes", []) or [], start=1):
        filas.append(
            {
                "#": i,
                "tipo": c.get("tipo") or "material",
                "clave": c.get("clave") or "",
                "id_temporal": c.get("id_temporal") or "",
                "descripcion": c.get("descripcion") or "",
                "unidad": c.get("unidad") or "",
                "unidad_tiempo": c.get("unidad_tiempo") or "",
                "modo_cantidad": c.get("modo_cantidad") or "cantidad",
                "cantidad": c.get("cantidad"),
                "rendimiento": c.get("rendimiento"),
                "factor_desperdicio": float(c.get("factor_desperdicio") or 0.0),
                "es_porcentual": bool(c.get("es_porcentual")),
                "es_estimado": bool(c.get("es_estimado")),
                "requiere_revision": bool(c.get("requiere_revision")),
                "confianza": float(c.get("confianza") or 0.0),
                "fuente_componente": c.get("fuente_componente") or "",
                "nota": c.get("nota") or "",
            }
        )
    return pd.DataFrame(filas)


def _valor_limpio(valor: Any) -> Any:
    if valor is None:
        return None
    try:
        if pd.isna(valor):
            return None
    except Exception:
        pass
    return valor


def _df_a_componentes(df: pd.DataFrame) -> list[dict[str, Any]]:
    componentes: list[dict[str, Any]] = []
    for _, row in df.iterrows():
        def _txt(campo: str) -> Optional[str]:
            v = _valor_limpio(row.get(campo))
            if v is None:
                return None
            s = str(v).strip()
            return s or None

        def _num(campo: str) -> Optional[float]:
            v = _valor_limpio(row.get(campo))
            if v is None or v == "":
                return None
            return float(v)

        def _bool(campo: str) -> bool:
            v = _valor_limpio(row.get(campo))
            return bool(v) if v is not None else False

        componente = {
            "tipo": _txt("tipo") or "material",
            "clave": _txt("clave"),
            "id_temporal": _txt("id_temporal"),
            "descripcion": _txt("descripcion") or "",
            "unidad": _txt("unidad") or "",
            "unidad_tiempo": _txt("unidad_tiempo"),
            "modo_cantidad": _txt("modo_cantidad") or "cantidad",
            "cantidad": _num("cantidad"),
            "rendimiento": _num("rendimiento"),
            "factor_desperdicio": _num("factor_desperdicio") or 0.0,
            "es_porcentual": _bool("es_porcentual"),
            "es_estimado": _bool("es_estimado"),
            "requiere_revision": _bool("requiere_revision"),
            "confianza": _num("confianza") if _num("confianza") is not None else 0.0,
            "fuente_componente": _txt("fuente_componente"),
            "nota": _txt("nota"),
        }
        componentes.append(componente)
    return componentes


def _estado_badge(estado: str) -> str:
    return {
        "borrador_ia": "Borrador IA",
        "en_revision": "En revisión",
        "aprobado": "Aprobado",
        "rechazado": "Rechazado",
        "promovido": "Promovido",
    }.get(estado, estado)


def _fecha_corta(valor: Any) -> str:
    return str(valor or "")[:19].replace("T", " ")


def _leer_propuestas_staging(ruta_db: str) -> list[dict[str, Any]]:
    """Lee (solo lectura) las propuestas registradas en costos_staging.db para mostrarlas en el lab."""
    if not ruta_db or not str(ruta_db).strip():
        return []
    ruta = Path(str(ruta_db).strip()).expanduser()
    if not ruta.is_file():
        return []
    try:
        con = sqlite3.connect(f"file:{ruta.as_posix()}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            existe = con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='propuesta_costeo'"
            ).fetchone()
            if not existe:
                return []
            filas = con.execute(
                "SELECT id, borrador_codigo, clave_concepto, accion, estado_costeo, "
                "aprobado_por_lab, substr(payload_hash, 1, 12) AS payload_hash, "
                "creado_en, notas FROM propuesta_costeo ORDER BY id DESC LIMIT 50"
            ).fetchall()
            return [dict(f) for f in filas]
        finally:
            con.close()
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Encabezado y selector de asistente
# ---------------------------------------------------------------------------
st.title("PONTEM · Laboratorio de Costos")
st.caption("Tres especialistas en una sola mesa de trabajo. Enfoque actual: **Apu**.")

asistente = st.segmented_control(
    "Asistente",
    options=["Apu", "Tako", "Lain"],
    default="Apu",
    selection_mode="single",
    key="asistente",
    required=True,
)
if not asistente:
    asistente = "Apu"

# ---------------------------------------------------------------------------
# Sidebar: estado del laboratorio y gestor de borradores (Apu)
# ---------------------------------------------------------------------------
with st.sidebar:
    st.markdown("### Laboratorio PONTEM")
    stats = estadisticas_canonico()
    st.caption(
        f"Canónico (solo lectura): {stats['conceptos']:,} conceptos · "
        f"{stats['apus']:,} APUs · {stats['cuadrillas']:,} cuadrillas · "
        f"{stats['equipos']:,} equipos"
    )
    st.caption(f"Canceleria: {stats['canceleria']} partidas en catálogo.")
    st.divider()

    if asistente == "Apu":
        if st.button("Nuevo borrador", icon=":material/add:", width="stretch"):
            st.session_state["apu_codigo_activo"] = None
            st.rerun()

        drafts = borradores_cache()
        if drafts:
            opciones = [""] + [d["borrador_codigo"] for d in drafts]
            activo = st.session_state.get("apu_codigo_activo")
            idx = opciones.index(activo) if activo in opciones else 0
            st.markdown("**Borradores recientes**")
            for d in drafts[:12]:
                estado = _estado_badge(d.get("estado", ""))
                seleccionado = d["borrador_codigo"] == activo
                etiqueta = f"{d['borrador_codigo']} · {estado}"
                if st.button(
                    etiqueta,
                    key=f"side_draft_{d['borrador_codigo']}",
                    width="stretch",
                    type="primary" if seleccionado else "secondary",
                    help=str(d.get("concepto") or "")[:160],
                ):
                    st.session_state["apu_codigo_activo"] = d["borrador_codigo"]
                    st.rerun()
        else:
            st.caption("Aún no hay borradores en el laboratorio.")
        st.divider()
        st.caption(
            "Canceleria paramétrica (sin LLM):\n"
            "`python -m streamlit run apps/canceleria_app.py`"
        )
    elif asistente == "Tako":
        st.caption("Tako: cuantificación y takeoffs. Usa el panel principal.")
    else:
        st.caption("Lain: generación de esquemas DXF. Usa el panel principal.")


# ===========================================================================
# APU
# ===========================================================================
def render_apu() -> None:
    st.header("Apu · Análisis de Precios Unitarios")
    st.caption(
        "Genera, revisa, valida y promueve borradores de APU. "
        "El LLM nunca ve precios; el catálogo canónico se consulta en solo lectura."
    )
    cfg = cargar_config()
    if not cfg.get("api_key"):
        st.warning(
            "Falta `PONTEM_API_KEY` en `.secrets/.env`. Puedes revisar borradores existentes, "
            "pero no generar nuevos hasta configurarla."
        )

    tab_gen, tab_manual, tab_rev, tab_catalogo = st.tabs(
        ["Nuevo borrador", "Captura manual", "Revisar borrador", "Catálogo"]
    )

    # -----------------------------------------------------------------------
    # TAB: Nuevo borrador
    # -----------------------------------------------------------------------
    with tab_gen:
        st.subheader("Generar borrador desde lenguaje natural")
        st.caption(
            "Describe el concepto como lo dirías en obra (unidad y alcance opcionales). "
            "Apu consulta el catálogo, RAG, cuadrillas/equipos y referencias técnicas."
        )
        with st.form("form_generar_apu", border=True):
            concepto = st.text_area(
                "Concepto",
                placeholder='Ej. "muro de tablaroca de 1/2 pulgada con bastidor metálico a dos caras"',
                height=90,
            )
            c1, c2, c3 = st.columns(3)
            unidad = c1.text_input("Unidad", value="m2", help="Ej. m2, m3, ml, pza, jor")
            clave = c2.text_input(
                "Clave de concepto (opcional)",
                value="",
                help="Si lo dejas vacío, se asigna una clave provisional PRE-XXXX",
            )
            alcance = c3.selectbox(
                "Alcance",
                ["ambiguo", "suministro_colocacion", "suministro"],
                index=0,
                help="ambiguo = suministro + colocación con alertas de revisión",
            )
            enviar = st.form_submit_button(
                "Generar borrador con Apu",
                type="primary",
                icon=":material/auto_awesome:",
                disabled=not bool(cfg.get("api_key")),
            )

        if enviar:
            if not concepto.strip() or len(concepto.strip()) < 3:
                st.error("Escribe un concepto de al menos 3 caracteres.")
            else:
                try:
                    with st.status("Apu está trabajando...", expanded=True) as status:
                        st.write("Consultando catálogo, RAG y herramientas...")
                        builder = _construir_builder()
                        resultado = builder.generar_borrador(
                            concepto=concepto.strip(),
                            unidad=unidad.strip() or "m2",
                            alcance=alcance,
                            clave_concepto=clave.strip() or None,
                        )
                        st.write(
                            f"Borrador `{resultado['borrador_codigo']}` generado con "
                            f"{resultado['componentes']} componentes."
                        )
                        status.update(label="Borrador generado", state="complete", expanded=False)
                    st.session_state["apu_codigo_activo"] = resultado["borrador_codigo"]
                    st.session_state["apu_ultimo_resultado"] = resultado
                    st.cache_data.clear()
                    st.rerun()
                except GuardrailViolation as exc:
                    st.error(f"Guardrails bloquearon el borrador: {exc}")
                except Exception as exc:
                    st.error(f"No se pudo generar el borrador: {exc}")

    # -----------------------------------------------------------------------
    # TAB: Captura manual (fallback si Apu no encuentra/complete insumos)
    # -----------------------------------------------------------------------
    with tab_manual:
        st.subheader("Captura manual de insumos y normalización")
        st.caption(
            "Si Apu no encuentra o no completa un APU, escribe aquí tus insumos en texto libre "
            "(ej. `0.5 m3 concreto f'c=250`, `2 jor cuadrilla albañil`). El sistema normaliza "
            "cada línea contra el catálogo canónico (sin precios) y tú eliges la coincidencia."
        )
        activo_manual = st.session_state.get("apu_codigo_activo")
        opciones_destino = ["Crear borrador manual nuevo"]
        if activo_manual:
            opciones_destino.append(f"Agregar al borrador activo ({activo_manual})")
        destino_manual = st.segmented_control(
            "Destino de la captura",
            opciones_destino,
            default=opciones_destino[0],
            selection_mode="single",
            required=True,
            key=f"manual_destino_{activo_manual or 'nuevo'}",
        )
        if not destino_manual:
            destino_manual = opciones_destino[0]
        crear_nuevo_manual = destino_manual == opciones_destino[0]

        if crear_nuevo_manual:
            mc1, mc2, mc3, mc4 = st.columns([2.5, 1, 1.2, 1.3])
            concepto_manual = mc1.text_input(
                "Concepto del nuevo borrador",
                placeholder="Ej. poste enterrado y embebido en concreto",
                key="manual_concepto",
            )
            unidad_manual = mc2.text_input("Unidad", value="m2", key="manual_unidad")
            clave_manual = mc3.text_input("Clave concepto (opcional)", value="", key="manual_clave")
            alcance_manual = mc4.selectbox(
                "Alcance",
                ["ambiguo", "suministro_colocacion", "suministro"],
                index=0,
                key="manual_alcance",
            )
        else:
            datos_act = obtener_borrador_por_codigo(activo_manual) if activo_manual else None
            if datos_act:
                st.info(
                    f"Se agregarán componentes al borrador **{activo_manual}** · "
                    f"{datos_act.get('concepto')} (estado: {_estado_badge(datos_act.get('estado', ''))})."
                )

        texto_lineas = st.text_area(
            "Insumos (uno por línea: cantidad unidad descripción)",
            height=150,
            placeholder=(
                "0.5 m3 concreto f'c=250 tma 19 mm\n"
                "1.5 m3 excavacion manual en cepa terreno tipo I\n"
                "0.25 jor cuadrilla albañil\n"
                "12 pza tornillo S1 panel yeso"
            ),
            key="manual_lineas_texto",
        )
        if st.button("Normalizar líneas contra catálogo", icon=":material/search:", key="manual_btn_normalizar"):
            norm = apu_manual.normalizar_lineas_manuales(texto_lineas)
            if not norm:
                st.warning("Escribe al menos una línea de insumo y vuelve a intentar.")
            else:
                st.session_state["manual_lineas_norm"] = norm
                st.session_state["manual_norm_id"] = int(st.session_state.get("manual_norm_id", 0)) + 1
                st.session_state.pop("manual_ultimo_error", None)

        norm_id = int(st.session_state.get("manual_norm_id", 0))
        norm_lineas = st.session_state.get("manual_lineas_norm", [])
        componentes_manuales: list[dict[str, Any]] = []
        errores_manual: list[str] = []

        if norm_lineas:
            st.markdown("##### Revisa las coincidencias y cantidades")
            for i, item in enumerate(norm_lineas, start=1):
                clave_key = f"man_{norm_id}_{i}"
                candidatos = item.get("candidatos") or []
                with st.container(border=True):
                    st.markdown(f"**{i}. {item.get('linea_original')}**")
                    if candidatos:
                        opciones_cand = [
                            f"{c.get('clave')} · {c.get('tipo')} · {c.get('unidad')} · "
                            f"{str(c.get('descripcion') or '')[:95]} (coincidencia {float(c.get('coincidencia') or 0):.2f})"
                            for c in candidatos
                        ]
                        sel = st.selectbox(
                            "Coincidencia normalizada",
                            opciones_cand,
                            key=f"{clave_key}_cand",
                        )
                        elegido = candidatos[opciones_cand.index(sel)]
                        clave_elegida = str(elegido.get("clave") or "")
                        tipo_elegido = str(elegido.get("tipo") or "material")
                        desc_elegida = str(elegido.get("descripcion") or item.get("descripcion") or "")
                        unidad_elegida = str(elegido.get("unidad") or item.get("unidad") or "")
                    else:
                        st.warning(
                            "Sin coincidencias automáticas. Escribe una clave manual o ajusta la descripción."
                        )
                        cm1, cm2 = st.columns(2)
                        clave_elegida = cm1.text_input("Clave manual", key=f"{clave_key}_claveman")
                        tipo_elegido = cm2.selectbox(
                            "Tipo",
                            ["material", "mano_obra", "equipo", "herramienta", "auxiliar"],
                            key=f"{clave_key}_tipoman",
                        )
                        desc_elegida = str(item.get("descripcion") or "")
                        unidad_elegida = str(item.get("unidad") or "")

                    c1, c2, c3, c4, c5, c6 = st.columns([0.6, 1.2, 1.0, 1.1, 1.1, 1.4])
                    usar = c1.checkbox("Usar", value=True, key=f"{clave_key}_usar")
                    cantidad = c2.number_input(
                        "Cantidad",
                        min_value=0.0,
                        value=float(item.get("cantidad") or 1.0),
                        step=0.1,
                        format="%.4f",
                        key=f"{clave_key}_cant",
                    )
                    unidad = c3.text_input("Unidad", value=unidad_elegida, key=f"{clave_key}_uni")
                    modo = c4.selectbox("Modo", ["cantidad", "rendimiento"], key=f"{clave_key}_modo")
                    rendimiento = c5.number_input(
                        "Rendimiento",
                        min_value=0.0,
                        value=0.0,
                        step=0.5,
                        format="%.4f",
                        disabled=(modo != "rendimiento"),
                        key=f"{clave_key}_rend",
                    )
                    unidad_tiempo = c6.text_input(
                        "Unidad tiempo",
                        value=("jor" if tipo_elegido == "mano_obra" else ""),
                        disabled=(modo != "rendimiento"),
                        key=f"{clave_key}_ut",
                    )

                    d1, d2, d3, d4 = st.columns([1, 1, 1, 4])
                    desperdicio_pct = d1.number_input(
                        "Desperdicio (%)", min_value=0.0, value=0.0, step=0.5, key=f"{clave_key}_desp"
                    )
                    es_porcentual = d2.checkbox("Porcentual", value=False, key=f"{clave_key}_pct")
                    confianza_man = d3.number_input(
                        "Confianza", min_value=0.0, max_value=1.0, value=0.8, step=0.05, key=f"{clave_key}_conf"
                    )
                    descripcion_man = d4.text_input(
                        "Descripción", value=desc_elegida, key=f"{clave_key}_desc"
                    )

                    if usar:
                        comp: dict[str, Any] = {
                            "tipo": tipo_elegido,
                            "clave": clave_elegida.strip() or None,
                            "descripcion": descripcion_man.strip(),
                            "unidad": unidad.strip(),
                            "modo_cantidad": modo,
                            "factor_desperdicio": float(desperdicio_pct) / 100.0,
                            "es_porcentual": bool(es_porcentual),
                            "es_estimado": False,
                            "requiere_revision": False,
                            "confianza": float(confianza_man),
                            "nota": f"Captura manual normalizada (línea {i})",
                        }
                        if modo == "rendimiento":
                            if rendimiento <= 0:
                                errores_manual.append(f"Línea {i}: rendimiento debe ser mayor que 0")
                            comp["rendimiento"] = float(rendimiento)
                            comp["unidad_tiempo"] = unidad_tiempo.strip() or unidad.strip()
                        else:
                            comp["cantidad"] = float(cantidad)
                        if not comp["clave"]:
                            errores_manual.append(f"Línea {i}: falta clave normalizada")
                        if not comp["descripcion"]:
                            errores_manual.append(f"Línea {i}: falta descripción")
                        if not comp["unidad"]:
                            errores_manual.append(f"Línea {i}: falta unidad")
                        componentes_manuales.append(comp)

            for err in errores_manual:
                st.error(err)
            if not componentes_manuales:
                st.info("Marca al menos una línea como «Usar» para agregarla.")
            else:
                etiqueta_btn = (
                    "Crear borrador manual"
                    if crear_nuevo_manual
                    else f"Agregar {len(componentes_manuales)} componentes al borrador activo"
                )
                if st.button(
                    etiqueta_btn,
                    type="primary",
                    icon=":material/save:",
                    disabled=bool(errores_manual),
                    key="manual_btn_guardar",
                ):
                    try:
                        if crear_nuevo_manual:
                            res = apu_manual.crear_borrador_manual(
                                concepto=concepto_manual if "concepto_manual" in locals() else "",
                                unidad=unidad_manual if "unidad_manual" in locals() else "pza",
                                componentes=componentes_manuales,
                                clave_concepto=(clave_manual.strip() or None) if "clave_manual" in locals() else None,
                                alcance=alcance_manual if "alcance_manual" in locals() else "ambiguo",
                            )
                            st.session_state["apu_codigo_activo"] = res["borrador_codigo"]
                            st.success(
                                f"Borrador manual {res['borrador_codigo']} creado con "
                                f"{res['componentes']} componentes."
                            )
                        else:
                            res = apu_manual.agregar_componentes_manuales(
                                activo_manual, componentes_manuales
                            )
                            st.success(
                                f"Se agregaron {res['agregados']} componentes a {res['borrador_codigo']}."
                            )
                        st.session_state.pop("manual_lineas_norm", None)
                        st.session_state.pop("manual_ultimo_error", None)
                        refrescar_datos()
                    except Exception as exc:
                        st.error(f"No se pudo guardar la captura manual: {exc}")

    # -----------------------------------------------------------------------
    # TAB: Revisar borrador
    # -----------------------------------------------------------------------
    with tab_rev:
        codigo = st.session_state.get("apu_codigo_activo")
        if not codigo:
            st.info(
                "Selecciona un borrador en la barra lateral o genera uno nuevo en la pestaña "
                "«Nuevo borrador»."
            )
            drafts = borradores_cache()
            if drafts:
                st.markdown("**Borradores disponibles**")
                df_d = pd.DataFrame(
                    [
                        {
                            "Código": d["borrador_codigo"],
                            "Estado": _estado_badge(d.get("estado")),
                            "Clave": d.get("clave_concepto") or "",
                            "Concepto": d.get("concepto"),
                            "Unidad": d.get("unidad"),
                            "Componentes": len(json.loads(d["payload_json"]).get("componentes", [])),
                            "Confianza": d.get("confianza_global"),
                            "Creado": _fecha_corta(d.get("creado_en")),
                        }
                        for d in drafts[:25]
                    ]
                )
                st.dataframe(
                    df_d,
                    width="stretch",
                    hide_index=True,
                    alt="Lista de borradores de APU en el laboratorio",
                )
            return

        datos = obtener_borrador_por_codigo(codigo)
        if not datos:
            st.error(f"El borrador {codigo} ya no existe en la base del laboratorio.")
            st.session_state["apu_codigo_activo"] = None
            return

        payload = json.loads(datos["payload_json"])
        pendientes = listar_insumos_pendientes(borrador_id=datos["id"], estado=None)
        pendientes_abiertos = [p for p in pendientes if p.get("estado") == "pendiente"]
        estado = datos.get("estado") or ""
        alertas = payload.get("alertas") or []
        supuestos = payload.get("supuestos") or []

        with st.container(border=True):
            h1, h2, h3 = st.columns([3, 1, 1])
            h1.markdown(f"#### {datos.get('concepto')}")
            h1.caption(
                f"Código **{datos['borrador_codigo']}** · Clave **{datos.get('clave_concepto') or '—'}** · "
                f"Unidad **{datos.get('unidad')}** · Alcance **{datos.get('alcance')}** · "
                f"Creado {_fecha_corta(datos.get('creado_en'))}"
            )
            h2.metric("Estado", _estado_badge(estado))
            h3.metric("Confianza", f"{float(datos.get('confianza_global') or 0):.2f}")

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Componentes", len(payload.get("componentes", []) or []))
            m2.metric("Pendientes", len(pendientes_abiertos))
            m3.metric("Alertas", len(alertas))
            m4.metric("Supuestos", len(supuestos))
            m5.metric("APU análogo", datos.get("base_similar_id") or "—")

        sub_matriz, sub_edit, sub_rev, sub_pend, sub_hist, sub_exp = st.tabs(
            [
                "Matriz de componentes",
                "Editar y normalizar",
                "Revisión y validación",
                "Insumos pendientes",
                "Bitácora / Diff",
                "Excel y promoción",
            ]
        )

        with sub_matriz:
            df_comp = _payload_a_df(payload)
            st.dataframe(
                df_comp,
                width="stretch",
                hide_index=True,
                alt=f"Matriz de componentes del borrador {codigo}",
            )
            st.caption(
                "Para corregir la matriz usa la pestaña «Editar y normalizar» (o Excel revisado)."
            )

        with sub_edit:
            st.markdown("##### 1. Fallas detectadas en la propuesta de Apu")
            fallas: list[str] = []
            for i, c in enumerate(payload.get("componentes", []) or [], start=1):
                clave = c.get("clave")
                temp = c.get("id_temporal")
                desc = str(c.get("descripcion") or "")[:70]
                if temp:
                    fallas.append(f"#{i} {desc}: insumo temporal pendiente `{temp}` sin clave oficial")
                elif not clave:
                    fallas.append(f"#{i} {desc}: sin clave normalizada")
                elif c.get("requiere_revision"):
                    fallas.append(f"#{i} {desc}: marcado requiere_revision")
                elif c.get("es_estimado"):
                    fallas.append(f"#{i} {desc}: marcado como estimado")
            if fallas:
                for f in fallas:
                    st.warning(f)
            else:
                st.success(
                    "Apu no reportó componentes sin clave, temporales, estimados ni marcados para revisión."
                )

            st.markdown("##### 2. Edición manual de la matriz")
            st.caption(
                "Corrige descripciones, claves, cantidades/rendimientos, desperdicio o confianza. "
                "Al guardar, Apu valida el contrato y registra el diff IA vs humano."
            )
            df_edit = _df_edicion_componentes(payload)
            editado = st.data_editor(
                df_edit,
                num_rows="fixed",
                width="stretch",
                hide_index=True,
                disabled=["#"],
                key=f"editor_matriz_{codigo}",
            )
            if st.button(
                "Guardar cambios de la matriz",
                icon=":material/save:",
                key=f"btn_guardar_matriz_{codigo}",
            ):
                try:
                    comps_editados = _df_a_componentes(editado)
                    res = apu_manual.guardar_componentes_editados(
                        codigo, comps_editados, actor="USUARIO"
                    )
                    st.success(
                        f"Matriz guardada: {res['componentes']} componentes validados y diff registrado."
                    )
                    refrescar_datos()
                except Exception as exc:
                    st.error(f"No se pudo guardar la matriz: {exc}")

            st.divider()
            st.markdown("##### 3. Normalizador asistido de un componente")
            st.caption(
                "Elige un componente, busca coincidencias en catálogo y aplica la que corresponda. "
                "Si el insumo no existe, créalo en el paso 4."
            )
            comps_actual = payload.get("componentes", []) or []
            if comps_actual:
                opciones_comp = [
                    f"#{i} · {c.get('tipo')} · {c.get('clave') or c.get('id_temporal') or 'SIN CLAVE'} · "
                    f"{str(c.get('descripcion') or '')[:60]}"
                    for i, c in enumerate(comps_actual, start=1)
                ]
                with st.form("form_normalizar_componente", border=True):
                    sel_comp_label = st.selectbox(
                        "Componente a normalizar",
                        opciones_comp,
                        key=f"norm_comp_label_{codigo}",
                    )
                    idx_sel = opciones_comp.index(sel_comp_label) if sel_comp_label in opciones_comp else 0
                    comp_sel = comps_actual[idx_sel]
                    texto_norm = st.text_input(
                        "Texto a buscar en catálogo",
                        value=str(comp_sel.get("descripcion") or ""),
                        key=f"norm_texto_{codigo}_{idx_sel}",
                    )
                    tipo_norm = st.selectbox(
                        "Filtrar tipo (opcional)",
                        ["Todos", "material", "mano_obra", "equipo", "herramienta", "auxiliar"],
                        key=f"norm_tipo_{codigo}_{idx_sel}",
                    )
                    btn_buscar_norm = st.form_submit_button(
                        "Buscar coincidencias", icon=":material/search:"
                    )
                if btn_buscar_norm:
                    cands = apu_manual.normalizar_insumo_manual(
                        texto_norm,
                        None if tipo_norm == "Todos" else tipo_norm,
                        limite=10,
                    )
                    st.session_state["apu_norm_result"] = {
                        "codigo": codigo,
                        "index": idx_sel,
                        "candidatos": cands,
                        "texto": texto_norm,
                    }
                norm_res = st.session_state.get("apu_norm_result")
                if norm_res and norm_res.get("codigo") == codigo:
                    cands = norm_res.get("candidatos") or []
                    if cands:
                        opciones_cand = [
                            f"{c.get('clave')} · {c.get('tipo')} · {c.get('unidad')} · "
                            f"{str(c.get('descripcion') or '')[:95]} (match {float(c.get('coincidencia') or 0):.2f})"
                            for c in cands
                        ]
                        sel_cand = st.selectbox(
                            "Coincidencia encontrada", opciones_cand, key=f"norm_cand_{codigo}"
                        )
                        cand = cands[opciones_cand.index(sel_cand)]
                        if st.button(
                            "Aplicar coincidencia al componente",
                            icon=":material/check:",
                            key=f"norm_aplicar_{codigo}",
                        ):
                            try:
                                comps = [dict(c) for c in comps_actual]
                                idx_a = int(norm_res["index"])
                                target = dict(comps[idx_a])
                                target["clave"] = cand.get("clave")
                                target["id_temporal"] = None
                                target["tipo"] = cand.get("tipo") or target.get("tipo")
                                target["descripcion"] = cand.get("descripcion") or target.get("descripcion")
                                target["unidad"] = cand.get("unidad") or target.get("unidad")
                                target["fuente_componente"] = cand.get("fuente") or "normalizacion_manual"
                                target["nota"] = f"Normalizado manualmente a {cand.get('clave')}"
                                comps[idx_a] = target
                                apu_manual.guardar_componentes_editados(codigo, comps, actor="USUARIO")
                                st.success(
                                    f"Componente #{idx_a + 1} normalizado a {cand.get('clave')}."
                                )
                                st.session_state.pop("apu_norm_result", None)
                                refrescar_datos()
                            except Exception as exc:
                                st.error(f"No se pudo aplicar la coincidencia: {exc}")
                    else:
                        st.warning(
                            "No hay coincidencias en catálogo para ese texto. "
                            "Puedes crear el insumo nuevo en el paso 4."
                        )

                st.markdown("##### 4. ¿No existe el insumo? Créalo")
                st.caption(
                    "Crea el insumo en la cola pendiente con un id_temporal y asígnalo al componente. "
                    "No se inventan claves ni se toca producción; quedará listo para clave oficial/alta en catálogo."
                )
                opciones_p = [
                    f"#{i} · {str(c.get('descripcion') or '')[:70]}"
                    for i, c in enumerate(comps_actual, start=1)
                ]
                with st.form("form_crear_insumo_faltante", border=True):
                    sel_p_label = st.selectbox(
                        "Componente que usará el insumo nuevo",
                        opciones_p,
                        key=f"nuevo_comp_label_{codigo}",
                    )
                    idx_p = opciones_p.index(sel_p_label) if sel_p_label in opciones_p else 0
                    comp_p = comps_actual[idx_p]
                    n1, n2, n3 = st.columns([2.5, 1, 1.2])
                    desc_nuevo = n1.text_input(
                        "Descripción del insumo nuevo",
                        value=str(comp_p.get("descripcion") or ""),
                        key=f"nuevo_desc_{codigo}_{idx_p}",
                    )
                    unidad_nuevo = n2.text_input(
                        "Unidad",
                        value=str(comp_p.get("unidad") or ""),
                        key=f"nuevo_unidad_{codigo}_{idx_p}",
                    )
                    tipos_validos = ["material", "mano_obra", "equipo", "herramienta", "auxiliar"]
                    tipo_actual = str(comp_p.get("tipo") or "material")
                    tipo_nuevo = n3.selectbox(
                        "Tipo",
                        tipos_validos,
                        index=tipos_validos.index(tipo_actual) if tipo_actual in tipos_validos else 0,
                        key=f"nuevo_tipo_{codigo}_{idx_p}",
                    )
                    just_nuevo = st.text_input(
                        "Justificación",
                        value="No existe insumo equivalente en catálogo",
                        key=f"nuevo_just_{codigo}_{idx_p}",
                    )
                    btn_crear_nuevo = st.form_submit_button(
                        "Crear insumo y asignarlo al componente",
                        icon=":material/add_circle:",
                    )
                if btn_crear_nuevo:
                    try:
                        nuevo = apu_manual.crear_insumo_faltante(
                            descripcion=desc_nuevo,
                            unidad=unidad_nuevo,
                            tipo=tipo_nuevo,
                            borrador_id=datos.get("id"),
                            sesion_id=datos.get("sesion_id"),
                            justificacion=just_nuevo,
                            actor="USUARIO",
                        )
                        comps = [dict(c) for c in comps_actual]
                        target = dict(comps[idx_p])
                        target["clave"] = None
                        target["id_temporal"] = nuevo["id_temporal"]
                        target["tipo"] = tipo_nuevo
                        target["descripcion"] = desc_nuevo.strip()
                        target["unidad"] = unidad_nuevo.strip()
                        target["es_estimado"] = True
                        target["requiere_revision"] = True
                        target["nota"] = (
                            f"Insumo nuevo pendiente {nuevo['id_temporal']}: {just_nuevo}"
                        )
                        comps[idx_p] = target
                        apu_manual.guardar_componentes_editados(codigo, comps, actor="USUARIO")
                        st.success(
                            f"Insumo nuevo `{nuevo['id_temporal']}` creado y asignado al componente #{idx_p + 1}."
                        )
                        refrescar_datos()
                    except Exception as exc:
                        st.error(f"No se pudo crear el insumo nuevo: {exc}")
            else:
                st.caption("El borrador no tiene componentes que normalizar.")

        with sub_rev:
            st.markdown("##### Supuestos")
            if supuestos:
                for s in supuestos:
                    st.markdown(f"- {s}")
            else:
                st.caption("Sin supuestos registrados.")
            st.markdown("##### Alertas")
            if alertas:
                for a in alertas:
                    st.warning(a)
            else:
                st.caption("Sin alertas registradas.")

            st.divider()
            st.markdown("##### Validación determinista (guardrails)")
            if st.button("Ejecutar validación", icon=":material/fact_check:"):
                try:
                    builder = _construir_builder()
                    val = builder.validar_borrador_existente(codigo)
                    st.session_state["apu_validacion"] = val
                    st.session_state["apu_validacion_codigo"] = codigo
                except Exception as exc:
                    st.error(f"Error validando: {exc}")
            if st.session_state.get("apu_validacion_codigo") == codigo and "apu_validacion" in st.session_state:
                val = st.session_state["apu_validacion"]
                if val.get("valido"):
                    st.success("Guardrails: borrador VÁLIDO")
                else:
                    st.error("Guardrails: borrador con bloqueos")
                if val.get("bloqueos"):
                    for b in val["bloqueos"]:
                        st.error(b)
                if val.get("advertencias"):
                    for adv in val["advertencias"]:
                        st.warning(adv)

            st.divider()
            st.markdown("##### Aprobar / rechazar")
            c_ap, c_re = st.columns(2)
            with c_ap:
                with st.form("form_aprobar_borrador", border=True):
                    st.markdown("**Aprobar borrador**")
                    revisado_por = st.text_input("Revisado por", value="USUARIO", key="ap_rev_por")
                    aprobado_por = st.text_input("Aprobado por", value="USUARIO", key="ap_apro_por")
                    btn_aprobar = st.form_submit_button(
                        "Aprobar", type="primary", icon=":material/check_circle:",
                        disabled=estado in ("promovido",),
                    )
                if btn_aprobar:
                    try:
                        builder = _construir_builder()
                        res = builder.aprobar_borrador(
                            codigo, revisado_por.strip() or "USUARIO", aprobado_por.strip() or "USUARIO"
                        )
                        st.success(f"Borrador {res['borrador_codigo']} aprobado.")
                        refrescar_datos()
                    except Exception as exc:
                        st.error(f"No se pudo aprobar: {exc}")
            with c_re:
                with st.form("form_rechazar_borrador", border=True):
                    st.markdown("**Rechazar borrador**")
                    motivo = st.text_input("Motivo", key="ap_motivo_rechazo")
                    btn_rechazar = st.form_submit_button(
                        "Rechazar", icon=":material/block:",
                        disabled=estado in ("promovido",),
                    )
                if btn_rechazar:
                    try:
                        actualizar_estado_borrador(codigo, "rechazado", revisado_por="USUARIO")
                        registrar_evento(
                            evento="rechazo",
                            actor="USUARIO",
                            borrador_id=datos.get("id"),
                            borrador_codigo=codigo,
                            sesion_id="streamlit",
                            detalle={"motivo": motivo.strip()},
                        )
                        st.success("Borrador rechazado.")
                        refrescar_datos()
                    except Exception as exc:
                        st.error(f"No se pudo rechazar: {exc}")

        with sub_pend:
            st.markdown("##### Insumos pendientes de clave oficial")
            if not pendientes:
                st.caption("Sin insumos pendientes para este borrador.")
            else:
                df_p = pd.DataFrame(
                    [
                        {
                            "id_temporal": p.get("id_temporal"),
                            "Tipo": p.get("tipo"),
                            "Unidad": p.get("unidad"),
                            "Estado": p.get("estado"),
                            "Clave oficial": p.get("clave_oficial_asignada") or "",
                            "Descripción": p.get("descripcion"),
                            "Justificación": p.get("justificacion") or "",
                        }
                        for p in pendientes
                    ]
                )
                st.dataframe(
                    df_p, width="stretch", hide_index=True,
                    alt="Insumos pendientes del borrador",
                )
                abiertos = [p for p in pendientes if p.get("estado") == "pendiente"]
                if abiertos:
                    with st.form("form_resolver_pendiente", border=True):
                        st.markdown("**Asignar clave oficial**")
                        opciones = {
                            f"{p['id_temporal']} · {p.get('descripcion','')[:60]}": p["id_temporal"]
                            for p in abiertos
                        }
                        sel_label = st.selectbox("Insumo pendiente", list(opciones.keys()))
                        clave_oficial = st.text_input(
                            "Clave oficial",
                            help="Clave de insumo/cuadrilla/equipo, o APU:<codigo>/AUX:<clave>",
                        )
                        btn_resolver = st.form_submit_button(
                            "Resolver insumo", icon=":material/link:"
                        )
                    if btn_resolver:
                        try:
                            res = resolver_insumo_pendiente(
                                opciones[sel_label], clave_oficial.strip()
                            )
                            st.success(
                                f"Insumo {res['id_temporal']} → {res['clave_oficial']} "
                                f"({res['estado']}); payload actualizado: {res['payload_actualizado']}"
                            )
                            registrar_evento(
                                evento="revision",
                                actor="USUARIO",
                                borrador_id=datos.get("id"),
                                borrador_codigo=codigo,
                                sesion_id="streamlit",
                                detalle={
                                    "id_temporal": res["id_temporal"],
                                    "clave_oficial": res["clave_oficial"],
                                },
                            )
                            refrescar_datos()
                        except Exception as exc:
                            st.error(f"No se pudo resolver: {exc}")

        with sub_hist:
            st.markdown("##### Eventos del borrador")
            eventos = listar_eventos_borrador(datos["id"])
            if eventos:
                df_ev = pd.DataFrame(
                    [
                        {
                            "Fecha": _fecha_corta(e.get("creado_en")),
                            "Evento": e.get("evento"),
                            "Actor": e.get("actor"),
                            "Detalle": e.get("detalle_json") or "",
                        }
                        for e in eventos
                    ]
                )
                st.dataframe(df_ev, width="stretch", hide_index=True, alt="Bitácora de eventos del borrador")
            else:
                st.caption("Sin eventos registrados.")
            st.markdown("##### Correcciones / Diff IA vs humano")
            correcciones = listar_correcciones(datos["id"])
            if correcciones:
                df_c = pd.DataFrame(
                    [
                        {
                            "Fecha": _fecha_corta(c.get("creado_en")),
                            "Campo / componente": c.get("campo_o_componente"),
                            "Tipo delta": c.get("tipo_delta"),
                            "Valor IA": c.get("valor_ia_json") or "",
                            "Valor humano": c.get("valor_humano_json") or "",
                            "Comentario": c.get("comentario") or "",
                            "Revisado por": c.get("revisado_por") or "",
                        }
                        for c in correcciones
                    ]
                )
                st.dataframe(df_c, width="stretch", hide_index=True, alt="Diferencias entre IA y revisión humana")
            else:
                st.caption("Sin correcciones humanas registradas para este borrador.")

        with sub_exp:
            st.markdown("##### Exportar / importar Excel")
            c_exp, c_imp = st.columns(2)
            with c_exp:
                with st.container(border=True):
                    st.markdown("**Exportar a Excel**")
                    st.caption("Incluye resumen, componentes, supuestos y alertas.")
                    if st.button("Preparar Excel", icon=":material/download:"):
                        try:
                            tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
                            tmp.close()
                            exportar_borrador_a_excel(codigo, tmp.name)
                            st.session_state["apu_excel_path"] = tmp.name
                        except Exception as exc:
                            st.error(f"No se pudo exportar: {exc}")
                    if st.session_state.get("apu_excel_path") and Path(st.session_state["apu_excel_path"]).exists():
                        st.download_button(
                            "Descargar Excel del borrador",
                            data=Path(st.session_state["apu_excel_path"]).read_bytes(),
                            file_name=f"{codigo}_revision.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            icon=":material/download:",
                        )
            with c_imp:
                with st.container(border=True):
                    st.markdown("**Importar Excel revisado**")
                    upto = st.file_uploader("Archivo .xlsx revisado", type=["xlsx"], key="apu_excel_upload")
                    revisor = st.text_input("Revisado por", value="USUARIO", key="apu_imp_revisor")
                    if st.button("Importar revisión", icon=":material/upload:", disabled=upto is None):
                        try:
                            with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
                                tmp.write(upto.getvalue())
                                ruta_tmp = tmp.name
                            res = importar_excel_revisado(codigo, ruta_tmp, revisor.strip() or "USUARIO")
                            st.success(
                                f"Importado: {res['componentes_revisados']} componentes, "
                                f"{res['deltas_registrados']} deltas registrados."
                            )
                            refrescar_datos()
                        except Exception as exc:
                            st.error(f"No se pudo importar: {exc}")

            st.divider()
            st.markdown("##### Bandeja de staging SQL (Fase 2 — recomendada)")
            st.caption(
                "Registra el borrador aprobado como propuesta en `costos_staging.db` para revisión de "
                "Costeo. Nunca escribe en `costos_canonico.db`; es idempotente por borrador + hash del payload."
            )
            if estado != "aprobado":
                st.info(
                    f"El borrador está en estado «{_estado_badge(estado)}». "
                    "Debe estar aprobado para enviarlo a staging."
                )
            else:
                with st.container(border=True):
                    staging_env = os.environ.get("PONTEM_STAGING_DB", "").strip()
                    staging_default = staging_env or str(
                        repo.LAB_DIR / "data" / "staging" / "costos_staging.db"
                    )
                    sc1, sc2 = st.columns([1, 2.2])
                    stg_actor = sc1.text_input(
                        "Aprobado por (lab / staging)",
                        value="USUARIO",
                        key=f"apu_stg_actor_{codigo}",
                    )
                    stg_path = sc2.text_input(
                        "Ruta de costos_staging.db",
                        value=staging_default,
                        key=f"apu_stg_db_{codigo}",
                        help=(
                            "Toma PONTEM_STAGING_DB si existe; por defecto usa "
                            "data/staging/costos_staging.db del lab. Nunca puede ser costos_canonico.db."
                        ),
                    )
                    st.caption(
                        f"Origen de la ruta: "
                        f"{'variable PONTEM_STAGING_DB' if staging_env else 'valor local de pruebas del lab'}. "
                        "Para la bandeja real puedes cambiarla a "
                        "`C:\\Pontem_dev\\costeo\\costos_staging.db`."
                    )
                    btn_staging = st.button(
                        "Enviar a staging SQL",
                        type="primary",
                        icon=":material/outbox:",
                        key=f"apu_stg_btn_{codigo}",
                    )
                    if btn_staging:
                        try:
                            res_stg = promover_staging(
                                codigo,
                                aprobado_por=stg_actor.strip() or "USUARIO",
                                staging_db=stg_path.strip() or None,
                            )
                            st.session_state["apu_stg_result"] = dict(
                                res_stg, borrador_origen=codigo
                            )
                            st.session_state.pop("apu_stg_error", None)
                        except ErrorServicio as exc:
                            st.session_state.pop("apu_stg_result", None)
                            st.session_state["apu_stg_error"] = {
                                "borrador_origen": codigo,
                                "codigo": exc.codigo,
                                "mensaje": exc.mensaje,
                            }
                        except Exception as exc:
                            st.session_state.pop("apu_stg_result", None)
                            st.session_state["apu_stg_error"] = {
                                "borrador_origen": codigo,
                                "codigo": "error_interno",
                                "mensaje": str(exc),
                            }

                    stg_res = st.session_state.get("apu_stg_result")
                    if stg_res and stg_res.get("borrador_origen") == codigo:
                        if stg_res.get("duplicado"):
                            st.info(
                                "La propuesta ya existía en staging (idempotente): "
                                f"id **{stg_res.get('id')}** · estado `{stg_res.get('estado_costeo')}`."
                            )
                        else:
                            st.success(
                                "Propuesta registrada en staging: "
                                f"id **{stg_res.get('id')}** · estado `{stg_res.get('estado_costeo')}`."
                            )
                        rm1, rm2, rm3 = st.columns(3)
                        rm1.metric("ID staging", str(stg_res.get("id")))
                        rm2.metric("Estado costeo", str(stg_res.get("estado_costeo") or ""))
                        rm3.metric("Duplicado", "Sí" if stg_res.get("duplicado") else "No")
                        st.caption(
                            f"BD staging: `{stg_res.get('db')}` · clave: `{stg_res.get('clave_concepto')}` · "
                            f"payload_hash: `{str(stg_res.get('payload_hash') or '')[:16]}…`"
                        )
                        for adv in stg_res.get("advertencias") or []:
                            st.warning(adv)

                    stg_err = st.session_state.get("apu_stg_error")
                    if stg_err and stg_err.get("borrador_origen") == codigo:
                        st.error(
                            f"Staging rechazado ({stg_err.get('codigo')}): {stg_err.get('mensaje')}"
                        )

                    with st.expander("Ver propuestas registradas en esta BD de staging"):
                        propuestas_stg = _leer_propuestas_staging(stg_path.strip())
                        if propuestas_stg:
                            st.dataframe(
                                pd.DataFrame(propuestas_stg),
                                width="stretch",
                                hide_index=True,
                                alt="Propuestas registradas en costos_staging.db",
                            )
                            st.caption(
                                f"Mostrando {len(propuestas_stg)} propuesta(s) más recientes."
                            )
                        else:
                            st.caption("Sin propuestas registradas todavía o la BD aún no existe.")

            st.divider()
            st.markdown("##### Promoción directa a producción (legacy — solo uso interno del lab)")
            st.caption(
                "Escribe en `C:\\Pontem_dev\\costeo\\costos_canonico.db`. Los demás repos deben usar "
                "`promover-staging` (bandeja Fase 2); esta acción queda reservada para pruebas internas "
                "controladas del laboratorio. Requiere borrador aprobado y confirmación explícita."
            )
            if estado != "aprobado":
                st.info(
                    f"El borrador está en estado «{_estado_badge(estado)}». "
                    "Debe estar aprobado para promoverlo."
                )
            else:
                with st.container(border=True):
                    aprobador = st.text_input("Aprobado por", value="USUARIO", key="apu_prom_aprobador")
                    confirmar = st.checkbox(
                        "Confirmo promover este APU a costos_canonico.db (producción)",
                        key="apu_prom_confirmar",
                    )
                    if st.button(
                        "Promover a producción (legacy)",
                        type="primary",
                        icon=":material/publish:",
                        disabled=not confirmar,
                    ):
                        try:
                            from scripts.promocionar_apu import promover

                            res = promover(codigo, aprobador.strip() or "USUARIO")
                            st.success(
                                f"APU promovido: concepto {res['concepto_id_produccion']}, "
                                f"APU {res['apu_id_produccion']} (v{res['version']})."
                            )
                            for adv in res.get("advertencias", []) or []:
                                st.warning(adv)
                            refrescar_datos()
                        except Exception as exc:
                            st.error(f"No se pudo promover: {exc}")

    # -----------------------------------------------------------------------
    # TAB: Catálogo (consulta sin precios)
    # -----------------------------------------------------------------------
    with tab_catalogo:
        st.subheader("Consulta de catálogo (sin precios)")
        st.caption(
            "Busca insumos, cuadrillas, equipos y auxiliares/APUs reutilizables. "
            "Ideal para revisar o elegir claves antes de editar un borrador."
        )
        with st.form("form_buscar_catalogo", border=True):
            b1, b2, b3 = st.columns([3, 1, 1])
            texto_buscar = b1.text_input("Texto", placeholder="Ej. excavación en cepas, concreto 250, cuadrilla albañil")
            tipo_buscar = b2.selectbox(
                "Tipo",
                ["Todos", "material", "mano_obra", "equipo", "auxiliar"],
                index=0,
            )
            limite_buscar = b3.number_input("Máximo", min_value=5, max_value=50, value=20, step=5)
            buscar = st.form_submit_button("Buscar", icon=":material/search:")
        if buscar and texto_buscar.strip():
            try:
                h = HerramientasApu(sesion_id="streamlit-catalogo")
                res = h.buscar_insumo(
                    BuscarInsumoArgs(
                        texto=texto_buscar.strip(),
                        tipo_opcional=None if tipo_buscar == "Todos" else tipo_buscar,
                    )
                )
                filas = res.get("resultados", [])[: int(limite_buscar)]
                if filas:
                    st.caption(f"Total aproximado: {res.get('total', len(filas))} coincidencias (mostrando {len(filas)}).")
                    df_res = pd.DataFrame(
                        [
                            {
                                "Clave": r.get("clave"),
                                "Tipo": r.get("tipo"),
                                "Unidad": r.get("unidad"),
                                "Descripción": r.get("descripcion"),
                                "Fuente": r.get("fuente"),
                            }
                            for r in filas
                        ]
                    )
                    st.dataframe(df_res, width="stretch", hide_index=True, alt="Resultados de búsqueda en catálogo")
                else:
                    st.info("Sin resultados para la búsqueda.")
            except Exception as exc:
                st.error(f"Error buscando en catálogo: {exc}")


# ===========================================================================
# TAKO
# ===========================================================================
def render_tako() -> None:
    st.header("Tako · Takeoffs y cuantificación")
    st.caption(
        "Convierte alcances, planos o listados en cuantificaciones por concepto "
        "(cantidad, unidad, criterio de medición y alertas de información faltante)."
    )
    cfg = cargar_config()
    if not cfg.get("api_key"):
        st.warning("Falta `PONTEM_API_KEY` en `.secrets/.env` para usar Tako.")
        return
    with st.form("form_tako", border=True):
        instruccion = st.text_area(
            "Instrucción para Tako",
            height=140,
            placeholder="Ej. Cuantifica muros de tablaroca a dos caras para una casa de 120 m2...",
        )
        ejecutar = st.form_submit_button(
            "Cuantificar con Tako", type="primary", icon=":material/straighten:"
        )
    if ejecutar:
        if len(instruccion.strip()) < 5:
            st.error("Escribe una instrucción más completa para Tako.")
        else:
            try:
                with st.spinner("Tako está cuantificando..."):
                    builder = _construir_builder()
                    res = builder.modo_tako(instruccion.strip())
                st.session_state["tako_resultado"] = res
                st.success("Tako respondió correctamente.")
            except Exception as exc:
                st.error(f"Error de Tako: {exc}")
    if st.session_state.get("tako_resultado"):
        st.markdown("##### Resultado de Tako")
        st.code(
            json.dumps(st.session_state["tako_resultado"], ensure_ascii=False, indent=2),
            language="json",
        )


# ===========================================================================
# LAIN
# ===========================================================================
LAIN_PROMPT_EJEMPLO = (
    "Esquema en corte de detalle de anclaje a muro de concreto: muro de concreto de 60 mm de espesor "
    "y 320 mm de alto con líneas de corte superior/inferior y achurado esquemático de concreto; "
    "ménsula automática de 100 mm (Charofil MG-60-251) anclada al muro con taquete expansivo; "
    "charola tipo malla 66x100 mm (Charofil MG-50-231GAC) sobre la ménsula con separador central "
    "de 66 mm (Charofil MG-51-213GAC); dentro de la charola, cable uso rudo 1/2\" (circuito contactos) "
    "a la izquierda y tubo flexible 1/2\" (respaldo generador) a la derecha; abajo, tramo independiente "
    "de unicanal GAC con tubo CPVC Céd. 80 de 1/2\" (OD 21.3 mm) y abrazadera; etiquetas con directrices "
    "en español, título 'DETALLE EN CORTE: CHAROLA CHAROFIL 66x100 + CPVC CED. 80', escala 1:1 mm y "
    "capas ISO 13567."
)


def render_lain() -> None:
    st.header("Lain · Esquemas y detalles técnicos DXF")
    st.caption(
        "Genera esquemas/detalles constructivos con ezdxf a partir de un prompt, "
        "valida y ejecuta el código Python localmente, y entrega el archivo DXF y su vista previa."
    )
    info = lain_service.info_lain()
    if not info.get("llm_configurado"):
        st.warning("Falta `PONTEM_API_KEY` en `.secrets/.env` para generar esquemas con Lain.")
    with st.container(border=True):
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Rol", "Esquemas DXF")
        c2.metric("Unidades", "mm · 1:1")
        c3.metric("Formato", "R2010")
        c4.metric("ezdxf", info.get("ezdxf") or "N/D")
        st.caption(
            "Salida: código Python fuente guardado en `data/dxf/*.py`, DXF validado y resumen de "
            "capas/entidades/bbox. Capas ISO 13567. Sin precios ni costos."
        )

    col_ej, _ = st.columns([1, 3])
    if col_ej.button("Cargar prompt de ejemplo (detalle Charofil)", icon=":material/description:", key="lain_cargar_ejemplo"):
        st.session_state["lain_prompt_text"] = LAIN_PROMPT_EJEMPLO
        st.rerun()

    prompt_lain = st.text_area(
        "Prompt del esquema o detalle técnico",
        height=190,
        placeholder=LAIN_PROMPT_EJEMPLO,
        key="lain_prompt_text",
        help="Describe los elementos, materiales, medidas generales, textos y capas del detalle.",
    )
    c_nom, c_btn = st.columns([2, 1])
    nombre_lain = c_nom.text_input(
        "Nombre base del archivo (opcional)",
        key="lain_nombre",
        help="Si lo dejas vacío se deriva del prompt. Se guarda en data/dxf/ sin sobrescribir.",
    )
    generar_lain = c_btn.button(
        "Generar esquema DXF",
        type="primary",
        icon=":material/architecture:",
        disabled=not info.get("llm_configurado"),
        width="stretch",
    )

    if generar_lain:
        if not prompt_lain or len(prompt_lain.strip()) < 8:
            st.error("Describe el esquema técnico a generar.")
        else:
            try:
                with st.status("Lain está generando, validando y ejecutando el esquema...", expanded=True) as status:
                    st.write("Generando código Python ezdxf y ejecutándolo en directorio temporal...")
                    res = lain_service.generar_esquema(
                        prompt=prompt_lain.strip(),
                        nombre=(nombre_lain.strip() or None),
                        incluir_svg=True,
                    )
                    st.write(
                        f"DXF generado: {res['archivo_dxf']} · "
                        f"{res['total_entidades']} entidades · {len(res['capas'])} capas"
                    )
                    status.update(label="Esquema DXF generado y validado", state="complete", expanded=False)
                st.session_state["lain_resultado"] = res
            except ErrorLain as exc:
                st.error(f"Lain no pudo generar el esquema: {exc.mensaje}")
                if exc.detalle:
                    with st.expander("Detalle del error"):
                        st.code(json.dumps(exc.detalle, ensure_ascii=False, indent=2), language="json")
            except Exception as exc:
                st.error(f"Error inesperado de Lain: {exc}")

    resultado = st.session_state.get("lain_resultado")
    if resultado:
        st.divider()
        st.subheader("Esquema generado")
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Entidades", resultado.get("total_entidades", 0))
        m2.metric("Capas", len(resultado.get("capas") or []))
        m3.metric("Unidades", resultado.get("unidades") or "—")
        bbox = resultado.get("bbox") or {}
        m4.metric(
            "Ancho × Alto (mm)",
            f"{(bbox.get('xmax', 0) - bbox.get('xmin', 0)):.0f} × {(bbox.get('ymax', 0) - bbox.get('ymin', 0)):.0f}"
            if bbox else "—",
        )
        m5.metric("Intentos", resultado.get("intentos", 1))

        archivo_dxf = Path(resultado["archivo_dxf"])
        archivo_py = Path(resultado["archivo_python"])
        st.success(f"DXF validado: `{archivo_dxf}`")
        d1, d2 = st.columns(2)
        if archivo_dxf.exists():
            d1.download_button(
                "Descargar DXF",
                data=archivo_dxf.read_bytes(),
                file_name=archivo_dxf.name,
                mime="application/dxf",
                icon=":material/download:",
                width="stretch",
            )
        if archivo_py.exists():
            d2.download_button(
                "Descargar código Python (ezdxf)",
                data=archivo_py.read_bytes(),
                file_name=archivo_py.name,
                mime="text/x-python",
                icon=":material/code:",
                width="stretch",
            )

        t_prev, t_code, t_meta = st.tabs(["Vista previa", "Código Python ezdxf", "Resumen técnico"])
        with t_prev:
            if resultado.get("svg"):
                st.html(resultado["svg"])
            else:
                st.info("Vista previa SVG no disponible para este DXF; descarga el archivo para abrirlo en CAD.")
        with t_code:
            st.code(resultado.get("codigo_python") or "", language="python")
        with t_meta:
            entidades_df = pd.DataFrame(
                [{"Tipo de entidad": k, "Cantidad": v} for k, v in (resultado.get("entidades_por_tipo") or {}).items()]
            )
            if not entidades_df.empty:
                st.dataframe(entidades_df, hide_index=True, width="stretch", alt="Conteo de entidades del DXF generado")
            st.markdown("**Capas:** " + ", ".join(f"`{c}`" for c in (resultado.get("capas") or [])))
            if bbox:
                st.json({"unidades": resultado.get("unidades"), "bbox": bbox, "dxf_version": resultado.get("dxf_version")})
            if resultado.get("stdout"):
                with st.expander("Salida del script"):
                    st.code(resultado["stdout"])

    ruta_prompt = RAIZ / "docs" / "prompt_lain.md"
    if ruta_prompt.exists():
        with st.expander("Ver prompt base de Lain"):
            st.code(ruta_prompt.read_text(encoding="utf-8"), language="markdown")


# ---------------------------------------------------------------------------
# Router de asistentes
# ---------------------------------------------------------------------------
if asistente == "Apu":
    render_apu()
elif asistente == "Tako":
    render_tako()
else:
    render_lain()
