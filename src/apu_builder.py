"""
src/apu_builder.py
==================
Orquestador del agente Apu (v2.1.0).

Une RAG (canonico_lab.db solo lectura + laboratorio_apu.db escritura),
herramientas, guardrails, hooks y persistencia. No toca precios ni
modifica la base canónica directamente.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from src.apu_models import (
    BorradorAPU,
    ComponenteAPU,
    BuscarInsumoArgs,
    ProponerInsumoNuevoArgs,
    ConsultarReferenciaTecnicaArgs,
    ComandoSLASH,
)
from src.apu_repository import (
    conectar_laboratorio,
    crear_borrador_db,
    obtener_borrador_por_codigo,
    actualizar_estado_borrador,
    listar_borradores,
    buscar_concepto,
    buscar_conceptos_sin_apu,
    ahora_iso,
    LAB_DIR,
)
from src.apu_tools import HerramientasApu
from src.apu_hooks import HooksApu
from src.apu_guardrails import validar_borrador, GuardrailViolation


def ahora_iso_builder() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class ApuBuilder:
    """Orquesta la generación de un borrador de APU."""

    def __init__(self, modelo: str, base_url: str, api_key: str, sesion_id: Optional[str] = None):
        self.modelo = modelo
        self.base_url = base_url
        self.api_key = api_key
        self.sesion_id = sesion_id or datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        self.hooks = HooksApu(sesion_id=self.sesion_id)
        self.tools: Optional[HerramientasApu] = None
        self.borrador_db_id: Optional[int] = None
        self.borrador_codigo: Optional[str] = None

    # ------------------------------------------------------------------
    # Flujo principal: generar borrador para un concepto
    # ------------------------------------------------------------------
    def generar_borrador(
        self,
        concepto: str,
        unidad: str,
        alcance: str = "ambiguo",
        clave_concepto: Optional[str] = None,
        base_similar_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Genera un borrador de APU siguiendo el ciclo completo."""
        # Pre-flight
        self.hooks.pre_flight(concepto, unidad, alcance, clave_concepto)

        # Inicializar herramientas
        self.tools = HerramientasApu(sesion_id=self.sesion_id)

        # RAG: buscar concepto en canonico si hay clave
        contexto_catalogo: dict[str, Any] = {"insumos": [], "cuadrillas": [], "equipos": []}
        concepto_info: Optional[dict] = None
        apu_similar: Optional[dict] = None

        if clave_concepto:
            concepto_info = buscar_concepto(clave_concepto)
            if concepto_info:
                # Buscar insumos relacionados con la descripción del concepto
                descripcion = concepto_info.get("descripcion", "")
                nivel_1 = concepto_info.get("nivel_1", "")
                # Aquí iría la lógica de RAG más completa; por ahora usamos las herramientas del LLM
                apu_similar = _buscar_apu_similar_en_canonico(clave_concepto)

        # Construir prompt para el LLM (llama al endpoint por API key)
        user_prompt = self._construir_user_prompt(
            concepto=concepto,
            unidad=unidad,
            alcance=alcance,
            clave_concepto=clave_concepto,
            contexto_catalogo=contexto_catalogo,
            apu_similar=apu_similar,
            base_similar_id=base_similar_id,
        )

        system_prompt = _cargar_system_prompt_apu()

        # Llamar al LLM por API
        datos_llm, error = _llamar_llm(
            base_url=self.base_url,
            api_key=self.api_key,
            modelo=self.modelo,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )

        if error:
            raise RuntimeError(f"Error del LLM: {error}")

        # Validar con Pydantic
        try:
            borrador = BorradorAPU(**datos_llm)
        except Exception as e:
            raise GuardrailViolation(f"JSON del LLM no cumple el contrato: {e}")

        # Ejecutar guardrails deterministas
        validacion = validar_borrador(
            borrador=borrador,
            claves_autorizadas=self.tools.claves_autorizadas,
            temporales_sesion=self.tools.temporales_sesion,
        )

        # Post-LLM hook
        post = self.hooks.post_llm(borrador=borrador, validacion_guardrails=validacion)

        if not post["ok"]:
            raise GuardrailViolation(
                "Guardrails bloquearon el borrador: " + "; ".join(post["bloqueos"])
            )

        # Ajustar confianza global si es necesario
        confianza_global = min(
            borrador.confianza_global, validacion["confianza_max_permitida"]
        )

        # Persistir en laboratorio_apu.db
        payload_json = borrador.model_dump_json(ensure_ascii=False, indent=2)
        borrador_codigo = f"BR-{uuid.uuid4().hex[:8]}"

        borrador_db = _crear_borrador_db_desde_modelo(
            borrador_codigo=borrador_codigo,
            clave_concepto=clave_concepto,
            sesion_id=self.sesion_id,
            concepto=concepto,
            unidad=unidad,
            alcance=alcance,
            base_similar_id=base_similar_id,
            confianza_global=confianza_global,
            payload_json=payload_json,
        )

        self.borrador_db_id = borrador_db.id
        self.borrador_codigo = borrador_codigo
        self.tools.borrador_id = borrador_db.id
        self.hooks.borrador_id = borrador_db.id

        # Guardar espejo JSON en data/borradores/
        archivo_espejo = _guardar_espejo_json(
            borrador_codigo=borrador_codigo,
            datos=borrador.model_dump(),
        )
        actualizar_estado_borrador(
            codigo=borrador_codigo,
            estado="borrador_ia",
            revisado_por=None,
            aprobado_por=None,
        )
        # Actualizar archivo_espejo en la BD
        _actualizar_archivo_espejo(borrador_codigo, archivo_espejo)

        return {
            "ok": True,
            "borrador_codigo": borrador_codigo,
            "sesion_id": self.sesion_id,
            "estado": "borrador_ia",
            "confianza_global": confianza_global,
            "advertencias": validacion["advertencias"],
            "componentes": len(borrador.componentes),
            "alertas": borrador.alertas,
            "supuestos": borrador.supuestos,
            "payload": borrador.model_dump(),
            "archivo_espejo": archivo_espejo,
            "presupuesto": self.tools.presupuesto_disponible(),
        }

    # ------------------------------------------------------------------
    # Construir prompt de usuario para el LLM
    # ------------------------------------------------------------------
    def _construir_user_prompt(
        self,
        concepto: str,
        unidad: str,
        alcance: str,
        clave_concepto: Optional[str],
        contexto_catalogo: dict,
        apu_similar: Optional[dict],
        base_similar_id: Optional[str],
    ) -> str:
        contexto = {
            "concepto": {
                "texto": concepto,
                "unidad": unidad,
                "clave": clave_concepto,
                "alcance": alcance,
            },
            "referencias_catalogo": contexto_catalogo,
            "apu_similar": apu_similar,
            "base_similar_id": base_similar_id,
            "instruccion": "Genera un borrador de APU siguiendo el contrato JSON v2.1.0.",
        }
        return json.dumps(contexto, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------------
    # Modo Tako (takeoffs) integrado
    # ------------------------------------------------------------------
    def modo_tako(self, instruccion: str) -> dict[str, Any]:
        """Delegona a Tako para cuantificación de takeoffs."""
        system_prompt = _cargar_system_prompt_tako()
        user_prompt = json.dumps(
            {"mensaje_usuario": instruccion, "partida": "SIN_PARTIDA"},
            ensure_ascii=False,
            indent=2,
        )
        datos, error = _llamar_llm(
            base_url=self.base_url,
            api_key=self.api_key,
            modelo=self.modelo,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
        )
        if error:
            raise RuntimeError(f"Error de Tako: {error}")
        return {"ok": True, "especialista": "Tako", "resultado": datos}

    # ------------------------------------------------------------------
    # Validar borrador existente (guardrails sobre disco)
    # ------------------------------------------------------------------
    def validar_borrador_existente(self, borrador_codigo: str) -> dict[str, Any]:
        datos = obtener_borrador_por_codigo(borrador_codigo)
        if not datos:
            raise ValueError(f"Borrador no encontrado: {borrador_codigo}")
        payload = json.loads(datos["payload_json"])
        borrador = BorradorAPU(**payload)

        self.tools = HerramientasApu(sesion_id=self.sesion_id, borrador_id=datos["id"])
        validacion = validar_borrador(
            borrador=borrador,
            claves_autorizadas=self.tools.claves_autorizadas,
            temporales_sesion=self.tools.temporales_sesion,
        )
        return {
            "borrador_codigo": borrador_codigo,
            "estado": datos["estado"],
            "valido": validacion["valido"],
            "advertencias": validacion["advertencias"],
            "bloqueos": validacion["bloqueos"],
            "confianza_global": datos["confianza_global"],
        }

    # ------------------------------------------------------------------
    # Aprobar borrador (cambia estado a aprobado)
    # ------------------------------------------------------------------
    def aprobar_borrador(
        self,
        borrador_codigo: str,
        revisado_por: str,
        aprobado_por: str,
    ) -> dict[str, Any]:
        datos = obtener_borrador_por_codigo(borrador_codigo)
        if not datos:
            raise ValueError(f"Borrador no encontrado: {borrador_codigo}")
        actualizar_estado_borrador(
            codigo=borrador_codigo,
            estado="aprobado",
            revisado_por=revisado_por,
            aprobado_por=aprobado_por,
        )
        return {
            "ok": True,
            "borrador_codigo": borrador_codigo,
            "estado": "aprobado",
            "revisado_por": revisado_por,
            "aprobado_por": aprobado_por,
        }

    # ------------------------------------------------------------------
    # Listar borradores
    # ------------------------------------------------------------------
    def listar_borradores(self, estado: Optional[str] = None) -> list[dict]:
        return listar_borradores(estado=estado)


# ---------------------------------------------------------------------------
# Funciones privadas de apoyo
# ---------------------------------------------------------------------------

def _buscar_apu_similar_en_canonico(clave_concepto: str) -> Optional[dict]:
    from src.apu_repository import buscar_apu_similar_por_concepto
    return buscar_apu_similar_por_concepto(clave_concepto)


def _cargar_system_prompt_apu() -> str:
    ruta = LAB_DIR / "docs" / "prompt_apu.md"
    if ruta.exists():
        return ruta.read_text(encoding="utf-8")
    return "Eres Apu, especialista en APU. Responde solo JSON válido."


def _cargar_system_prompt_tako() -> str:
    ruta = LAB_DIR / "docs" / "prompt_tako.md"
    if ruta.exists():
        return ruta.read_text(encoding="utf-8")
    return "Eres Tako, especialista en takeoffs. Responde solo JSON válido."


def _extraer_json_de_texto(texto: str) -> Optional[str]:
    """Intenta extraer un objeto JSON de cualquier parte del texto."""
    if not texto:
        return None
    # Buscar el primer { y el último }
    inicio = texto.find("{")
    fin = texto.rfind("}")
    if inicio == -1 or fin == -1 or fin < inicio:
        return None
    candidato = texto[inicio : fin + 1]
    try:
        json.loads(candidato)
        return candidato
    except json.JSONDecodeError:
        return None


def _llamar_llm(
    base_url: str,
    api_key: str,
    modelo: str,
    system_prompt: str,
    user_prompt: str,
) -> tuple[Optional[dict], Optional[str]]:
    import requests
    import re as _re

    intentos = [
        {"temperature": 0.1, "label": "baja"},
        {"temperature": 0.5, "label": "media"},
        {"temperature": 0.9, "label": "alta"},
    ]

    for intento in intentos:
        try:
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": modelo,
                "temperature": intento["temperature"],
                "max_tokens": 2048,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            r = requests.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers=headers,
                json=payload,
                timeout=120,
            )
            if r.status_code != 200:
                return None, f"HTTP {r.status_code}: {r.text[:300]}"
            data = r.json()
            mensaje = data["choices"][0]["message"]
            content = mensaje.get("content") or ""
            # Algunos modelos (deepseek-reasoner, etc.) usan reasoning_content
            if not content.strip() and mensaje.get("reasoning_content"):
                content = mensaje["reasoning_content"]

            # Limpiar cercas markdown
            content_limpio = _re.sub(r"^```(?:json)?", "", content.strip(), flags=_re.IGNORECASE).strip()
            content_limpio = _re.sub(r"```$", "", content_limpio).strip()

            # Intentar parsear directamente
            try:
                return json.loads(content_limpio), None
            except json.JSONDecodeError:
                pass

            # Intentar extraer JSON embebido en cualquier parte del texto
            json_extraido = _extraer_json_de_texto(content_limpio)
            if json_extraido:
                return json.loads(json_extraido), None

            # Si llegamos aquí, no hay JSON válido en este intento
            ultimo_error = f"Intento {intento['label']}: respuesta no es JSON válido. Contenido: {content_limpio[:300]}"

        except Exception as e:
            ultimo_error = f"Intento {intento['label']}: {str(e)}"

    return None, f"El modelo no devolvió JSON válido después de 3 intentos. Último error: {ultimo_error}"


def _crear_borrador_db_desde_modelo(
    borrador_codigo: str,
    clave_concepto: Optional[str],
    sesion_id: str,
    concepto: str,
    unidad: str,
    alcance: str,
    base_similar_id: Optional[str],
    confianza_global: float,
    payload_json: str,
) -> Any:
    from src.apu_models import ApuBorradorDB
    from src.apu_repository import crear_borrador_db

    bd = ApuBorradorDB(
        borrador_codigo=borrador_codigo,
        clave_concepto=clave_concepto,
        sesion_id=sesion_id,
        proveedor_llm="deepseek",
        modelo_llm="deepseek-flash",
        concepto=concepto,
        unidad=unidad,
        alcance=alcance,
        base_similar_id=base_similar_id,
        rendimiento_ref_valor=None,
        rendimiento_ref_unidad=None,
        confianza_global=confianza_global,
        estado="borrador_ia",
        payload_json=payload_json,
        archivo_espejo=None,
        creado_en=ahora_iso_builder(),
        actualizado_en=ahora_iso_builder(),
    )
    id_db = crear_borrador_db(bd)
    # Obtener el objeto con el id asignado
    from src.apu_repository import obtener_borrador_por_codigo
    datos = obtener_borrador_por_codigo(borrador_codigo)
    from src.apu_models import ApuBorradorDB as M
    return M(**{k: datos[k] for k in M.model_fields if k in datos})


def _guardar_espejo_json(borrador_codigo: str, datos: dict) -> str:
    from pathlib import Path
    dir_espejos = LAB_DIR / "data" / "borradores"
    dir_espejos.mkdir(parents=True, exist_ok=True)
    ruta = dir_espejos / f"{borrador_codigo}.json"
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(ruta)


def _actualizar_archivo_espejo(borrador_codigo: str, archivo_espejo: str) -> None:
    from src.apu_repository import conectar_laboratorio
    con = conectar_laboratorio()
    try:
        con.execute(
            "UPDATE apu_borrador SET archivo_espejo = ? WHERE borrador_codigo = ?",
            (archivo_espejo, borrador_codigo),
        )
        con.commit()
    finally:
        con.close()
