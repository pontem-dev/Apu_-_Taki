-- ============================================================================
-- sql/esquema_laboratorio_apu.sql
-- Esquema SQLite de la base de trabajo del laboratorio APU (laboratorio_apu.db)
-- Proyecto: PONTEM — Laboratorio de Análisis de Precios Unitarios (PU_LAB)
-- Versión: 2.3.0 | Fecha: 21/12/2026
-- ============================================================================

PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- Las tablas técnicas (rendimiento_referencia, consumo_perfil_acero, etc.)
-- ya viven en costos_canonico.db v1.8. Aquí solo las 4 tablas operativas
-- del ciclo de vida del laboratorio.
-- ----------------------------------------------------------------------------

-- 1. Borradores generados por Apu.
CREATE TABLE IF NOT EXISTS apu_borrador (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    borrador_codigo TEXT UNIQUE,            -- Ej. BR-PRE-0023
    clave_concepto TEXT,                    -- Referencia lógica a conceptos.clave en canonico_lab.db
    sesion_id TEXT NOT NULL,
    proveedor_llm TEXT NOT NULL             -- 'deepseek' | 'gemini' | 'openai'
        CHECK (proveedor_llm IN ('deepseek', 'gemini', 'openai')),
    modelo_llm TEXT NOT NULL,
    concepto TEXT NOT NULL,
    unidad TEXT NOT NULL,
    alcance TEXT NOT NULL
        CHECK (alcance IN ('suministro', 'suministro_colocacion', 'ambiguo')),
    base_similar_id TEXT,
    rendimiento_ref_valor REAL,
    rendimiento_ref_unidad TEXT,
    confianza_global REAL NOT NULL
        CHECK (confianza_global >= 0.0 AND confianza_global <= 1.0),
    estado TEXT NOT NULL DEFAULT 'borrador_ia'
        CHECK (estado IN ('borrador_ia', 'en_revision', 'aprobado', 'rechazado', 'promovido')),
    payload_json TEXT NOT NULL,
    archivo_espejo TEXT,                    -- Ej. data/borradores/BR-PRE-0023.json
    creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    actualizado_en TEXT,
    revisado_por TEXT,
    aprobado_en TEXT,
    aprobado_por TEXT,
    promovido_en TEXT,
    promovido_apu_id TEXT                   -- ID asignado en costos_canonico.db tras promoción
);

CREATE INDEX IF NOT EXISTS idx_borrador_sesion ON apu_borrador (sesion_id);
CREATE INDEX IF NOT EXISTS idx_borrador_concepto ON apu_borrador (clave_concepto, estado);

-- ----------------------------------------------------------------------------
-- 2. Cola de insumos pendientes (propuestos por Apu, pendiente de cotización/asignación)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS insumo_pendiente (
    id_temporal TEXT PRIMARY KEY,
    sesion_id TEXT NOT NULL,
    borrador_id INTEGER REFERENCES apu_borrador(id) ON DELETE SET NULL,
    tipo TEXT NOT NULL
        CHECK (tipo IN ('material', 'mano_obra', 'equipo', 'herramienta', 'auxiliar')),
    descripcion TEXT NOT NULL,
    unidad TEXT NOT NULL,
    justificacion TEXT,
    clave_oficial_asignada TEXT,
    estado TEXT NOT NULL DEFAULT 'pendiente'
        CHECK (estado IN ('pendiente', 'aprobado', 'fusionado', 'descartado')),
    creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    actualizado_en TEXT
);

CREATE INDEX IF NOT EXISTS idx_insumo_sesion ON insumo_pendiente (sesion_id, estado);

-- ----------------------------------------------------------------------------
-- 3. Bitácora de herramientas y guardrails (trazabilidad de llamadas LLM)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS llm_bitacora (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sesion_id TEXT NOT NULL,
    borrador_id INTEGER REFERENCES apu_borrador(id) ON DELETE CASCADE,
    paso INTEGER NOT NULL,
    evento TEXT NOT NULL
        CHECK (evento IN (
            'tool_call',
            'tool_result',
            'guardrail_warn',
            'guardrail_block',
            'llm_response',
            'promotion',
            'pre_flight',
            'review'
        )),
    nombre_tool TEXT,
    args_json TEXT,
    resultado_json TEXT,
    prompt_enviado TEXT,                    -- A-01: prompt exacto enviado al LLM (auditoría)
    respuesta_cruda TEXT,                   -- A-01: respuesta cruda del LLM
    creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_bitacora_sesion ON llm_bitacora (sesion_id, paso);

-- ----------------------------------------------------------------------------
-- 3b. Bitácora de eventos humanos (A-02): aprobación, rechazo, promoción,
--     revisión, importación Excel, generación.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS evento_bitacora (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sesion_id TEXT,
    borrador_id INTEGER REFERENCES apu_borrador(id) ON DELETE CASCADE,
    borrador_codigo TEXT,
    evento TEXT NOT NULL
        CHECK (evento IN (
            'generacion',
            'revision',
            'aprobacion',
            'rechazo',
            'promocion',
            'importacion',
            'otro'
        )),
    actor TEXT,
    detalle_json TEXT,
    creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_evento_borrador ON evento_bitacora (borrador_id);
CREATE INDEX IF NOT EXISTS idx_evento_fecha ON evento_bitacora (creado_en);

-- ----------------------------------------------------------------------------
-- 4. Registro de correcciones humanas (deltas IA vs humano)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS apu_correccion (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    borrador_id INTEGER NOT NULL REFERENCES apu_borrador(id) ON DELETE CASCADE,
    campo_o_componente TEXT NOT NULL,
    valor_ia_json TEXT,
    valor_humano_json TEXT,
    tipo_delta TEXT NOT NULL
        CHECK (tipo_delta IN (
            'cambio_cantidad',
            'cambio_rendimiento',
            'cambio_desperdicio',
            'cambio_clave',
            'cambio_unidad',
            'cambio_tipo',
            'nuevo_componente',
            'rechazo_componente',
            'cambio_alcance',
            'ok',
            'otro'
        )),
    comentario TEXT,
    revisado_por TEXT,
    creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    actualizado_en TEXT
);

CREATE INDEX IF NOT EXISTS idx_correccion_borrador ON apu_correccion (borrador_id);

-- ----------------------------------------------------------------------------
-- Fin del esquema
-- ----------------------------------------------------------------------------
