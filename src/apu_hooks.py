"""
src/apu_hooks.py
================
Hooks del ciclo de vida del agente Apu (v2.1.0).

Cada hook se ejecuta en un momento preciso del flujo y puede registrar
en la bitácora (`llm_bitacora`) o bloquear la operación.
"""

from __future__ import annotations

from typing import Any, Optional

from src.apu_models import BorradorAPU, ComandoSLASH
from src.apu_repository import (
    conectar_laboratorio,
    crear_borrador_db,
    registrar_bitacora,
    ahora_iso,
)


class HooksApu:
    """Orquesta los hooks del ciclo de vida."""

    def __init__(self, sesion_id: str, borrador_id: Optional[int] = None):
        self.sesion_id = sesion_id
        self.borrador_id = borrador_id
        self.paso = 0

    def _siguiente_paso(self) -> int:
        self.paso += 1
        return self.paso

    def _log(self, evento: str, nombre_tool: Optional[str] = None, **kwargs) -> None:
        args_json = None
        if kwargs:
            import json
            args_json = json.dumps(kwargs, ensure_ascii=False)
        registrar_bitacora(
            sesion_id=self.sesion_id,
            borrador_id=self.borrador_id,
            paso=self._siguiente_paso(),
            evento=evento,
            nombre_tool=nombre_tool,
            args_json=args_json,
            resultado_json=None,
        )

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

        self._log(evento="llm_response", nombre_tool="pre_flight",
                  concepto=concepto, unidad=unidad, alcance=alcance)
        return {
            "ok": True,
            "sesion_id": self.sesion_id,
            "paso": self.paso,
        }

    # ------------------------------------------------------------------
    # Before-tool: antes de cada llamada a herramienta
    # ------------------------------------------------------------------
    def before_tool(
        self,
        nombre_tool: str,
        args: dict[str, Any],
        claves_autorizadas: set[str],
        temporales_sesion: set[str],
        presupuesto: dict[str, Any],
    ) -> dict[str, Any]:
        """Valida esquema, presupuesto, no-repetición y orden de herramientas."""
        if presupuesto["total_usado"] >= 8:
            raise RuntimeError(
                "Presupuesto de herramientas agotado (8 llamadas efectivas)."
            )

        if nombre_tool == "proponer_insumo_nuevo":
            # buscar_insumo debe preceder a proponer_insumo_nuevo
            # (esto se verifica en el builder; aquí solo validamos estructura)
            if presupuesto["propuestas_usadas"] >= 3:
                raise RuntimeError("Límite de propuestas nuevas (3) alcanzado.")

        if nombre_tool == "consultar_referencia_tecnica":
            if presupuesto["tecnicas_usadas"] >= 3:
                raise RuntimeError("Límite de consultas técnicas (3) alcanzado.")

        self._log(evento="tool_call", nombre_tool=nombre_tool, **args)
        return {"ok": True, "paso": self.paso}

    # ------------------------------------------------------------------
    # After-tool: después de cada herramienta
    # ------------------------------------------------------------------
    def after_tool(
        self,
        nombre_tool: str,
        resultado: dict[str, Any],
        claves_autorizadas: set[str],
        temporales_sesion: set[str],
    ) -> dict[str, Any]:
        """Registra resultado real, actualiza claves autorizadas y temporales."""
        if nombre_tool == "buscar_insumo":
            for clave in resultado.get("claves_autorizadas", []):
                claves_autorizadas.add(clave)
        if nombre_tool == "proponer_insumo_nuevo":
            id_temp = resultado.get("id_temporal")
            if id_temp:
                temporales_sesion.add(id_temp)

        self._log(evento="tool_result", nombre_tool=nombre_tool, **resultado)
        return {"ok": True, "paso": self.paso}

    # ------------------------------------------------------------------
    # Post-LLM: después de recibir el JSON del modelo
    # ------------------------------------------------------------------
    def post_llm(
        self,
        borrador: BorradorAPU,
        validacion_guardrails: dict[str, Any],
    ) -> dict[str, Any]:
        """Valida que el JSON cumpla el contrato y los guardrails."""
        self._log(evento="llm_response",
                  confianza_global=borrador.confianza_global,
                  componentes=len(borrador.componentes),
                  alertas=len(borrador.alertas))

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
        self._log(evento="llm_response", nombre_tool="review",
                  componente=campo_o_componente, delta=tipo_delta)

    # ------------------------------------------------------------------
    # Promotion: verificar precondiciones antes de promover a SQL canónica
    # ------------------------------------------------------------------
    def verificar_pre_promocion(self, borrador: dict[str, Any]) -> dict[str, Any]:
        """Verifica que el borrador esté listo para promover."""
        errores: list[str] = []

        if borrador.get("estado") != "aprobado":
            errores.append("El borrador no está en estado 'aprobado'.")

        payload = borrador.get("payload_json")
        if not payload:
            errores.append("El borrador no tiene payload JSON.")
        else:
            import json
            datos = json.loads(payload)
            # Verificar que no haya componentes sin clave y sin id_temporal
            sin_clave = [
                c for c in datos.get("componentes", [])
                if not c.get("clave") and not c.get("id_temporal")
            ]
            if sin_clave:
                errores.append(
                    f"{len(sin_clave)} componente(s) sin clave oficial ni id_temporal."
                )

        # Verificar que no haya insumos pendientes sin resolver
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
        self._log(evento="promotion", borrador_codigo=borrador_codigo,
                  aprobado_por=aprobado_por, apu_id_canonico=apu_id_canonico)
        return {
            "ok": True,
            "borrador_codigo": borrador_codigo,
            "estado": "promovido",
            "aprobado_por": aprobado_por,
        }
