-- ============================================================================
-- sql/esquema_laboratorio_apu.sql
-- Esquema SQLite de la base de trabajo del laboratorio APU (laboratorio_apu.db)
-- Proyecto: PONTEM — Laboratorio de Análisis de Precios Unitarios (PU_LAB)
-- Versión: 2.1.0 | Fecha: 20/12/2026
-- ============================================================================

PRAGMA foreign_keys = ON;

-- ----------------------------------------------------------------------------
-- 1. Referencias generales de rendimientos (tablas técnicas del laboratorio)
-- Origen principal: 500015088-Tablas-de-rendimiento.pdf
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS rendimiento_referencia (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fuente_doc TEXT NOT NULL,
    pagina INTEGER,
    partida TEXT,
    concepto_raw TEXT NOT NULL,
    concepto_norm TEXT NOT NULL,
    unidad_salida TEXT NOT NULL,
    rendimiento_valor REAL
        CHECK (rendimiento_valor IS NULL OR rendimiento_valor > 0),
    unidad_tiempo TEXT,
    rendimiento_indirecto REAL,
    cuadrilla_raw TEXT,
    cuadrilla_clave_fk TEXT,
    calidad_dato TEXT NOT NULL DEFAULT 'revisar'
        CHECK (calidad_dato IN ('ok', 'errata_corregida', 'ambiguo', 'revisar')),
    nota_ingesta TEXT,
    CHECK (rendimiento_valor IS NULL OR unidad_tiempo IS NOT NULL)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_rend_ref_registro
ON rendimiento_referencia (
    fuente_doc,
    COALESCE(pagina, -1),
    concepto_raw,
    COALESCE(cuadrilla_raw, '')
);

CREATE INDEX IF NOT EXISTS idx_rend_ref_norm
ON rendimiento_referencia (concepto_norm, unidad_salida);

-- ----------------------------------------------------------------------------
-- 2. Consumos paramétricos de perfiles de acero
-- Origen principal: 498246247-CONSUMOS-OXIGENO-ACETILENO-PERFILES-ESTRUCTURALES1.pdf
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS consumo_perfil_acero (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fuente_doc TEXT NOT NULL,
    pagina INTEGER,
    familia_perfil TEXT NOT NULL
        CHECK (familia_perfil IN ('ANGULO', 'CANAL', 'IE', 'IR')),
    perfil_raw TEXT NOT NULL,
    perfil_norm TEXT NOT NULL,
    peso_kg_ml REAL,
    tw_in REAL,
    tp_in REAL,
    proceso TEXT NOT NULL
        CHECK (proceso IN ('OXICORTE', 'SOLDADURA')),
    longitud_in REAL,
    unidad_base TEXT,
    oxigeno_m3 REAL,
    acetileno_kg REAL,
    electrodo_6010_1_8_kg REAL,
    electrodo_7018_5_32_kg REAL,
    tiempo_min REAL,
    nota_ingesta TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_consumo_perfil_registro
ON consumo_perfil_acero (
    fuente_doc,
    COALESCE(pagina, -1),
    familia_perfil,
    perfil_raw,
    proceso,
    COALESCE(longitud_in, -1.0)
);

CREATE INDEX IF NOT EXISTS idx_perfil_norm
ON consumo_perfil_acero (familia_perfil, perfil_norm, proceso);

-- ----------------------------------------------------------------------------
-- 3. Borradores generados por Apu (fuente de verdad operativa del laboratorio)
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS apu_borrador (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    borrador_codigo TEXT UNIQUE,            -- Ej. BR-PRE-0023
    clave_concepto TEXT,                    -- Referencia lógica a conceptos.clave en canonico_lab.db
    sesion_id TEXT NOT NULL,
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
-- 4. Cola de insumos pendientes (propuestos por Apu, pendiente de cotización/asignación)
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
-- 5. Bitácora de herramientas y guardrails (trazabilidad de llamadas LLM)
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
            'promotion'
        )),
    nombre_tool TEXT,
    args_json TEXT,
    resultado_json TEXT,
    creado_en TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_bitacora_sesion ON llm_bitacora (sesion_id, paso);

-- ----------------------------------------------------------------------------
-- 6. Registro de correcciones humanas (deltas IA vs humano)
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
