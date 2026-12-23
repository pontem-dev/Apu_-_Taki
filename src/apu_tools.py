"""
src/apu_tools.py
================
Herramientas del agente Apu (v2.1.0).

Todas las llamadas a herramientas se registran en `llm_bitacora` a través
de la función unificada de apu_repository. NUNCA se devuelven precios al LLM.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from src.apu_models import (
    BuscarInsumoArgs,
    ProponerInsumoNuevoArgs,
    ConsultarReferenciaTecnicaArgs,
)
from src.apu_repository import (
    buscar_insumos_catalogo,
    buscar_apus_auxiliares,
    buscar_auxiliares_catalogo,
    buscar_cuadrillas,
    buscar_equipos,
    filtrar_por_texto,
    registrar_bitacora,
    registrar_insumo_pendiente,
    generar_id_temporal_pendiente,
)

# Presupuesto de herramientas (se respeta en el builder)
LIMITE_TOTAL_HERRAMIENTAS = 8
LIMITE_PROPUESTAS_NUEVAS = 3
LIMITE_CONSULTAS_TECNICAS = 3


class HerramientasApu:
    """Orquesta las herramientas disponibles para Apu y Tako."""

    def __init__(self, sesion_id: str, borrador_id: Optional[int] = None):
        self.sesion_id = sesion_id
        self.borrador_id = borrador_id
        self.contador_total = 0
        self.contador_propuestas = 0
        self.contador_tecnicas = 0
        self.claves_autorizadas: set[str] = set()
        self.temporales_sesion: set[str] = set()
        self.busquedas_realizadas: set[str] = set()

    def _registrar(
        self,
        evento: str,
        nombre_tool: Optional[str] = None,
        args: Optional[dict] = None,
        resultado: Optional[Any] = None,
    ) -> None:
        registrar_bitacora(
            sesion_id=self.sesion_id,
            borrador_id=self.borrador_id,
            paso=None,  # usa contador global, no local
            evento=evento,
            nombre_tool=nombre_tool,
            args_json=json.dumps(args, ensure_ascii=False) if args else None,
            resultado_json=json.dumps(resultado, ensure_ascii=False)
            if resultado is not None
            else None,
        )

    # ------------------------------------------------------------------
    # Tool 1: buscar_insumo (lectura solo en canonico_lab.db)
    # ------------------------------------------------------------------
    def buscar_insumo(self, args: BuscarInsumoArgs) -> dict:
        clave_busqueda = f"{args.texto}|{args.tipo_opcional}|{args.unidad_opcional}"
        if clave_busqueda in self.busquedas_realizadas:
            return {
                "ok": False,
                "error": "busqueda_repetida",
                "mensaje": "Búsqueda idéntica ya realizada en esta sesión.",
            }
        self.busquedas_realizadas.add(clave_busqueda)

        resultados: list[dict] = []

        # Cualquier APU existente puede usarse como auxiliar: buscar primero
        # cuando el LLM pide tipo_opcional='auxiliar' (clave APU:<codigo>).
        if args.tipo_opcional == "auxiliar":
            for apu_aux in buscar_apus_auxiliares(args.texto, limite=10):
                resultados.append(apu_aux)
                self.claves_autorizadas.add(apu_aux["clave"])
            for cat_aux in buscar_auxiliares_catalogo(args.texto, limite=10):
                resultados.append(cat_aux)
                self.claves_autorizadas.add(cat_aux["clave"])

        # Buscar insumos generales (SIN precios)
        insumos = buscar_insumos_catalogo(
            texto=args.texto,
            tipo_opcional=args.tipo_opcional,
            unidad_opcional=args.unidad_opcional,
        )
        for ins in insumos:
            resultados.append(
                {
                    "clave": ins["clave"],
                    "descripcion": ins["descripcion"],
                    "tipo": ins["tipo"],
                    "unidad": ins["unidad"],
                    "familia": ins.get("familia"),
                    "subfamilia": ins.get("subfamilia"),
                    "fuente": "canonico_lab.db",
                }
            )
            self.claves_autorizadas.add(ins["clave"])

        # Si se busca mano de obra, agregar cuadrillas (filtrado en Python, sin límite SQL prematuro)
        if args.tipo_opcional in (None, "mano_obra"):
            cuadrillas = buscar_cuadrillas(limite=1000)
            cuad_filtradas = filtrar_por_texto(
                cuadrillas, args.texto, ["cuadrilla_nombre", "cuadrilla_clave"]
            )
            for c in cuad_filtradas:
                resultados.append(
                    {
                        "clave": c["cuadrilla_clave"],
                        "descripcion": c["cuadrilla_nombre"],
                        "tipo": "mano_obra",
                        "unidad": "jor",
                        "familia": "cuadrilla",
                        "subfamilia": None,
                        "fuente": "canonico_lab.db",
                    }
                )
                self.claves_autorizadas.add(c["cuadrilla_clave"])

        # Si se busca equipo, agregar equipos (filtrado en Python)
        if args.tipo_opcional in (None, "equipo"):
            equipos = buscar_equipos(limite=1000)
            eqs_filtrados = filtrar_por_texto(
                equipos, args.texto, ["equipo_nombre", "equipo_clave"]
            )
            for e in eqs_filtrados:
                resultados.append(
                    {
                        "clave": e["equipo_clave"],
                        "descripcion": e["equipo_nombre"],
                        "tipo": "equipo",
                        "unidad": "hr",
                        "familia": "equipo",
                        "subfamilia": None,
                        "fuente": "canonico_lab.db",
                    }
                )
                self.claves_autorizadas.add(e["equipo_clave"])

        self.contador_total += 1
        self._registrar(
            evento="tool_call",
            nombre_tool="buscar_insumo",
            args=args.model_dump(),
            resultado={"total": len(resultados), "resultados": resultados[:12]},
        )
        self._registrar(
            evento="tool_result",
            nombre_tool="buscar_insumo",
            resultado={"total": len(resultados)},
        )

        return {
            "ok": True,
            "total": len(resultados),
            "resultados": resultados[:12],
            "claves_autorizadas": sorted(self.claves_autorizadas),
            "presupuesto": self.presupuesto_disponible(),
        }

    # ------------------------------------------------------------------
    # Tool 2: proponer_insumo_nuevo (escritura en insumo_pendiente)
    # ------------------------------------------------------------------
    def proponer_insumo_nuevo(self, args: ProponerInsumoNuevoArgs) -> dict:
        if self.contador_propuestas >= LIMITE_PROPUESTAS_NUEVAS:
            return {
                "ok": False,
                "error": "presupuesto_propuestas_agotado",
                "mensaje": f"Límite de {LIMITE_PROPUESTAS_NUEVAS} propuestas nuevas alcanzado.",
            }

        id_temporal = generar_id_temporal_pendiente(
            self.sesion_id, self.contador_propuestas + 1
        )
        registrar_insumo_pendiente(
            id_temporal=id_temporal,
            sesion_id=self.sesion_id,
            borrador_id=self.borrador_id,
            tipo=args.tipo,
            descripcion=args.descripcion,
            unidad=args.unidad,
            justificacion=args.justificacion,
        )
        self.temporales_sesion.add(id_temporal)
        self.contador_propuestas += 1
        self.contador_total += 1

        self._registrar(
            evento="tool_call",
            nombre_tool="proponer_insumo_nuevo",
            args=args.model_dump(),
            resultado={"id_temporal": id_temporal, "estado": "pendiente"},
        )
        self._registrar(
            evento="tool_result",
            nombre_tool="proponer_insumo_nuevo",
            resultado={"id_temporal": id_temporal},
        )

        return {
            "ok": True,
            "id_temporal": id_temporal,
            "estado": "pendiente",
            "mensaje": "Insumo registrado en cola pendiente. Requiere cotización/asignación humana.",
        }

    # ------------------------------------------------------------------
    # Tool 3: consultar_referencia_tecnica (solo rendimientos, consumos,
    # cuadrillas y pesos; JAMÁS precios)
    # ------------------------------------------------------------------
    def consultar_referencia_tecnica(
        self, args: ConsultarReferenciaTecnicaArgs
    ) -> dict:
        if self.contador_tecnicas >= LIMITE_CONSULTAS_TECNICAS:
            return {
                "ok": False,
                "error": "presupuesto_tecnicas_agotado",
                "mensaje": f"Límite de {LIMITE_CONSULTAS_TECNICAS} consultas técnicas alcanzado.",
            }

        from src.apu_repository import conectar_canonico_ro

        # Whitelist explícita de columnas técnicas (sin campos financieros)
        tablas_columnas: dict[str, tuple[str, ...]] = {
            "v_concepto_rendimientos_ref": (
                "concepto_clave", "concepto_descripcion", "concepto_unidad",
                "tipo_relacion", "receta", "unidad_receta", "categoria_receta",
                "tipo_componente", "insumo_clave", "insumo_descripcion",
                "cuadrilla_clave", "cuadrilla_nombre", "recurso_texto",
                "cantidad", "unidad", "unidad_trabajo", "cantidad_base",
                "unidad_base", "match_concepto", "match_insumo", "archivo",
                "pagina",
            ),
            "v_receta_componentes": (
                "receta", "receta_norm", "unidad_receta", "categoria_receta",
                "tipo_componente", "insumo_clave", "insumo_descripcion",
                "insumo_tipo", "insumo_unidad", "cuadrilla_clave",
                "cuadrilla_nombre", "subreceta", "categoria_rendimiento",
                "tipo_dato", "recurso_texto", "cantidad", "unidad",
                "unidad_trabajo", "cantidad_base", "unidad_base",
                "factor_conversion", "match_insumo", "notas", "archivo",
                "pagina",
            ),
            "rendimientos_referencia": (
                "categoria", "tipo_dato", "actividad", "unidad_trabajo",
                "recurso", "valor", "unidad_valor", "detalle",
                "cantidad_base", "unidad_base", "factor_conversion",
                "match_insumo", "match_concepto", "archivo", "pagina",
            ),
            "v_elementos_pesos_insumos": (
                "categoria", "familia", "designacion", "descripcion",
                "peso_kg_m", "peso_valor", "peso_unidad", "area_cm2",
                "insumo_clave", "insumo_descripcion", "insumo_unidad",
                "match_insumo", "notas", "archivo", "pagina",
            ),
        }
        alias = {
            "rendimiento_referencia": "rendimientos_referencia",
            "consumo_perfil_acero": "v_elementos_pesos_insumos",
        }
        nombre_tabla = alias.get(args.tabla, args.tabla)
        columnas = tablas_columnas.get(nombre_tabla)
        filas: list[dict] = []
        if columnas:
            import re
            import unicodedata

            def _norm(texto: Any) -> str:
                base = unicodedata.normalize("NFKD", str(texto or ""))
                base = base.encode("ascii", "ignore").decode("ascii").lower()
                base = re.sub(r"[.'’`]", "", base)
                return " ".join(re.findall(r"[a-z0-9]+", base))

            tokens = [
                t for t in _norm(args.consulta).split()
                if len(t) > 2 and t not in {
                    "de", "del", "la", "las", "los", "el", "en", "y", "a", "o",
                    "con", "por", "para", "sin", "tipo", "hecho", "obra",
                }
            ]
            familia_tokens = _norm(args.familia_perfil).split() if args.familia_perfil else []
            con = None
            try:
                con = conectar_canonico_ro()
                # Verificar que la vista/tabla exista
                existe = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name = ?",
                    (nombre_tabla,),
                ).fetchone()
                if existe:
                    col_sql = ", ".join(f'"{c}"' for c in columnas)
                    cur = con.execute(f'SELECT {col_sql} FROM "{nombre_tabla}"')
                    candidatos: list[tuple[int, dict]] = []
                    for row in cur.fetchall():
                        d = dict(row)
                        if "precio" in d or "costo" in d or "importe" in d:
                            continue
                        texto_fila = _norm(
                            " ".join(str(d.get(c) or "") for c in columnas)
                        )
                        if tokens and not all(t in texto_fila for t in tokens):
                            continue
                        if familia_tokens and not all(
                            ft in _norm(d.get("familia") or "") for ft in familia_tokens
                        ):
                            continue
                        score = sum(texto_fila.count(t) for t in tokens) if tokens else 1
                        candidatos.append((score, d))
                    candidatos.sort(key=lambda par: -par[0])
                    filas = [d for _, d in candidatos[:12]]
            except Exception:
                filas = []
            finally:
                if con:
                    con.close()

        self.contador_tecnicas += 1
        self.contador_total += 1
        self._registrar(
            evento="tool_call",
            nombre_tool="consultar_referencia_tecnica",
            args=args.model_dump(),
            resultado={"total": len(filas)},
        )
        self._registrar(
            evento="tool_result",
            nombre_tool="consultar_referencia_tecnica",
            resultado={"total": len(filas)},
        )

        return {
            "ok": True,
            "tabla": args.tabla,
            "tabla_consultada": nombre_tabla,
            "total": len(filas),
            "resultados": filas,
        }

    def presupuesto_disponible(self) -> dict:
        return {
            "total_usado": self.contador_total,
            "total_limite": LIMITE_TOTAL_HERRAMIENTAS,
            "propuestas_usadas": self.contador_propuestas,
            "propuestas_limite": LIMITE_PROPUESTAS_NUEVAS,
            "tecnicas_usadas": self.contador_tecnicas,
            "tecnicas_limite": LIMITE_CONSULTAS_TECNICAS,
        }
