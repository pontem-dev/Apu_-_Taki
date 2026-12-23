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
    # Tool 3: consultar_referencia_tecnica (lectura en laboratorio_apu.db)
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

        import sqlite3
        from src.apu_repository import conectar_canonico_ro

        filas: list[dict] = []
        con = None
        try:
            con = conectar_canonico_ro()
            # Intentar consultar rendimiento_referencia en canonico_lab.db
            if args.tabla == "rendimiento_referencia":
                # Verificar si la tabla existe en canonico_lab.db
                cur = con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='rendimiento_referencia'"
                )
                if cur.fetchone():
                    cur = con.execute(
                        """
                        SELECT * FROM rendimiento_referencia
                        WHERE concepto_norm LIKE ? OR concepto_raw LIKE ?
                        LIMIT 10
                        """,
                        (f"%{args.consulta}%", f"%{args.consulta}%"),
                    )
                    filas = [dict(r) for r in cur.fetchall()]
            elif args.tabla == "consumo_perfil_acero":
                cur = con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='consumo_perfil_acero'"
                )
                if cur.fetchone():
                    sql = """
                        SELECT * FROM consumo_perfil_acero
                        WHERE perfil_norm LIKE ? OR perfil_raw LIKE ?
                    """
                    params: list[Any] = [f"%{args.consulta}%", f"%{args.consulta}%"]
                    if args.familia_perfil:
                        sql += " AND familia_perfil = ?"
                        params.append(args.familia_perfil)
                    sql += " LIMIT 10"
                    cur = con.execute(sql, params)
                    filas = [dict(r) for r in cur.fetchall()]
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
