"""
src/llm_3.py
============
Búsqueda y correspondencia estricta con el catálogo de costos (v2.1.0).

Todas las búsquedas delegan en src/apu_repository.py para evitar lógica
duplicada. NUNCA se devuelven precios al LLM.
"""

from __future__ import annotations

from typing import Optional

from src.apu_repository import (
    buscar_insumos_catalogo,
    buscar_cuadrillas,
    buscar_equipos,
    filtrar_por_texto,
    validar_clave_existe,
    conectar_canonico_ro,
)


def buscar_clave_por_descripcion(
    descripcion: str,
    tipo_opcional: Optional[str] = None,
    limite: int = 5,
) -> list[dict]:
    """Busca claves oficiales de insumos por descripción normalizada."""
    resultados = buscar_insumos_catalogo(
        texto=descripcion,
        limite=limite,
        tipo_opcional=tipo_opcional,
    )
    return resultados[:limite]


def buscar_cuadrilla_por_nombre(nombre: str, limite: int = 5) -> list[dict]:
    """Busca cuadrillas por nombre (filtrado en Python para no perderse nada por LIMIT)."""
    todas = buscar_cuadrillas(limite=1000)
    return filtrar_por_texto(todas, nombre, ["cuadrilla_nombre", "cuadrilla_clave"])[:limite]


def buscar_equipo_por_nombre(nombre: str, limite: int = 5) -> list[dict]:
    """Busca equipos por nombre (filtrado en Python para no perderse nada por LIMIT)."""
    todos = buscar_equipos(limite=1000)
    return filtrar_por_texto(todos, nombre, ["equipo_nombre", "equipo_clave"])[:limite]


def validar_clave_existe(clave: str, tabla: str = "insumos") -> bool:
    """Verifica si una clave existe en la tabla indicada de canonico_lab.db."""
    from src.apu_repository import validar_clave_existe as _validar
    return _validar(clave, tabla)


def conectar_ro():
    """Alias para conectar a canonico_lab.db en solo lectura."""
    return conectar_canonico_ro()
