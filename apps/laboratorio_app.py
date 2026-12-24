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
from src import apu_manual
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
        st.caption("Lain: generación DXF. Módulo registrado; interfaz en preparación.")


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

        sub_matriz, sub_rev, sub_pend, sub_hist, sub_exp = st.tabs(
            ["Matriz de componentes", "Revisión y validación", "Insumos pendientes", "Bitácora / Diff", "Excel y promoción"]
        )

        with sub_matriz:
            df_comp = _payload_a_df(payload)
            st.dataframe(
                df_comp,
                width="stretch",
                hide_index=True,
                alt=f"Matriz de componentes del borrador {codigo}",
            )
            st.caption("Las ediciones de cantidades/notas se realizan vía Excel revisado en la pestaña «Excel y promoción».")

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
            st.markdown("##### Promoción controlada a producción")
            st.caption(
                "La promoción escribe en `C:\\Pontem_dev\\costeo\\costos_canonico.db`. "
                "Requiere borrador aprobado y confirmación explícita."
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
                        "Promover a producción",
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
def render_lain() -> None:
    st.header("Lain · Generación de DXF a partir de prompts")
    st.caption("Especialista en dibujo técnico y generación de planos DXF dentro del laboratorio.")
    with st.container(border=True):
        st.markdown("#### Estado del módulo")
        st.info(
            "El asistente Lain ya está registrado en el equipo con su contrato y reglas en "
            "`docs/prompt_lain.md`. La generación automática de archivos DXF desde el front end "
            "está en preparación; mientras tanto puedes revisar su contrato y alcance."
        )
        c1, c2, c3 = st.columns(3)
        c1.metric("Rol", "DXF desde prompts")
        c2.metric("Unidades", "m (por defecto)")
        c3.metric("Costo/precio", "Prohibido")
        st.markdown("##### Capacidades previstas")
        st.markdown(
            "- Capas estándar: `MUROS`, `PUERTAS`, `VENTANAS`, `MOBILIARIO`, `COTAS`, `TEXTOS`, `EJES`, `SIMBOLOGIA`, `AUXILIARES`.\n"
            "- Geometría con `LINE`, `LWPOLYLINE`, `CIRCLE`, `ARC`, `HATCH`, `TEXT`, `DIMENSION` y bloques `BLOCK/INSERT`.\n"
            "- Resumen verificable: capas, entidades, unidades, bounding box y alertas de revisión."
        )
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
