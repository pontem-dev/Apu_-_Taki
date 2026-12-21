"""
src/apu_guardrails.py
=====================
Guardrails deterministas del agente Apu (v2.1.0).

Valida el JSON del LLM antes de persistir:
1. Identificación: clave e id_temporal mutuamente excluyentes.
2. Dimensional y modo_cantidad.
3. Confianza entre 0 y 1.
4. Anti-outliers vs análogos (0.33x - 3.0x).
5. Protección financiera: rechaza campos de precios/costos.
6. Integridad de referencias.
"""

from __future__ import annotations

from typing import Any, Optional

from src.apu_models import BorradorAPU

# Lista negra de campos financieros prohibidos en la salida del LLM
CAMPOS_FINANCIEROS_PROHIBIDOS = {
    "costo_referencia",
    "precio",
    "precio_unitario",
    "costo",
    "importe",
    "costo_directo",
    "indirectos",
    "utilidad",
    "total",
    "pu",
    "costo_unitario",
}

# Umbrales de anti-outliers (rango respecto a análogo)
FACTOR_MIN_OUTLIER = 0.33
FACTOR_MAX_OUTLIER = 3.0


class GuardrailViolation(Exception):
    """Se lanza cuando el borrador no pasa un guardrail determinista."""
    pass


def validar_borrador(
    borrador: BorradorAPU,
    claves_autorizadas: set[str],
    temporales_sesion: set[str],
    costos_analogos: Optional[dict[str, float]] = None,
) -> dict[str, Any]:
    """
    Ejecuta todos los guardrails sobre un BorradorAPU.
    Devuelve un dict con:
      - valido: bool
      - advertencias: list[str]
      - bloqueos: list[str]
      - requiere_revision_forzado: bool
      - confianza_max_permitida: float
    """
    advertencias: list[str] = []
    bloqueos: list[str] = []
    requiere_revision_forzado = False
    confianza_max = 1.0

    # 1. Identificación: clave e id_temporal mutuamente excluyentes
    for i, comp in enumerate(borrador.componentes):
        if comp.clave is not None and comp.id_temporal is not None:
            bloqueos.append(
                f"Componente {i+1} ({comp.descripcion}): clave e id_temporal son mutuamente excluyentes"
            )
        if comp.clave is not None and comp.clave not in claves_autorizadas:
            bloqueos.append(
                f"Componente {i+1} ({comp.descripcion}): clave '{comp.clave}' no está en claves autorizadas"
            )
        if comp.id_temporal is not None and comp.id_temporal not in temporales_sesion:
            bloqueos.append(
                f"Componente {i+1} ({comp.descripcion}): id_temporal '{comp.id_temporal}' no existe en esta sesión"
            )

    # 2. Dimensional y modo_cantidad (ya validado por Pydantic, pero rechequeo explícito)
    for i, comp in enumerate(borrador.componentes):
        if comp.modo_cantidad == "cantidad":
            if comp.cantidad is None or comp.cantidad <= 0:
                bloqueos.append(
                    f"Componente {i+1} ({comp.descripcion}): modo_cantidad='cantidad' requiere cantidad > 0"
                )
            if comp.rendimiento is not None:
                bloqueos.append(
                    f"Componente {i+1} ({comp.descripcion}): modo_cantidad='cantidad' no permite rendimiento"
                )
        elif comp.modo_cantidad == "rendimiento":
            if comp.rendimiento is None or comp.rendimiento <= 0:
                bloqueos.append(
                    f"Componente {i+1} ({comp.descripcion}): modo_cantidad='rendimiento' requiere rendimiento > 0"
                )
            if comp.cantidad is not None:
                bloqueos.append(
                    f"Componente {i+1} ({comp.descripcion}): modo_cantidad='rendimiento' no permite cantidad"
                )

        if comp.es_porcentual:
            if not (0.0 < (comp.cantidad or 0) <= 1.0):
                bloqueos.append(
                    f"Componente {i+1} ({comp.descripcion}): componente porcentual requiere 0.0 < cantidad <= 1.0"
                )
            if comp.rendimiento is not None:
                bloqueos.append(
                    f"Componente {i+1} ({comp.descripcion}): componente porcentual no permite rendimiento"
                )

        if comp.factor_desperdicio < 0:
            bloqueos.append(
                f"Componente {i+1} ({comp.descripcion}): factor_desperdicio no puede ser negativo"
            )

    # 3. Confianza
    if not 0.0 <= borrador.confianza_global <= 1.0:
        bloqueos.append("confianza_global debe estar entre 0.0 y 1.0")
    for comp in borrador.componentes:
        if not 0.0 <= comp.confianza <= 1.0:
            bloqueos.append(
                f"Componente {comp.descripcion}: confianza fuera de rango [0,1]"
            )

    # 4. Protección financiera: inspeccionar claves y valores del JSON en busca
    # de términos prohibidos. Se busca como clave JSON ("campo":) o como valor
    # string (": "campo"") para evitar falsos positivos por subcadenas
    # (ej. "apu" contiene "pu").
    texto_json = borrador.model_dump_json()
    texto_lower = texto_json.lower()
    for campo in CAMPOS_FINANCIEROS_PROHIBIDOS:
        patron_clave = f'"{campo}":'
        patron_valor = f': "{campo}"'
        if patron_clave in texto_lower or patron_valor in texto_lower:
            bloqueos.append(
                f"Campo financiero prohibido detectado: '{campo}'. El LLM no debe incluir precios ni costos."
            )
            requiere_revision_forzado = True
            confianza_max = min(confianza_max, 0.0)

    # 5. Anti-outliers vs análogos (0.33x - 3.0x)
    # costos_analogos: mapa clave_insumo -> valor de referencia (float) o
    # dict {"cantidad": x, "rendimiento": y} con valores típicos de APUs análogos.
    # Se compara la cantidad o el rendimiento del componente contra su análogo.
    if costos_analogos:
        for i, comp in enumerate(borrador.componentes):
            if comp.es_porcentual:
                continue
            clave_ref = comp.clave or comp.id_temporal
            if not clave_ref or clave_ref not in costos_analogos:
                continue
            ref = costos_analogos[clave_ref]
            campo = "cantidad" if comp.modo_cantidad == "cantidad" else "rendimiento"
            valor_actual = comp.cantidad if campo == "cantidad" else comp.rendimiento
            if isinstance(ref, dict):
                valor_ref = ref.get(campo)
            else:
                valor_ref = ref
            try:
                valor_ref = float(valor_ref) if valor_ref is not None else None
            except (TypeError, ValueError):
                continue
            if not valor_ref or valor_ref <= 0 or valor_actual is None:
                continue
            ratio = valor_actual / valor_ref
            if ratio < FACTOR_MIN_OUTLIER or ratio > FACTOR_MAX_OUTLIER:
                advertencias.append(
                    f"Componente {i+1} ({comp.descripcion}): {campo} {valor_actual} es outlier "
                    f"vs análogo {valor_ref:.4g} (ratio {ratio:.2f}x; rango permitido "
                    f"{FACTOR_MIN_OUTLIER}x-{FACTOR_MAX_OUTLIER}x)"
                )
                requiere_revision_forzado = True
                confianza_max = min(confianza_max, 0.5)

    # 6. Integridad de referencias
    fuentes_componentes = {
        c.fuente_componente for c in borrador.componentes if c.fuente_componente
    }
    for fuente in fuentes_componentes:
        if fuente not in borrador.referencias_usadas:
            advertencias.append(
                f"fuente_componente '{fuente}' no está en referencias_usadas"
            )

    # 7. Si hay bloqueos, confianza máxima baja
    if bloqueos:
        confianza_max = 0.0
        requiere_revision_forzado = True

    # 8. Si hay componentes sin clave y sin id_temporal, forzar revisión
    sin_clave = borrador.componentes_sin_clave()
    if sin_clave:
        advertencias.append(
            f"{len(sin_clave)} componente(s) sin clave oficial ni id_temporal (requieren cotización humana)"
        )
        requiere_revision_forzado = True
        confianza_max = min(confianza_max, 0.45)

    valido = len(bloqueos) == 0

    return {
        "valido": valido,
        "advertencias": advertencias,
        "bloqueos": bloqueos,
        "requiere_revision_forzado": requiere_revision_forzado,
        "confianza_max_permitida": confianza_max,
    }


def validar_campos_financiamiento_en_texto(texto: str) -> list[str]:
    """Busca términos financieros prohibidos en texto libre (notas, supuestos, alertas)."""
    hallados: list[str] = []
    texto_lower = texto.lower()
    for campo in CAMPOS_FINANCIEROS_PROHIBIDOS:
        if campo in texto_lower:
            hallados.append(campo)
    return hallados
