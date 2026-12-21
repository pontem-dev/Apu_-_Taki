"""
src/apu_models.py
=================
Modelos Pydantic y contratos JSON del agente Apu (v2.1.0).

Define la estructura estricta de entrada/salida del laboratorio APU,
alineada con el esquema canónico v1.4 (`apu_lineas`) y el esquema
de trabajo `laboratorio_apu.db`.

Regla financiera: NINGÚN modelo incluye campos económicos
(`costo_referencia`, `precio`, `precio_unitario`, `costo`, `importe`,
`costo_directo`, `indirectos`, `utilidad`, `pu`). Los cálculos
económicos son exclusivos de las vistas deterministas del sistema de costos.
"""

from __future__ import annotations

from typing import Optional, Literal, List
from pydantic import BaseModel, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# Tipos compartidos
# ---------------------------------------------------------------------------

TipoComponente = Literal["material", "mano_obra", "equipo", "herramienta", "auxiliar"]
ModoCantidad = Literal["cantidad", "rendimiento"]
AlcanceConcepto = Literal["suministro", "suministro_colocacion", "ambiguo"]
EstadoBorrador = Literal[
    "borrador_ia", "en_revision", "aprobado", "rechazado", "promovido"
]
TipoDelta = Literal[
    "cambio_cantidad",
    "cambio_rendimiento",
    "cambio_desperdicio",
    "cambio_clave",
    "cambio_unidad",
    "cambio_tipo",
    "nuevo_componente",
    "rechazo_componente",
    "cambio_alcance",
    "ok",
    "otro",
]
EventoBitacora = Literal[
    "tool_call",
    "tool_result",
    "guardrail_warn",
    "guardrail_block",
    "llm_response",
    "promotion",
]
CalidadDato = Literal["ok", "errata_corregida", "ambiguo", "revisar"]
FamiliaPerfil = Literal["ANGULO", "CANAL", "IE", "IR"]
ProcesoAcero = Literal["OXICORTE", "SOLDADURA"]


# ---------------------------------------------------------------------------
# Contrato de salida del LLM (componente individual del APU)
# ---------------------------------------------------------------------------

class ComponenteAPU(BaseModel):
    """Un renglón de la matriz de APU. Sin precios ni importes."""

    tipo: TipoComponente
    clave: Optional[str] = Field(default=None)
    id_temporal: Optional[str] = Field(default=None)
    descripcion: str
    unidad: str
    unidad_tiempo: Optional[str] = Field(default=None)
    modo_cantidad: ModoCantidad
    cantidad: Optional[float] = Field(default=None)
    rendimiento: Optional[float] = Field(default=None)
    factor_desperdicio: float = Field(default=0.0, ge=0.0)
    es_porcentual: bool = Field(default=False)
    es_estimado: bool = Field(default=False)
    requiere_revision: bool = Field(default=False)
    confianza: float = Field(default=0.0, ge=0.0, le=1.0)
    fuente_componente: Optional[str] = Field(default=None)
    nota: Optional[str] = Field(default=None)

    @model_validator(mode="after")
    def _validar_consistencia_modo(self) -> "ComponenteAPU":
        """Consistencia dimensional entre modo_cantidad, cantidad, rendimiento
        y campos porcentuales."""
        if self.modo_cantidad == "cantidad":
            if self.cantidad is None or self.cantidad <= 0:
                raise ValueError("modo_cantidad='cantidad' requiere cantidad > 0")
            if self.rendimiento is not None:
                raise ValueError("modo_cantidad='cantidad' no permite rendimiento")
        elif self.modo_cantidad == "rendimiento":
            if self.rendimiento is None or self.rendimiento <= 0:
                raise ValueError("modo_cantidad='rendimiento' requiere rendimiento > 0")
            if self.cantidad is not None:
                raise ValueError("modo_cantidad='rendimiento' no permite cantidad")

        if self.es_porcentual:
            if not (0.0 < (self.cantidad or 0) <= 1.0):
                raise ValueError("componente porcentual requiere 0.0 < cantidad <= 1.0")
            if self.rendimiento is not None:
                raise ValueError("componente porcentual no permite rendimiento")

        if self.factor_desperdicio < 0:
            raise ValueError("factor_desperdicio no puede ser negativo")

        # Clave e id_temporal mutuamente excluyentes
        if self.clave is not None and self.id_temporal is not None:
            raise ValueError("clave e id_temporal son mutuamente excluyentes")

        return self

    @field_validator("confianza")
    @classmethod
    def _validar_confianza(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError("confianza debe estar entre 0.0 y 1.0")
        return v


# ---------------------------------------------------------------------------
# Contrato de salida del LLM (borrador completo)
# ---------------------------------------------------------------------------

class BorradorAPU(BaseModel):
    """Estructura completa del borrador de APU generado por Apu."""

    especialista: Literal["Apu"] = Field(default="Apu")
    rol: Literal["APU"] = Field(default="APU")
    borrador_codigo: Optional[str] = Field(default=None)
    concepto: str
    clave_concepto: Optional[str] = Field(default=None)
    unidad: str
    alcance: AlcanceConcepto = Field(default="ambiguo")
    base_similar_id: Optional[str] = Field(default=None)
    referencias_usadas: List[str] = Field(default_factory=list)
    rendimiento_referencia: Optional[dict] = Field(default=None)
    componentes: List[ComponenteAPU] = Field(default_factory=list)
    supuestos: List[str] = Field(default_factory=list)
    alertas: List[str] = Field(default_factory=list)
    confianza_global: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("confianza_global")
    @classmethod
    def _validar_confianza_global(cls, v: float) -> float:
        if not 0.0 <= v <= 1.0:
            raise ValueError("confianza_global debe estar entre 0.0 y 1.0")
        return v

    def componentes_sin_clave(self) -> List[ComponenteAPU]:
        """Componentes que faltan por asignar clave oficial (estimados)."""
        return [c for c in self.componentes if c.clave is None and c.id_temporal is None]

    def componentes_estimados(self) -> List[ComponenteAPU]:
        """Componentes marcados como estimados (requieren revisión humana)."""
        return [c for c in self.componentes if c.es_estimado]


# ---------------------------------------------------------------------------
# Modelo de persistencia en laboratorio_apu.db (apu_borrador)
# ---------------------------------------------------------------------------

class ApuBorradorDB(BaseModel):
    id: Optional[int] = None
    borrador_codigo: str
    clave_concepto: Optional[str] = None
    sesion_id: str
    proveedor_llm: str = Field(default="deepseek")
    modelo_llm: str = Field(default="deepseek-flash")
    concepto: str
    unidad: str
    alcance: AlcanceConcepto
    base_similar_id: Optional[str] = None
    rendimiento_ref_valor: Optional[float] = None
    rendimiento_ref_unidad: Optional[str] = None
    confianza_global: float = Field(ge=0.0, le=1.0)
    estado: EstadoBorrador = Field(default="borrador_ia")
    payload_json: str
    archivo_espejo: Optional[str] = None
    creado_en: Optional[str] = None
    actualizado_en: Optional[str] = None
    revisado_por: Optional[str] = None
    aprobado_en: Optional[str] = None
    aprobado_por: Optional[str] = None
    promovido_en: Optional[str] = None
    promovido_apu_id: Optional[str] = None


# ---------------------------------------------------------------------------
# Modelo de bitácora (llm_bitacora)
# ---------------------------------------------------------------------------

class LlmBitacoraDB(BaseModel):
    id: Optional[int] = None
    sesion_id: str
    borrador_id: Optional[int] = None
    paso: int
    evento: EventoBitacora
    nombre_tool: Optional[str] = None
    args_json: Optional[str] = None
    resultado_json: Optional[str] = None
    creado_en: Optional[str] = None


# ---------------------------------------------------------------------------
# Modelo de corrección humana (apu_correccion)
# ---------------------------------------------------------------------------

class ApuCorreccionDB(BaseModel):
    id: Optional[int] = None
    borrador_id: int
    campo_o_componente: str
    valor_ia_json: Optional[str] = None
    valor_humano_json: Optional[str] = None
    tipo_delta: TipoDelta
    comentario: Optional[str] = None
    revisado_por: Optional[str] = None
    creado_en: Optional[str] = None
    actualizado_en: Optional[str] = None


# ---------------------------------------------------------------------------
# Modelo de insumo pendiente (insumo_pendiente)
# ---------------------------------------------------------------------------

class InsumoPendienteDB(BaseModel):
    id_temporal: str
    sesion_id: str
    borrador_id: Optional[int] = None
    tipo: TipoComponente
    descripcion: str
    unidad: str
    justificacion: Optional[str] = None
    clave_oficial_asignada: Optional[str] = None
    estado: Literal["pendiente", "aprobado", "fusionado", "descartado"] = (
        "pendiente"
    )
    creado_en: Optional[str] = None
    actualizado_en: Optional[str] = None


# ---------------------------------------------------------------------------
# Contrato de herramientas (funciones del LLM)
# ---------------------------------------------------------------------------

class BuscarInsumoArgs(BaseModel):
    texto: str = Field(min_length=2)
    unidad_opcional: Optional[str] = None
    tipo_opcional: Optional[TipoComponente] = None


class ProponerInsumoNuevoArgs(BaseModel):
    descripcion: str = Field(min_length=4)
    unidad: str = Field(min_length=1)
    tipo: TipoComponente
    justificacion: Optional[str] = None


class ConsultarReferenciaTecnicaArgs(BaseModel):
    tabla: Literal["rendimiento_referencia", "consumo_perfil_acero"]
    consulta: str = Field(min_length=2)
    familia_perfil: Optional[FamiliaPerfil] = None


# ---------------------------------------------------------------------------
# Comando slash del CLI (para parseo interno)
# ---------------------------------------------------------------------------

class ComandoSLASH(BaseModel):
    comando: Literal[
        "apu", "tako", "buscar", "ref", "matriz", "diff",
        "exportar", "importar", "aprobar", "promover", "salir",
    ]
    argumento: Optional[str] = None
