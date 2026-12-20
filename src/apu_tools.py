"""
src/apu_tools.py
================
Herramientas del agente Apu (v2.1.0).

Todas las llamadas a herramientas se registran en `llm_bitacora` y
respetan el presupuesto de herramientas definido en la especificación.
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
    buscar_cuadrillas,
    buscar_equipos,
    registrar_bitacora,
    registrar_insumo_pendiente,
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
        self.paso = 0
        self.contador_total = 0
        self.contador_propuestas = 0
        self.contador_tecnicas = 0
        self.claves_autorizadas: set[str] = set()
        self.temporales_sesion: set[str] = set()
        self.busquedas_realizadas: set[str] = set()

    def _siguiente_paso(self) -> int:
        self.paso += 1
        return self.paso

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
            paso=self._siguiente_paso(),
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

        # Buscar insumos generales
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
                    "precio_referencia": ins.get("precio"),
                    "fuente": "canonico_lab.db",
                }
            )
            self.claves_autorizadas.add(ins["clave"])

        # Si se busca mano de obra, agregar cuadrillas
        if args.tipo_opcional in (None, "mano_obra"):
            cuadrillas = buscar_cuadrillas()
            for c in cuadrillas:
                if args.texto.lower() in (
                    c["cuadrilla_nombre"] or ""
                ).lower() or args.texto.lower() in (c["cuadrilla_clave"] or "").lower():
                    resultados.append(
                        {
                            "clave": c["cuadrilla_clave"],
                            "descripcion": c["cuadrilla_nombre"],
                            "tipo": "mano_obra",
                            "unidad": "jor",
                            "familia": "cuadrilla",
                            "subfamilia": None,
                            "precio_referencia": None,
                            "fuente": "canonico_lab.db",
                        }
                    )
                    self.claves_autorizadas.add(c["cuadrilla_clave"])

        # Si se busca equipo, agregar equipos
        if args.tipo_opcional in (None, "equipo"):
            equipos = buscar_equipos()
            for e in equipos:
                if args.texto.lower() in (e["equipo_nombre"] or "").lower() or args.texto.lower() in (e["equipo_clave"] or "").lower():
                    resultados.append(
                        {
                            "clave": e["equipo_clave"],
                            "descripcion": e["equipo_nombre"],
                            "tipo": "equipo",
                            "unidad": "hr",
                            "familia": "equipo",
                            "subfamilia": None,
                            "precio_referencia": None,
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

        id_temporal = f"tmp-{self.sesion_id}-{self.contador_propuestas + 1:03d}"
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
        from src.apu_repository import LABORATORIO_DB

        con = sqlite3.connect(str(LABORATORIO_DB))
        con.row_factory = sqlite3.Row
        try:
            if args.tabla == "rendimiento_referencia":
                cur = con.execute(
                    """
                    SELECT * FROM rendimiento_referencia
                    WHERE concepto_norm LIKE ? OR concepto_raw LIKE ?
                    LIMIT 10
                    """,
                    (f"%{args.consulta}%", f"%{args.consulta}%"),
                )
            else:  # consumo_perfil_acero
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
        finally:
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
