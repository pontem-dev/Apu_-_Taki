"""
src/apu_builder.py
==================
Orquestador del agente Apu (v2.1.1).

Implementa function calling real: el LLM puede invocar buscar_insumo,
proponer_insumo_nuevo y consultar_referencia_tecnica mediante tool_calls
en un bucle de hasta LIMITE_TOTAL_HERRAMIENTAS llamadas.

No toca precios ni modifica la base canónica directamente.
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
)
from src.apu_repository import (
    conectar_laboratorio,
    crear_borrador_db,
    obtener_borrador_por_codigo,
    actualizar_estado_borrador,
    listar_borradores,
    buscar_concepto,
    ahora_iso,
    registrar_bitacora,
    registrar_evento,
    generar_clave_concepto_provisional,
    LAB_DIR,
)
from src.apu_tools import HerramientasApu
from src.apu_hooks import HooksApu
from src.apu_guardrails import validar_borrador, GuardrailViolation


def ahora_iso_builder() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Esquema de tools en formato OpenAI
# ---------------------------------------------------------------------------

TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "buscar_insumo",
            "description": "Busca insumos, cuadrillas, equipos o auxiliares existentes. Con tipo_opcional='auxiliar' devuelve APUs vigentes con clave APU:<codigo> (recetas anidadas) y auxiliares de catálogo con precio como AUX:<clave> (p. ej. PU2026: demolición, excavación, concreto). Devuelve claves y descripciones, NUNCA precios.",
            "parameters": {
                "type": "object",
                "properties": {
                    "texto": {
                        "type": "string",
                        "description": "Palabras clave en español, ej. 'concreto 250' o 'cuadrilla albañil'",
                    },
                    "tipo_opcional": {
                        "type": "string",
                        "enum": ["material", "mano_obra", "equipo", "herramienta", "auxiliar"],
                        "description": "Filtro opcional por tipo. Usa 'auxiliar' para buscar APUs existentes que puedan incluirse como subproceso auxiliar (clave APU:<codigo>)",
                    },
                    "unidad_opcional": {
                        "type": "string",
                        "description": "Filtro opcional por unidad (m2, kg, pza, jor, hr)",
                    },
                },
                "required": ["texto"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "proponer_insumo_nuevo",
            "description": "Registra un insumo faltante que no existe en el catálogo. Devuelve un id_temporal.",
            "parameters": {
                "type": "object",
                "properties": {
                    "descripcion": {
                        "type": "string",
                        "description": "Descripción del insumo faltante",
                    },
                    "unidad": {
                        "type": "string",
                        "description": "Unidad del insumo (m2, kg, pza, jor, hr)",
                    },
                    "tipo": {
                        "type": "string",
                        "enum": ["material", "mano_obra", "equipo", "herramienta", "auxiliar"],
                    },
                    "justificacion": {
                        "type": "string",
                        "description": "Por qué crees que este insumo debería existir",
                    },
                },
                "required": ["descripcion", "unidad", "tipo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "consultar_referencia_tecnica",
            "description": "Consulta referencias técnicas: rendimientos por receta/concepto, componentes de receta y pesos de perfiles ligados a insumos. Solo rendimientos, consumos, cuadrillas y pesos; NUNCA precios.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tabla": {
                        "type": "string",
                        "enum": [
                            "v_concepto_rendimientos_ref",
                            "v_receta_componentes",
                            "rendimientos_referencia",
                            "v_elementos_pesos_insumos",
                        ],
                    },
                    "consulta": {
                        "type": "string",
                        "description": "Palabras clave para buscar en la tabla técnica",
                    },
                },
                "required": ["tabla", "consulta"],
            },
        },
    },
]


class ApuBuilder:
    """Orquesta la generación de un borrador de APU con function calling."""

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
        """Genera un borrador de APU con function calling."""
        self.hooks.pre_flight(concepto, unidad, alcance, clave_concepto)
        self.tools = HerramientasApu(sesion_id=self.sesion_id)

        # Obtener info del concepto y APU similar (sin precios)
        apu_similar: Optional[dict] = None
        analogos: Optional[dict] = None
        apus_similares_rag: list[dict] = []
        estructura_similar: Optional[dict] = None
        if clave_concepto:
            concepto_info = buscar_concepto(clave_concepto)
            if concepto_info:
                apu_similar = _buscar_apu_similar_en_canonico(clave_concepto)
                try:
                    from src.apu_repository import obtener_referencias_analogas
                    analogos = obtener_referencias_analogas(clave_concepto)
                except Exception:
                    analogos = None
                try:
                    from src.apu_repository import obtener_estructura_apu_similar
                    estructura_similar = obtener_estructura_apu_similar(clave_concepto)
                except Exception:
                    estructura_similar = None

        # RAG de similitud: buscar APUs análogos por texto (sin precios)
        try:
            from src.apu_repository import buscar_apus_similares, obtener_estructura_apu_similar
            apus_similares_rag = buscar_apus_similares(concepto, limite=5)
        except Exception:
            apus_similares_rag = []
        if base_similar_id is None and apus_similares_rag:
            base_similar_id = apus_similares_rag[0].get("apu_codigo")
        if estructura_similar is None and apus_similares_rag:
            clave_top = apus_similares_rag[0].get("concepto_clave")
            if clave_top:
                try:
                    from src.apu_repository import obtener_estructura_apu_similar
                    estructura_similar = obtener_estructura_apu_similar(clave_top)
                except Exception:
                    estructura_similar = None

        # Clave de concepto: si el usuario no dio una, se asigna una provisional
        # PRE-XXXX para que el borrador pueda revisarse y promoverse despues.
        if not clave_concepto:
            clave_concepto = generar_clave_concepto_provisional()

        # Construir prompt inicial (SIN contexto_catalogo: el LLM lo obtendrá por tools)
        system_prompt = _cargar_system_prompt_apu()
        user_prompt = self._construir_user_prompt(
            concepto=concepto,
            unidad=unidad,
            alcance=alcance,
            clave_concepto=clave_concepto,
            apu_similar=apu_similar,
            base_similar_id=base_similar_id,
            apus_similares=apus_similares_rag,
            estructura_similar=estructura_similar,
        )

        # Autorizar claves canónicas que vienen de la estructura análoga (RAG):
        # provienen de canonico_lab.db (JOIN insumos), no son invenciones del LLM.
        if estructura_similar:
            for comp_est in estructura_similar.get("componentes", []) or []:
                clave_est = comp_est.get("insumo_clave") or comp_est.get("clave")
                if clave_est:
                    self.tools.claves_autorizadas.add(str(clave_est))

        # Bucle de function calling
        datos_llm, error = self._llamar_con_tools(system_prompt, user_prompt)

        if error:
            raise RuntimeError(f"Error del LLM: {error}")

        # Validar con Pydantic
        try:
            borrador = BorradorAPU(**datos_llm)
        except Exception as e:
            raise GuardrailViolation(f"JSON del LLM no cumple el contrato: {e}")
        # La clave de concepto del borrador es la resuelta/provisional del laboratorio
        borrador.clave_concepto = clave_concepto

        # Ejecutar guardrails deterministas
        validacion = validar_borrador(
            borrador=borrador,
            claves_autorizadas=self.tools.claves_autorizadas,
            temporales_sesion=self.tools.temporales_sesion,
            costos_analogos=analogos,
            concepto_esperado=concepto,
            unidad_esperada=unidad,
        )

        # Post-LLM hook
        post = self.hooks.post_llm(borrador=borrador, validacion_guardrails=validacion)

        if not post["ok"]:
            raise GuardrailViolation(
                "Guardrails bloquearon el borrador: " + "; ".join(post["bloqueos"])
            )

        confianza_global = min(borrador.confianza_global, validacion["confianza_max_permitida"])

        # Persistir
        borrador_codigo = f"BR-{uuid.uuid4().hex[:8]}"
        borrador.borrador_codigo = borrador_codigo
        payload_json = borrador.model_dump_json(ensure_ascii=False, indent=2)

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
            proveedor_llm=self._proveedor_llm(),
            modelo_llm=self.modelo,
        )

        self.borrador_db_id = borrador_db.id
        self.borrador_codigo = borrador_codigo
        self.tools.borrador_id = borrador_db.id
        self.hooks.borrador_id = borrador_db.id

        # Enlazar insumos propuestos durante las tools (se crearon con borrador_id NULL)
        try:
            from src.apu_repository import asociar_insumos_pendientes_sesion
            asociar_insumos_pendientes_sesion(self.sesion_id, borrador_db.id)
        except Exception:
            pass

        # A-02: registrar generación en bitácora de eventos
        try:
            registrar_evento(
                evento="generacion",
                actor=f"Apu ({self.modelo})",
                borrador_id=borrador_db.id,
                borrador_codigo=borrador_codigo,
                sesion_id=self.sesion_id,
                detalle={
                    "concepto": concepto,
                    "unidad": unidad,
                    "alcance": alcance,
                    "componentes": len(borrador.componentes),
                    "confianza_global": confianza_global,
                    "advertencias": len(validacion["advertencias"]),
                },
            )
        except Exception:
            pass

        archivo_espejo = _guardar_espejo_json(
            borrador_codigo=borrador_codigo, datos=borrador.model_dump()
        )
        actualizar_estado_borrador(
            codigo=borrador_codigo, estado="borrador_ia", revisado_por=None, aprobado_por=None
        )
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
    # Proveedor LLM (schema apu_borrador solo admite deepseek/gemini/openai)
    # ------------------------------------------------------------------
    def _proveedor_llm(self) -> str:
        texto = f"{self.base_url} {self.modelo}".lower()
        if "deepseek" in texto:
            return "deepseek"
        if "gemini" in texto or "googleapis" in texto:
            return "gemini"
        return "openai"

    # ------------------------------------------------------------------
    # Bucle de function calling
    # ------------------------------------------------------------------
    def _llamar_con_tools(self, system_prompt: str, user_prompt: str) -> tuple[Optional[dict], Optional[str]]:
        """Bucle de llamadas al LLM con tools. Retorna (json_final, error)."""
        import requests

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        max_iteraciones = 12  # safety: no más de 12 rounds
        for iteracion in range(max_iteraciones):
            # Verificar presupuesto antes de llamar
            if self.tools and self.tools.contador_total >= 8:
                # Forzar al LLM a responder sin tools
                messages.append({
                    "role": "system",
                    "content": "Has alcanzado el límite de herramientas. Debés responder AHORA con el JSON final sin usar herramientas."
                })
                tools_enviar = []
            else:
                tools_enviar = TOOLS_SCHEMA

            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            payload = {
                "model": self.modelo,
                "temperature": 0.1,
                "max_tokens": 8192,
                "messages": messages,
            }
            if tools_enviar:
                payload["tools"] = tools_enviar

            # A-01: snapshot del prompt exacto enviado al LLM
            prompt_snapshot = json.dumps(messages, ensure_ascii=False)

            try:
                r = requests.post(
                    f"{self.base_url.rstrip('/')}/chat/completions",
                    headers=headers,
                    json=payload,
                    timeout=120,
                )
            except Exception as e:
                return None, f"Error de conexión (iter {iteracion}): {e}"

            if r.status_code != 200:
                return None, f"HTTP {r.status_code} (iter {iteracion}): {r.text[:300]}"

            data = r.json()
            choice = data["choices"][0]
            mensaje = choice["message"]

            # A-01: registrar prompt completo y respuesta cruda del LLM
            try:
                registrar_bitacora(
                    sesion_id=self.sesion_id,
                    borrador_id=self.borrador_db_id,
                    evento="llm_response",
                    nombre_tool=f"llm_iter_{iteracion}",
                    prompt_enviado=prompt_snapshot,
                    respuesta_cruda=json.dumps(mensaje, ensure_ascii=False),
                )
            except Exception:
                pass  # la auditoría nunca debe tumbar la generación

            # Verificar si hay tool_calls
            if mensaje.get("tool_calls"):
                # DeepSeek thinking mode exige devolver reasoning_content en el
                # mensaje assistant que contiene los tool_calls.
                assistant_msg: dict[str, Any] = {
                    "role": "assistant",
                    "content": mensaje.get("content") or "",
                    "tool_calls": mensaje.get("tool_calls"),
                }
                if mensaje.get("reasoning_content"):
                    assistant_msg["reasoning_content"] = mensaje.get("reasoning_content")
                messages.append(assistant_msg)

                # Ejecutar cada tool call y agregar su resultado
                for tc in mensaje.get("tool_calls") or []:
                    nombre_funcion = tc["function"]["name"]
                    try:
                        args = json.loads(tc["function"]["arguments"])
                    except json.JSONDecodeError:
                        args = {}

                    # Ejecutar la tool correspondiente (errores de args vuelven al LLM)
                    try:
                        if nombre_funcion == "buscar_insumo":
                            resultado = self.tools.buscar_insumo(BuscarInsumoArgs(**args))
                        elif nombre_funcion == "proponer_insumo_nuevo":
                            resultado = self.tools.proponer_insumo_nuevo(ProponerInsumoNuevoArgs(**args))
                        elif nombre_funcion == "consultar_referencia_tecnica":
                            resultado = self.tools.consultar_referencia_tecnica(ConsultarReferenciaTecnicaArgs(**args))
                        else:
                            resultado = {"ok": False, "error": f"Tool desconocida: {nombre_funcion}"}
                    except Exception as e:
                        resultado = {
                            "ok": False,
                            "error": f"Argumentos invalidos para {nombre_funcion}: {e}",
                        }

                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(resultado, ensure_ascii=False),
                    })

                    # Aviso al usuario en terminal (ASCII para consolas Windows cp1252)
                    print(f"  [tool] {nombre_funcion}({tc['function']['arguments']})")

                continue  # siguiente iteración del bucle

            # Sin tool_calls: intentar extraer JSON
            content = mensaje.get("content") or ""
            if not content.strip() and mensaje.get("reasoning_content"):
                content = mensaje["reasoning_content"]

            content_limpio = re.sub(r"^```(?:json)?", "", content.strip(), flags=re.IGNORECASE).strip()
            content_limpio = re.sub(r"```$", "", content_limpio).strip()

            try:
                return json.loads(content_limpio), None
            except json.JSONDecodeError:
                pass

            json_extraido = _extraer_json_de_texto(content_limpio)
            if json_extraido:
                return json.loads(json_extraido), None

            # No tiene tool_calls ni JSON válido: forzar siguiente iteración
            messages.append({
                "role": "user",
                "content": "Tu respuesta no contiene JSON válido. Debes responder ÚNICAMENTE con JSON que cumpla el contrato."
            })

        return None, "El LLM no devolvió JSON válido después de iteraciones."

    # ------------------------------------------------------------------
    # Construir prompt de usuario
    # ------------------------------------------------------------------
    def _construir_user_prompt(
        self,
        concepto: str,
        unidad: str,
        alcance: str,
        clave_concepto: Optional[str],
        apu_similar: Optional[dict],
        base_similar_id: Optional[str],
        apus_similares: Optional[list[dict]] = None,
        estructura_similar: Optional[dict] = None,
    ) -> str:
        contexto = {
            "concepto": {
                "texto": concepto,
                "unidad": unidad,
                "clave": clave_concepto,
                "alcance": alcance,
            },
            "apu_similar": apu_similar,
            "apus_similares": apus_similares or [],
            "estructura_apu_similar": estructura_similar,
            "base_similar_id": base_similar_id,
            "instruccion": (
                "Genera un borrador de APU siguiendo el contrato JSON. Usa las herramientas "
                "disponibles para buscar insumos en el catálogo antes de proponer componentes. "
                "Si hay 'apus_similares' o 'estructura_apu_similar', úsalos como referencia "
                "estructural (componentes, cantidades y rendimientos típicos); nunca contienen precios."
            ),
        }
        return json.dumps(contexto, ensure_ascii=False, indent=2)

    # ------------------------------------------------------------------
    # Modo Tako
    # ------------------------------------------------------------------
    def modo_tako(self, instruccion: str) -> dict[str, Any]:
        system_prompt = _cargar_system_prompt_tako()
        user_prompt = json.dumps(
            {"mensaje_usuario": instruccion, "partida": "SIN_PARTIDA"},
            ensure_ascii=False,
            indent=2,
        )
        datos, error = self._llamar_con_tools(system_prompt, user_prompt)
        if error:
            raise RuntimeError(f"Error de Tako: {error}")
        return {"ok": True, "especialista": "Tako", "resultado": datos}

    # ------------------------------------------------------------------
    # Validar, aprobar, listar
    # ------------------------------------------------------------------
    def validar_borrador_existente(self, borrador_codigo: str) -> dict[str, Any]:
        datos = obtener_borrador_por_codigo(borrador_codigo)
        if not datos:
            raise ValueError(f"Borrador no encontrado: {borrador_codigo}")
        payload = json.loads(datos["payload_json"])
        borrador = BorradorAPU(**payload)
        self.tools = HerramientasApu(sesion_id=self.sesion_id, borrador_id=datos["id"])

        # Reconstruir claves autorizadas verificando que existan en canonico
        claves_ok: set[str] = set()
        temporales_ok: set[str] = set()
        try:
            from src.apu_repository import (
                conectar_canonico_ro,
                resolver_insumo_id,
                es_clave_apu_auxiliar,
                resolver_referencia_apu,
                es_clave_auxiliar_catalogo,
                resolver_referencia_auxiliar_catalogo,
            )
            con_can = conectar_canonico_ro()
            try:
                for comp in borrador.componentes:
                    if not comp.clave:
                        continue
                    if es_clave_apu_auxiliar(comp.clave):
                        if comp.tipo == "auxiliar" and resolver_referencia_apu(con_can, comp.clave):
                            claves_ok.add(comp.clave)
                    elif es_clave_auxiliar_catalogo(comp.clave):
                        if comp.tipo == "auxiliar" and resolver_referencia_auxiliar_catalogo(con_can, comp.clave):
                            claves_ok.add(comp.clave)
                    elif resolver_insumo_id(con_can, comp.clave, comp.tipo):
                        claves_ok.add(comp.clave)
            finally:
                con_can.close()
        except Exception:
            claves_ok = {c.clave for c in borrador.componentes if c.clave}
        try:
            sesion_borrador = datos.get("sesion_id")
            if sesion_borrador:
                con_lab = conectar_laboratorio()
                try:
                    filas = con_lab.execute(
                        "SELECT id_temporal FROM insumo_pendiente WHERE sesion_id = ?",
                        (sesion_borrador,),
                    ).fetchall()
                    temporales_ok = {r["id_temporal"] for r in filas}
                finally:
                    con_lab.close()
        except Exception:
            temporales_ok = {c.id_temporal for c in borrador.componentes if c.id_temporal}

        analogos = None
        clave_concepto = datos.get("clave_concepto")
        if clave_concepto:
            try:
                from src.apu_repository import obtener_referencias_analogas
                analogos = obtener_referencias_analogas(clave_concepto)
            except Exception:
                analogos = None
        validacion = validar_borrador(
            borrador=borrador,
            claves_autorizadas=claves_ok,
            temporales_sesion=temporales_ok,
            costos_analogos=analogos,
        )
        return {
            "borrador_codigo": borrador_codigo,
            "estado": datos["estado"],
            "valido": validacion["valido"],
            "advertencias": validacion["advertencias"],
            "bloqueos": validacion["bloqueos"],
            "confianza_global": datos["confianza_global"],
        }

    def aprobar_borrador(self, borrador_codigo: str, revisado_por: str, aprobado_por: str) -> dict[str, Any]:
        datos = obtener_borrador_por_codigo(borrador_codigo)
        if not datos:
            raise ValueError(f"Borrador no encontrado: {borrador_codigo}")

        # 4.59 / 4.30: validar payload y guardrails antes de aprobar
        if not datos.get("payload_json"):
            raise ValueError("El borrador no tiene payload JSON; no se puede aprobar.")
        try:
            validacion = self.validar_borrador_existente(borrador_codigo)
        except Exception as e:
            raise ValueError(f"El payload del borrador es inválido: {e}")
        if validacion["bloqueos"]:
            raise ValueError(
                "No se puede aprobar un borrador con bloqueos: "
                + "; ".join(validacion["bloqueos"])
            )
        if not validacion["valido"]:
            raise ValueError("No se puede aprobar un borrador que no pasó los guardrails.")

        actualizar_estado_borrador(
            codigo=borrador_codigo,
            estado="aprobado",
            revisado_por=revisado_por,
            aprobado_por=aprobado_por,
        )
        try:
            registrar_evento(
                evento="aprobacion",
                actor=aprobado_por,
                borrador_id=datos.get("id"),
                borrador_codigo=borrador_codigo,
                sesion_id=self.sesion_id,
                detalle={
                    "revisado_por": revisado_por,
                    "aprobado_por": aprobado_por,
                    "advertencias": validacion["advertencias"],
                },
            )
        except Exception:
            pass
        return {
            "ok": True,
            "borrador_codigo": borrador_codigo,
            "estado": "aprobado",
            "revisado_por": revisado_por,
            "aprobado_por": aprobado_por,
        }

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
    if not texto:
        return None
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
    proveedor_llm: str = "deepseek",
    modelo_llm: str = "deepseek-flash",
) -> Any:
    from src.apu_models import ApuBorradorDB
    from src.apu_repository import crear_borrador_db

    bd = ApuBorradorDB(
        borrador_codigo=borrador_codigo,
        clave_concepto=clave_concepto,
        sesion_id=sesion_id,
        proveedor_llm=proveedor_llm,
        modelo_llm=modelo_llm,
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