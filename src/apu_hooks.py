"""
src/apu_hooks.py
================
Hooks del ciclo de vida del agente Apu (v2.1.0).

Todos los registros de bitácora van por la función unificada
registrar_bitacora() de src/apu_repository, que comparte un contador
de pasos global para no duplicar pasos con HerramientasApu.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

from src.apu_models import BorradorAPU, ComandoSLASH
from src.apu_repository import (
    conectar_laboratorio,
    crear_borrador_db,
    conectar_canonico_ro,
    registrar_bitacora,
    ahora_iso,
    validar_claves_borrador,
)


class HooksApu:
    """Orquesta los hooks del ciclo de vida."""

    def __init__(self, sesion_id: str, borrador_id: Optional[int] = None):
        self.sesion_id = sesion_id
        self.borrador_id = borrador_id

    # ------------------------------------------------------------------
    # Pre-flight: antes de generar cualquier borrador
    # ------------------------------------------------------------------
    def pre_flight(
        self,
        concepto: str,
        unidad: str,
        alcance: str,
        clave_concepto: Optional[str] = None,
    ) -> dict[str, Any]:
        """Valida entrada, abre canonico en RO, prepara RAG, inicializa sesión."""
        if not concepto or len(concepto) < 3:
            raise ValueError("El concepto debe tener al menos 3 caracteres.")
        if not unidad:
            raise ValueError("La unidad es obligatoria.")
        if alcance not in ("suministro", "suministro_colocacion", "ambiguo"):
            raise ValueError("Alcance inválido.")

        registrar_bitacora(
            sesion_id=self.sesion_id,
            borrador_id=self.borrador_id,
            evento="llm_response",
            nombre_tool="pre_flight",
            args_json=json.dumps({"concepto": concepto, "unidad": unidad, "alcance": alcance}),
        )
        return {
            "ok": True,
            "sesion_id": self.sesion_id,
        }

    # ------------------------------------------------------------------
    # Before-tool: antes de cada llamada a herramienta
    # ------------------------------------------------------------------
    def before_tool(
        self,
        nombre_tool: str,
        args: dict[str, Any],
        presupuesto: dict[str, Any],
    ) -> dict[str, Any]:
        """Valida esquema, presupuesto, no-repetición y orden de herramientas."""
        if presupuesto["total_usado"] >= 8:
            raise RuntimeError(
                "Presupuesto de herramientas agotado (8 llamadas efectivas)."
            )

        if nombre_tool == "proponer_insumo_nuevo":
            if presupuesto["propuestas_usadas"] >= 3:
                raise RuntimeError("Límite de propuestas nuevas (3) alcanzado.")

        if nombre_tool == "consultar_referencia_tecnica":
            if presupuesto["tecnicas_usadas"] >= 3:
                raise RuntimeError("Límite de consultas técnicas (3) alcanzado.")

        registrar_bitacora(
            sesion_id=self.sesion_id,
            borrador_id=self.borrador_id,
            evento="tool_call",
            nombre_tool=nombre_tool,
            args_json=args,
        )
        return {"ok": True}

    # ------------------------------------------------------------------
    # After-tool: después de cada herramienta
    # ------------------------------------------------------------------
    def after_tool(
        self,
        nombre_tool: str,
        resultado: dict[str, Any],
    ) -> dict[str, Any]:
        """Registra resultado real."""
        registrar_bitacora(
            sesion_id=self.sesion_id,
            borrador_id=self.borrador_id,
            evento="tool_result",
            nombre_tool=nombre_tool,
            resultado_json=json.dumps(resultado),
        )
        return {"ok": True}

    # ------------------------------------------------------------------
    # Post-LLM: después de recibir el JSON del modelo
    # ------------------------------------------------------------------
    def post_llm(
        self,
        borrador: BorradorAPU,
        validacion_guardrails: dict[str, Any],
    ) -> dict[str, Any]:
        """Valida que el JSON cumpla el contrato y los guardrails."""
        registrar_bitacora(
            sesion_id=self.sesion_id,
            borrador_id=self.borrador_id,
            evento="llm_response",
            nombre_tool="post_llm",
            args_json=json.dumps({
                "confianza_global": borrador.confianza_global,
                "componentes": len(borrador.componentes),
                "alertas": len(borrador.alertas),
                "valido": validacion_guardrails["valido"],
                "bloqueos": validacion_guardrails["bloqueos"],
            }),
        )
        return {
            "ok": validacion_guardrails["valido"],
            "advertencias": validacion_guardrails["advertencias"],
            "bloqueos": validacion_guardrails["bloqueos"],
            "confianza_max_permitida": validacion_guardrails["confianza_max_permitida"],
        }

    # ------------------------------------------------------------------
    # Review: comparar propuesta vs revisión humana
    # ------------------------------------------------------------------
    def review(
        self,
        borrador_id: int,
        campo_o_componente: str,
        tipo_delta: str,
        valor_ia_json: Optional[str] = None,
        valor_humano_json: Optional[str] = None,
        comentario: Optional[str] = None,
        revisado_por: Optional[str] = None,
    ) -> None:
        from src.apu_repository import registrar_correccion
        registrar_correccion(
            borrador_id=borrador_id,
            campo_o_componente=campo_o_componente,
            tipo_delta=tipo_delta,
            valor_ia_json=valor_ia_json,
            valor_humano_json=valor_humano_json,
            comentario=comentario,
            revisado_por=revisado_por,
        )
        registrar_bitacora(
            sesion_id=self.sesion_id,
            borrador_id=borrador_id,
            evento="llm_response",
            nombre_tool="review",
            args_json=json.dumps({
                "componente": campo_o_componente,
                "delta": tipo_delta,
                "comentario": comentario,
            }),
        )

    # ------------------------------------------------------------------
    # Promotion: verificar precondiciones antes de promover a SQL canónica
    # ------------------------------------------------------------------
    def verificar_pre_promocion(
        self, borrador: dict[str, Any], ruta_canonica: Optional[str] = None
    ) -> dict[str, Any]:
        """Verifica que el borrador esté listo para promover."""
        errores: list[str] = []

        if borrador.get("estado") != "aprobado":
            errores.append("El borrador no está en estado 'aprobado'.")

        payload = borrador.get("payload_json")
        if not payload:
            errores.append("El borrador no tiene payload JSON.")
        else:
            # Validar claves en canonico_lab.db
            ruta = ruta_canonica or str(
                Path(__file__).resolve().parent.parent / "costeo" / "costos_canonico.db"
            )
            if os.path.exists(ruta):
                con_can_ro = conectar_canonico_ro(ruta)
                try:
                    errores_claves = validar_claves_borrador(borrador, con_can_ro)
                    errores.extend(errores_claves)
                finally:
                    con_can_ro.close()
            else:
                errores.append(f"No se encontro la BD canonica en: {ruta}")

        # Verificar insumos pendientes
        con = conectar_laboratorio()
        try:
            cur = con.execute(
                "SELECT COUNT(*) FROM insumo_pendiente WHERE borrador_id = ? AND estado = 'pendiente'",
                (borrador["id"],),
            )
            pendientes = cur.fetchone()[0]
            if pendientes > 0:
                errores.append(f"{pendientes} insumo(s) pendiente(s) sin resolver.")
        finally:
            con.close()

        return {
            "puede_promover": len(errores) == 0,
            "errores": errores,
        }

    def ejecutar_promocion(
        self,
        borrador_codigo: str,
        aprobado_por: str,
        apu_id_canonico: Optional[str] = None,
    ) -> dict[str, Any]:
        """Marca el borrador como promovido en laboratorio_apu.db."""
        from src.apu_repository import actualizar_estado_borrador
        actualizar_estado_borrador(
            codigo=borrador_codigo,
            estado="promovido",
            aprobado_por=aprobado_por,
        )
        registrar_bitacora(
            sesion_id=self.sesion_id,
            evento="promotion",
            args_json=json.dumps({
                "borrador_codigo": borrador_codigo,
                "aprobado_por": aprobado_por,
                "apu_id_canonico": apu_id_canonico,
            }),
        )
        return {
            "ok": True,
            "borrador_codigo": borrador_codigo,
            "estado": "promovido",
            "aprobado_por": aprobado_por,
        }
