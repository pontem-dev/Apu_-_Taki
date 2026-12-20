# PONTEM — ESPECIFICACIÓN FUNCIONAL Y TÉCNICA
## Laboratorio APU | Agente Apu

**Nombre del documento:** Especificación funcional y técnica de Apu  
**Proyecto:** PONTEM — Laboratorio de Análisis de Precios Unitarios (`PU_LAB` + `costeo`)  
**Fecha de creación:** 20/12/2026  
**Versión actual:** 2.2.0  
**Fecha de versión:** 20/12/2026  
**Estado:** Especificación consolidada y alineada con el esquema canónico v1.8 para implementación  
**Tipo:** Especificación funcional, arquitectura, contratos, datos, interfaz TUI/CLI estilo OpenCode, configuración de proveedores LLM vía `.env` y plan de transición.

---

## HISTORIAL DE CAMBIOS

| Versión | Fecha | Descripción |
| --- | --- | --- |
| 1.0.0 | 20/12/2026 | Consolidación del prompt original y su evolución. Integración de arquitectura, esquema de salida, tablas técnicas, herramientas, hooks, guardrails, CLI y flujo de revisión. |
| 1.1.0 | 20/12/2026 | Estandarización de tipos, rendimientos, trazabilidad, índices únicos, auditoría, herramientas porcentuales y presupuesto de ejecución. |
| 1.2.0 | 20/12/2026 | Corrección de consistencia entre JSON, SQLite y validadores. Incorporación efectiva de `unidad_tiempo` y `es_porcentual`; corrección de auditoría de `apu_correccion`; reglas dimensionales; trazabilidad verificable; separación de aprobación, promoción y cálculo económico. |
| 2.0.0 | 20/12/2026 | Integración formal con la estructura real de `C:\Pontem_dev\PU_LAB\` y el esquema canónico (`canonico_lab.db` / `costos_canonico.db`). Incorporación de la sección de cambios requeridos sobre lo existente, soporte de `modo_cantidad` y `factor_desperdicio`, eliminación de `costo_referencia` en `prompt_apu.md`, y unificación de archivos JSON con SQLite. |
| 2.1.0 | 20/12/2026 | Reemplazo definitivo de Streamlit (`app_chat_apu.py`) por un CLI/TUI interactivo estilo OpenCode (`src/apu_cli.py`). Comandos slash, subcomandos para lotes y modo `/tako` integrado en terminal. |
| **2.2.0** | **20/12/2026** | **Alineación total con el esquema canónico v1.8 (`MODELO_DATOS_COSTOS_SQL.md`) y configuración de LLM por `.env`.** (1) Eliminación de tablas técnicas duplicadas en `laboratorio_apu.db`, dejándola con 4 tablas operativas; (2) Actualización de herramientas para leer `conceptos_fts`, `v_rendimientos`, `v_rendimientos_concepto`, `v_recetas_resumen`, `v_receta_componentes`, `rendimientos_referencia`, `elementos_pesos` y `consumos_corte_soldadura` mediante `pontem_costos.consultas_sql`; (3) Incorporación de soporte explícito para **Gemini** y **DeepSeek** cargando API keys exclusivamente desde archivo `.env` local (`python-dotenv`), sin depender de variables del sistema; (4) Eliminación total de referencias a Streamlit; (5) Actualización de reglas de triggers v1.8, `precio_unitario_publicado` y prohibición de `override` por LLM. |

---

## 1. OBJETIVO Y DEFINICIÓN DEL SISTEMA

### 1.1 Objetivo

Apu es un agente especializado en Análisis de Precios Unitarios (APU) y costos de construcción en México, perteneciente al laboratorio PONTEM (`C:\Pontem_dev\PU_LAB\`).
Su función es generar borradores estructurados de matrices de precios unitarios nuevos cuando:

* Un concepto activo del catálogo no tiene correspondencia adecuada o carece de APU (20,726 conceptos activos, de los cuales 13,703 no tienen APU en `data/exports/conceptos_sin_apu.csv`).


* Existe un APU análogo en `data/exports/apus_similares.csv` (6,561 APUs en 406 grupos de similitud) o en la BD canónica v1.8 que puede adaptarse.


* Existe una receta o rendimiento de referencia en las tablas externas del canónico v1.8 (`recetas_referencia`, `rendimientos_referencia`, `elementos_pesos`, `consumos_corte_soldadura`).



El resultado debe contener componentes, cantidades, rendimientos, desperdicios, supuestos, referencias y niveles de confianza suficientes para que un ingeniero revise y apruebe la propuesta. Apu no autoriza precios ni modifica directamente el catálogo oficial.

### 1.2 Principio fundamental

**Apu propone estructuras técnicas. Python valida. El ingeniero autoriza.**
La generación de un APU y su incorporación a la base canónica son procesos independientes. Un borrador generado por inteligencia artificial nunca se considera automáticamente un APU aprobado.

### 1.3 Alcance funcional

Apu debe poder:

1. Recibir conceptos individuales desde el CLI/TUI interactivo o por comandos directos.
2. Procesar lotes de conceptos desde Excel o desde `conceptos_sin_apu.csv`.


3. Consultar conceptos (vía FTS5 `conceptos_fts`), APUs, insumos, cuadrillas, equipos, recetas, pesos y rendimientos en solo lectura (`pontem_costos.consultas_sql` sobre `canonico_lab.db` / `costos_canonico.db` v1.8).


4. Identificar el APU análogo más cercano (`apus_similares.csv` / `v_rendimientos_concepto`).


5. Construir matrices nuevas compatibles con `apu_lineas` y los triggers del esquema v1.8.


6. Proponer insumos faltantes en `insumo_pendiente`.
7. Mostrar y registrar todas las operaciones de herramientas en vivo en la terminal y en `llm_bitacora`.
8. Validar la estructura generada mediante guardrails deterministas en Python.
9. Exportar e importar borradores en Excel y mantener sincronía con `data/borradores/BR-<codigo>.json`.


10. Registrar diferencias entre propuesta de IA y corrección humana en `apu_correccion` y `data/feedback/FB-<borrador_id>.json`.


11. Promover matrices únicamente después de aprobación explícita hacia `costos_canonico.db` (vía `scripts/promocionar_apu.py` / `sql/promocion_apu.sql`).



### 1.4 Fuera del alcance

Apu no debe:

* Calcular precios unitarios ni importes.
* Introducir campos económicos (`costo_referencia`, `precio`, `costo_directo`, `indirectos`, `utilidad`, `pu`, `override`) en sus respuestas.
* Modificar directamente `costos_canonico.db` ni `canonico_lab.db`.


* Usar o depender de Streamlit (descartado definitivamente).
* Leer API keys desde variables globales del sistema operativo (solo desde `.env` local).
* Aprobar sus propias propuestas.
* Crear claves oficiales.
* Sustituir el criterio técnico del ingeniero.
* Inventar componentes para completar matrices.
* Convertir recetas o referencias técnicas en tarifas oficiales.
* Ejecutar operaciones financieras dentro del LLM.

Los cálculos económicos corresponden exclusivamente a las vistas deterministas del sistema de costos (`v_apu_costo_expandido`, `v_apu_linea_costo`, `v_apu_subtotales`, `v_apu_resumen`, `v_concepto_pu`, `v_concepto_publicado`).

---

## 2. ARQUITECTURA GENERAL

### 2.1 Separación de bases de datos (Tres niveles)

**A. `C:\Pontem_dev\costeo\costos_canonico.db` (Producción — Esquema v1.8 — Solo destino de promoción)**
Fuente de verdad oficial del sistema de costos (SQLite 3.49+, moneda MXN, región CHIHUAHUA, IVA no incluido). Contiene 22 tablas de negocio y control, 5 tablas FTS5, 39 vistas y 15 triggers. Solo recibe escrituras mediante el script controlado de promoción tras aprobación humana.

**B. `C:\Pontem_dev\PU_LAB\canonico_lab.db` (Clon aislado v1.8 — Solo lectura)**
Clon actualizado de `costos_canonico.db` v1.8 para pruebas y operación de `PU_LAB`. Se consulta exclusivamente mediante la API de solo lectura `pontem_costos.consultas_sql` (`mode=ro` + `PRAGMA query_only=ON`), incluyendo:

* **Núcleo:** `conceptos`, `conceptos_fts`, `concepto_alias`, `apus`, `apu_lineas`, `insumos`, `insumo_alias`, `insumo_precios`, `categorias_mo`, `cuadrillas`, `cuadrilla_integrantes`, `equipos`, `equipo_consumos`, `equipo_operaciones`, `canceleria_items`.
* **Referencias externas ya normalizadas en v1.8:** `fuentes_procesadas` (47), `rendimientos_referencia` (2,052), `recetas_referencia` (1,356), `receta_componentes` (1,876), `elementos_pesos` (1,659) y `consumos_corte_soldadura` (157).
* **Vistas clave para Apu:** `v_concepto_publicado`, `v_concepto_pu`, `v_conceptos_sin_apu`, `v_apu_resumen`, `v_apu_linea_costo`, `v_rendimientos`, `v_rendimientos_concepto`, `v_recetas_resumen`, `v_receta_componentes`, `v_cuadrilla_detalle`, `v_equipo_costo_hora`, `v_insumos_canonicos`, `v_insumo_alias`.



**C. `C:\Pontem_dev\PU_LAB\laboratorio_apu.db` (Base operativa del laboratorio — Escritura controlada)**
Al no duplicar tablas técnicas (que ya viven en el canónico v1.8), queda dedicada exclusivamente al ciclo de vida del laboratorio con **4 tablas**:

* `apu_borrador`
* `insumo_pendiente`
* `llm_bitacora`
* `apu_correccion`

### 2.2 Configuración de proveedores LLM vía `.env` (Gemini / DeepSeek)

Toda credencial y parámetro de conexión del modelo se carga **únicamente** desde el archivo `C:\Pontem_dev\PU_LAB\.env` usando `python-dotenv` con `override=True` y sin leer variables de entorno globales del sistema operativo (`dotenv_values(".env")`).

**Archivo `.env.example` (versionado en Git; `.env` real siempre en `.gitignore`):**

```env
# Proveedor activo: gemini | deepseek
APU_LLM_PROVIDER=gemini

# Configuración Gemini (Google AI Studio / API compatible)
GEMINI_API_KEY=tu_api_key_de_gemini
GEMINI_MODEL=gemini-2.5-flash

# Configuración DeepSeek (API compatible con OpenAI)
DEEPSEEK_API_KEY=tu_api_key_de_deepseek
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat

# Parámetros de ejecución
APU_LLM_TEMPERATURE=0.1
APU_LLM_TIMEOUT_SEC=60

```

**Reglas del cliente LLM (`src/llm_client.py`):**

1. Carga el diccionario directamente con `dotenv_values(ruta_env)` (no usa `os.environ` del sistema).
2. Si el archivo `.env` no existe o falta la clave del proveedor seleccionado (`GEMINI_API_KEY` o `DEEPSEEK_API_KEY`), aborta en *pre-flight* con un mensaje claro indicando qué clave falta en `.env`.
3. Permite cambiar de proveedor por sesión sin tocar el código ni el sistema operativo: `--provider gemini` o `--provider deepseek` en el CLI, o `/modelo deepseek` en el TUI.
4. Nunca imprime, registra en `llm_bitacora` ni guarda en JSON ninguna API key.

### 2.3 Estructura de directorios unificada (`C:\Pontem_dev\PU_LAB\`)

```text
C:\Pontem_dev\PU_LAB\
├── .env                             # Claves locales (NO versionar en Git)
├── .env.example                     # Plantilla de configuración Gemini / DeepSeek
├── .gitignore                       # Incluye .env, *.db-wal, *.db-shm
├── README.md
├── canonico_lab.db                  # Clon solo lectura del canónico v1.8
├── laboratorio_apu.db               # BD operativa del laboratorio (4 tablas)
├── inspeccionar_bd.py               # Inspección de conteos y esquemas
├── setup_lab.py                     # Clonación v1.8 y generación de CSVs de arranque
│
├── data/
│   ├── borradores/                  # Espejo JSON exportado/editable (BR-<clave>.json)
│   ├── feedback/                    # Espejo JSON de feedback humano (FB-<borrador_id>.json)
│   └── exports/
│       ├── conceptos_sin_apu.csv    # Cola de trabajo (13,703 conceptos)
│       └── apus_similares.csv       # Patrones de referencia (6,561 APUs)
│
├── docs/
│   ├── prompt_apu.md                # System prompt normativo de Apu (v2.2.0)
│   ├── prompt_tako.md               # System prompt de Tako (Takeoffs, modo /tako en CLI)
│   └── estructura_actual.md         # Inventario técnico actualizado a v1.8
│
├── src/                             # Núcleo del motor Apu (arquitectura v2.2.0)
│   ├── llm_client.py                # Adaptador Gemini / DeepSeek leyendo exclusivamente .env
│   ├── apu_models.py                # Modelos Pydantic y contratos JSON
│   ├── apu_repository.py            # Acceso a laboratorio_apu.db + API pontem_costos.consultas_sql
│   ├── apu_tools.py                 # buscar_insumo, proponer_insumo_nuevo, consultar_referencia_tecnica
│   ├── apu_guardrails.py            # Validaciones deterministas (triggers v1.8, dimensiones, anti-outliers, finanzas)
│   ├── apu_hooks.py                 # Pre-flight, before/after-tool, post-LLM, review, promotion
│   ├── apu_builder.py               # Orquestador del agente Apu
│   ├── apu_excel.py                 # Exportación, importación y detección de deltas XLSX
│   ├── apu_cli.py                   # Interfaz TUI/CLI estilo OpenCode (Rich / Textual / prompt_toolkit)
│   └── llm_3.py                     # Búsqueda y correspondencia estricta con catálogo (FTS5)
│
├── scripts/                         # Wrappers CLI existentes (delegan en src/)
│   ├── crear_borrador.py
│   ├── validar_apu.py
│   ├── generar_borrador_con_ia.py
│   └── promocionar_apu.py
│
└── sql/
    ├── esquema_laboratorio_apu.sql  # Esquema v2.2.0 (4 tablas) de laboratorio_apu.db
    └── promocion_apu.sql            # Transacción controlada de promoción a costos_canonico.db v1.8

```

### 2.4 Flujo general

1. CLI/TUI (`src/apu_cli.py`) carga credenciales desde `.env` y recibe el concepto o archivo Excel/CSV.
2. Pre-flight valida entrada, unidad, alcance y presencia de la API key del proveedor activo (`gemini` o `deepseek`).
3. Se consulta `canonico_lab.db` v1.8 vía `pontem_costos.consultas_sql` (`mode=ro`, `query_only=ON`) usando `conceptos_fts`, `v_rendimientos_concepto`, `v_recetas_resumen` y `v_receta_componentes`.


4. Se recuperan correcciones previas de `laboratorio_apu.db` (`apu_correccion`).
5. Apu analiza la información y llama herramientas, mostrando el *stream* en vivo en terminal.
6. Apu devuelve el JSON estricto.
7. Python (`src/apu_guardrails.py`) valida el JSON, dimensiones, claves, temporales, reglas de triggers v1.8, referencias y ausencia de precios/`override`.
8. Se persiste el borrador en `laboratorio_apu.db` (`apu_borrador`) y se genera su espejo en `data/borradores/BR-<codigo>.json`.
9. El ingeniero revisa en la vista de matriz/*diffs* del CLI o exporta a Excel (`src/apu_excel.py`).
10. Las correcciones se importan, se registran deltas en `apu_correccion` y se guarda espejo en `data/feedback/FB-<borrador_id>.json`.
11. La aprobación humana cambia el estado a `aprobado`.
12. `scripts/promocionar_apu.py` valida precondiciones (incluyendo alerta si existe `precio_unitario_publicado`) y ejecuta la promoción transaccional hacia `costos_canonico.db` v1.8 (marcando el borrador como `promovido`).

---

## 3. MODELO TÉCNICO DE COMPONENTES

### 3.1 Compatibilidad con `apu_lineas` y triggers del esquema canónico v1.8

Todas las cantidades y rendimientos se expresan respecto a **una unidad del concepto analizado** y cumplen las reglas de integridad de los 15 triggers de v1.8:

* **Regla de `salario` (trigger en `apu_lineas`):** Prohibido usar un insumo de tipo `salario` directamente en una línea de APU; la mano de obra debe referenciar una **cuadrilla** (`cuadrillas.insumo_id` de tipo `mano_obra`).


* **Regla de `auxiliar` (trigger en `apus`):** Un APU auxiliar solo puede ligarse a un `insumo_id` de tipo `auxiliar`.


* **Regla de `equipo` (trigger en `equipos`):** Un equipo se referencia por `equipos.insumo_id` de tipo `equipo`.


* **Prohibición de `override`:** El LLM nunca propone precios *override* en líneas de APU.



**Materiales y auxiliares:**

* `modo_cantidad = "cantidad"`, `cantidad > 0`, `factor_desperdicio >= 0.0` (decimal, ej. `0.05` = 5%), `rendimiento = null`, `es_porcentual = false`.



**Mano de obra y equipo:**

* `modo_cantidad = "rendimiento"`, `rendimiento > 0` (unidades de concepto por unidad de recurso), `cantidad = null`, `factor_desperdicio = 0.0`, `unidad_tiempo` compatible con `unidad` (`jor`, `hr`). Cantidad calculada por el motor determinista: `1 / rendimiento`.



**Herramienta porcentual:**

* `tipo = "herramienta"`, `modo_cantidad = "cantidad"`, `es_porcentual = true`, `0.0 < cantidad <= 1.0`, `rendimiento = null`, `factor_desperdicio = 0.0`, `unidad` normalizada (`%mo` o `%eq`), `nota` explicando la base de cálculo.

### 3.2 Jerarquía de evidencia (v2.2.0)

1. APUs aprobados y claves oficiales en `canonico_lab.db` v1.8 (`v_apu_linea_costo`, `v_rendimientos_concepto`).


2. APUs análogos (`apus_similares.csv` / búsqueda FTS5 en `conceptos_fts`).


3. Recetas de referencia (`v_recetas_resumen` / `v_receta_componentes`), rendimientos tabulados (`rendimientos_referencia`), pesos (`elementos_pesos`) y consumos de corte/soldadura (`consumos_corte_soldadura`) en `canonico_lab.db` v1.8.


4. Correcciones humanas anteriores (`apu_correccion` / `data/feedback/`).
5. Criterio técnico general de construcción en México (`confianza_global < 0.5`).

---

## 4. ESTRUCTURA SQLITE (`laboratorio_apu.db` — Esquema v2.2.0)

Al residir las tablas de referencia externas dentro de `costos_canonico.db` v1.8, `laboratorio_apu.db` contiene exclusivamente las **4 tablas operativas** del laboratorio:

```sql
-- [PROTOCOL ACTIVE: No string simplification / Version history maintained]
-- Nombre del código: Esquema SQLite del laboratorio APU
-- Archivo: sql/esquema_laboratorio_apu.sql
-- Fecha de creación: 20/12/2026
-- Versión actual: 2.2.0
-- Fecha de versión: 20/12/2026
--
-- Historial de cambios:
-- 1.0.0 a 2.1.0 - Esquema con tablas técnicas locales y tablas operativas.
-- 2.2.0 - Eliminación de rendimiento_referencia y consumo_perfil_acero por existir
--         normalizadas en costos_canonico.db v1.8. Se conservan las 4 tablas operativas.

PRAGMA foreign_keys = ON;

-- 1. Borradores generados por Apu.
CREATE TABLE IF NOT EXISTS apu_borrador (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    borrador_codigo TEXT UNIQUE,            -- Ej. BR-PRE-0023
    clave_concepto TEXT,                    -- Referencia lógica a conceptos.clave en v1.8
    sesion_id TEXT NOT NULL,
    proveedor_llm TEXT NOT NULL             -- 'gemini' | 'deepseek'
        CHECK (proveedor_llm IN ('gemini', 'deepseek')),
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

-- 2. Cola de insumos pendientes.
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

-- 3. Bitácora de herramientas y validaciones.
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

-- 4. Registro de correcciones humanas.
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

-- Índices de consulta.
CREATE INDEX IF NOT EXISTS idx_borrador_sesion ON apu_borrador (sesion_id);
CREATE INDEX IF NOT EXISTS idx_borrador_concepto ON apu_borrador (clave_concepto, estado);
CREATE INDEX IF NOT EXISTS idx_bitacora_sesion ON llm_bitacora (sesion_id, paso);
CREATE INDEX IF NOT EXISTS idx_insumo_sesion ON insumo_pendiente (sesion_id, estado);
CREATE INDEX IF NOT EXISTS idx_correccion_borrador ON apu_correccion (borrador_id);

```

---

## 5. CONTRATO JSON DE SALIDA (v2.2.0)

```json
{
  "especialista": "Apu",
  "rol": "APU",
  "concepto": "Muro de block hueco 15x20x40 cm",
  "clave_concepto": "PRE-0023",
  "unidad": "m2",
  "alcance": "suministro_colocacion",
  "base_similar_id": "324",
  "referencias_usadas": [
    "apu:324",
    "receta:463",
    "rendimiento:118"
  ],
  "rendimiento_referencia": {
    "valor": 8.0,
    "unidad": "m2/jor"
  },
  "componentes": [
    {
      "tipo": "material",
      "clave": "32",
      "id_temporal": null,
      "descripcion": "Cemento gris",
      "unidad": "kg",
      "unidad_tiempo": null,
      "modo_cantidad": "cantidad",
      "cantidad": 9.5,
      "rendimiento": null,
      "factor_desperdicio": 0.03,
      "es_porcentual": false,
      "es_estimado": false,
      "requiere_revision": false,
      "confianza": 0.85,
      "fuente_componente": "receta:463",
      "nota": "Cantidad base tomada de receta_id 463; desperdicio 3%"
    },
    {
      "tipo": "mano_obra",
      "clave": "C-12",
      "id_temporal": null,
      "descripcion": "Cuadrilla albañil + peón",
      "unidad": "jor",
      "unidad_tiempo": "jor",
      "modo_cantidad": "rendimiento",
      "cantidad": null,
      "rendimiento": 8.0,
      "factor_desperdicio": 0.0,
      "es_porcentual": false,
      "es_estimado": true,
      "requiere_revision": true,
      "confianza": 0.65,
      "fuente_componente": "rendimiento:118",
      "nota": "Referencia de rendimientos_referencia sujeta a ajuste por altura"
    },
    {
      "tipo": "herramienta",
      "clave": "HM-01",
      "id_temporal": null,
      "descripcion": "Herramienta menor",
      "unidad": "%mo",
      "unidad_tiempo": null,
      "modo_cantidad": "cantidad",
      "cantidad": 0.03,
      "rendimiento": null,
      "factor_desperdicio": 0.0,
      "es_porcentual": true,
      "es_estimado": false,
      "requiere_revision": false,
      "confianza": 0.9,
      "fuente_componente": "apu:324",
      "nota": "Factor 3% sobre mano de obra según regla del sistema"
    }
  ],
  "supuestos": [
    "Desperdicio de cemento del 3% aplicado en factor_desperdicio",
    "Mortero 1:4 según receta 463"
  ],
  "alertas": [
    "Alcance de andamios no especificado"
  ],
  "confianza_global": 0.65
}

```

*Nota:* Todo valor en `fuente_componente` usa prefijos verificables (`apu:<id>`, `receta:<receta_id>`, `rendimiento:<rendimiento_id>`, `peso:<id>`, `corte:<id>`) y debe figurar en `referencias_usadas`.

---

## 6. CONTRATO DE HERRAMIENTAS

### 6.1 `buscar_insumo` (Lectura en `canonico_lab.db` v1.8 vía `pontem_costos.consultas_sql`)

```json
{
  "name": "buscar_insumo",
  "description": "Busca insumos, cuadrillas o equipos en el catálogo oficial v1.8 (excluye tipo salario para líneas directas).",
  "parameters": {
    "type": "object",
    "properties": {
      "texto": { "type": "string", "minLength": 2 },
      "unidad_opcional": { "type": ["string", "null"] },
      "tipo_opcional": {
        "type": ["string", "null"],
        "enum": ["material", "mano_obra", "equipo", "herramienta", "auxiliar", null]
      }
    },
    "required": ["texto"],
    "additionalProperties": false
  }
}

```

### 6.2 `proponer_insumo_nuevo` (Escritura controlada en `laboratorio_apu.db` / `insumo_pendiente`)

```json
{
  "name": "proponer_insumo_nuevo",
  "description": "Registra un insumo faltante en la cola pendiente del laboratorio y devuelve id_temporal.",
  "parameters": {
    "type": "object",
    "properties": {
      "descripcion": { "type": "string", "minLength": 4 },
      "unidad": { "type": "string", "minLength": 1 },
      "tipo": {
        "type": "string",
        "enum": ["material", "mano_obra", "equipo", "herramienta", "auxiliar"]
      },
      "justificacion": { "type": "string" }
    },
    "required": ["descripcion", "unidad", "tipo"],
    "additionalProperties": false
  }
}

```

### 6.3 `consultar_referencia_tecnica` (Lectura en `canonico_lab.db` v1.8 — `fuentes_procesadas`)

```json
{
  "name": "consultar_referencia_tecnica",
  "description": "Consulta rendimientos, recetas, pesos o consumos de corte/soldadura en la BD canónica v1.8.",
  "parameters": {
    "type": "object",
    "properties": {
      "tabla": {
        "type": "string",
        "enum": [
          "rendimientos_referencia",
          "v_recetas_resumen",
          "v_receta_componentes",
          "elementos_pesos",
          "consumos_corte_soldadura"
        ]
      },
      "consulta": { "type": "string", "minLength": 2 },
      "receta_id": { "type": ["integer", "null"] }
    },
    "required": ["tabla", "consulta"],
    "additionalProperties": false
  }
}

```

---

## 7. SYSTEM PROMPT DE APU (`docs/prompt_apu.md` v2.2.0)

```text
# ROL
Eres Apu, especialista en Análisis de Precios Unitarios (APU) y costos de construcción en México dentro del laboratorio PONTEM.
Construyes borradores estructurados de matrices de precios unitarios nuevos cuando un concepto no tiene un APU vigente o requiere adaptación.
Un ingeniero revisará tu propuesta antes de promoverla al catálogo canónico.

# REGLAS DE CONSTRUCCIÓN
1. Construye el APU referido a una unidad del concepto.
2. Selecciona el APU análogo más cercano cuando exista.
3. Explica en la nota de cada componente las adaptaciones realizadas.
4. Utiliza exclusivamente claves proporcionadas por el contexto o devueltas por buscar_insumo.
5. Nunca uses un insumo de tipo "salario" directamente; la mano de obra debe usar una cuadrilla.
6. Antes de proponer un insumo nuevo, ejecuta buscar_insumo. Si no existe equivalente, usa proponer_insumo_nuevo, deja clave=null y registra el id_temporal devuelto.
7. Nunca inventes claves ni identificadores temporales.

# CANTIDADES, DESPERDICIOS Y RENDIMIENTOS
8. Materiales y auxiliares: modo_cantidad="cantidad", cantidad > 0, rendimiento=null, factor_desperdicio >= 0.0 (decimal, ej. 0.05 para 5%).
9. Mano de obra y equipo: modo_cantidad="rendimiento", rendimiento > 0, cantidad=null, factor_desperdicio=0.0, unidad_tiempo compatible con unidad.
10. Herramienta porcentual: modo_cantidad="cantidad", es_porcentual=true, 0.0 < cantidad <= 1.0, rendimiento=null, unidad="%mo" o "%eq". Explica la base en nota.
11. Para todos los demás componentes, es_porcentual=false.
12. No confundas rendimiento de referencia con rendimiento propuesto.

# REFERENCIAS, CONFIANZA Y ALERTAS
13. Prioriza APUs aprobados y claves oficiales; luego recetas (v_recetas_resumen / v_receta_componentes), rendimientos_referencia, elementos_pesos y consumos_corte_soldadura.
14. Cita cada fuente con prefijo verificable (apu:<id>, receta:<id>, rendimiento:<id>, peso:<id>, corte:<id>) en referencias_usadas y fuente_componente.
15. Si usas tablas de referencia externa, marca es_estimado=true. Si hay ambigüedad o adaptación no demostrada, marca requiere_revision=true.
16. confianza y confianza_global entre 0.0 y 1.0; usa < 0.5 cuando la base sea débil.
17. Registra ambigüedades de alcance en alertas. No inventes componentes.

# PROHIBICIONES
18. Nunca incluyas precios, costos, costo_referencia, override, importes, costo directo, indirectos, utilidad ni precio unitario.
19. No modifiques el catálogo oficial ni apruebes tus propias propuestas.

# SALIDA
Responde únicamente con JSON válido que cumpla el contrato v2.2.0. Sin Markdown ni texto adicional.

```

---

## 8. RUNTIME, HOOKS Y GUARDRAILS

### 8.1 Presupuesto de herramientas

| Parámetro | Límite |
| --- | --- |
| Total de llamadas efectivas | 8 |
| Propuestas nuevas (`proponer_insumo_nuevo`) | 3 |
| Consultas técnicas (`consultar_referencia_tecnica`) | 3 |
| Búsquedas repetidas idénticas | 0 |
| Máximo de bloqueos consecutivos | 2 |

### 8.2 Hooks del ciclo de vida

* **Pre-flight hook:** Carga `.env` (`dotenv_values`), valida API key de Gemini o DeepSeek, valida concepto/unidad/alcance, abre `canonico_lab.db` v1.8 vía `pontem_costos.consultas_sql` (`mode=ro`, `query_only=ON`), inicializa `sesion_id` y `llm_bitacora`.
* **Before-tool hook:** Valida esquema, presupuesto, no-repetición y que `buscar_insumo` preceda a `proponer_insumo_nuevo`.
* **After-tool hook:** Registra resultado real, actualiza `claves_autorizadas` y `temporales_sesion`.
* **Post-LLM hook:** Parsea JSON, ejecuta Pydantic (`extra='forbid'`), ejecuta guardrails dimensionales, de identificación, compatibilidad de triggers v1.8, anti-outliers y protección financiera.
* **Review hook:** Compara propuesta vs. revisión humana, registra deltas en `apu_correccion` y escribe espejo `data/feedback/FB-<borrador_id>.json`.
* **Promotion hook:** Verifica estado `aprobado`, cero pendientes sin resolver, claves oficiales asignadas a todos los componentes, aprobación humana explícita (`aprobado_por`), advierte si el concepto tiene `precio_unitario_publicado` activo, y ejecuta `sql/promocion_apu.sql` contra `costos_canonico.db` v1.8.



### 8.3 Guardrails deterministas en Python (`src/apu_guardrails.py`)

1. **Identificación:** `clave` e `id_temporal` mutuamente excluyentes; `clave` debe existir en `claves_autorizadas`; `id_temporal` en `temporales_sesion`.
2. **Compatibilidad triggers v1.8:** Bloquea insumos de tipo `salario` en líneas directas, verifica que `auxiliar` sea tipo `auxiliar` y `cuadrillas`/`equipos` coincidan con sus tipos en el canónico.


3. **Dimensional y `modo_cantidad`:** Consistencia estricta entre `tipo`, `modo_cantidad`, `cantidad`, `rendimiento`, `unidad_tiempo`, `factor_desperdicio >= 0.0` y `es_porcentual`.
4. **Confianza:** `0.0 <= confianza <= 1.0` y `0.0 <= confianza_global <= 1.0`.
5. **Anti-outliers:** Rango inicial `0.33x` a `3.0x` respecto a análogos dimensionalmente comparables; fuera de rango genera alerta, `requiere_revision = true` y tope de `confianza <= 0.45`.
6. **Protección financiera:** Rechazo estricto (`extra='forbid'` + lista negra) de `costo_referencia`, `override`, `precio`, `precio_unitario`, `costo`, `importe`, `costo_directo`, `indirectos`, `utilidad`, `total`.
7. **Integridad de referencias:** Todo `fuente_componente` no nulo debe figurar en `referencias_usadas`.

---

## 9. INTERFAZ CLI/TUI ESTILO OPENCODE (`src/apu_cli.py`)

La única interfaz operativa del laboratorio es el **CLI/TUI interactivo en terminal estilo OpenCode** (construido con `Rich` + `prompt_toolkit` o `Textual`). No existe dependencia alguna de Streamlit ni de servidores web.

### 9.1 Layout visual del modo interactivo (`apu`)

```text
┌─ PONTEM PU_LAB · Agente: Apu · LLM: gemini-2.5-flash [.env] ─────────┐
│ Contexto: PRE-0023 · Muro de block 15x20x40 (m2) · BD: v1.8 [RO]     │
├──────────────────────────────────────┬───────────────────────────────┤
│ STREAM DE EJECUCIÓN (EN VIVO)        │ ESTADO / GUARDRAILS           │
│                                      │                               │
│ > pre-flight: .env OK · APU #324 OK  │ Estado:      borrador_ia      │
│ ⚙ buscar_insumo("block 15x20x40")    │ Confianza:   0.65             │
│   └─ match: M-104 (pza)              │ Tools:       3 / 8            │
│ ⚙ consultar_ref("v_recetas_resumen") │ Pendientes:  0                │
│   └─ match: receta:463               │ Bloqueos:    0                │
│ ⚠ guardrail: altura sin especificar  │ Alertas:     1                │
│                                      │                               │
│ ✓ borrador guardado: BR-PRE-0023     │ [A]probar  [D]iff  [X]Excel   │
├──────────────────────────────────────┴───────────────────────────────┤
│ apu> /diff                                                           │
└──────────────────────────────────────────────────────────────────────┘

```

### 9.2 Comandos slash dentro de la sesión interactiva

| Comando | Acción |
| --- | --- |
| `/apu <clave_o_texto>` | Inicia generación de matriz para un concepto individual. |
| `/modelo <gemini|deepseek>` | Cambia el proveedor activo leyendo su key desde `.env`. |
| `/tako <instrucción>` | Cambia al modo **Tako** (takeoffs / cuantificación) usando `docs/prompt_tako.md` dentro de la misma terminal.

 |
| `/buscar <texto>` | Ejecuta búsqueda FTS5 / `buscar_insumo` contra `canonico_lab.db` v1.8 (solo lectura). |
| `/ref <tabla> <consulta>` | Consulta `rendimientos_referencia`, `v_recetas_resumen`, `elementos_pesos` o `consumos_corte_soldadura`. |
| `/matriz` | Renderiza la tabla formateada de componentes, cantidades, rendimientos, desperdicios y confianza. |
| `/diff` | Muestra la comparación línea por línea entre el borrador de IA y la revisión humana. |
| `/exportar [archivo.xlsx]` | Exporta el borrador actual a Excel para revisión externa. |
| `/importar <archivo.xlsx>` | Importa Excel revisado, calcula deltas y registra en `apu_correccion`. |
| `/aprobar` | Marca el borrador como `aprobado` solicitando confirmación explícita (`revisado_por` / `aprobado_por`). |
| `/promover` | Ejecuta el *promotion hook* y la transacción controlada hacia `costos_canonico.db` v1.8. |
| `/salir` | Cierra la sesión limpiamente. |

### 9.3 Subcomandos directos (no interactivos)

* `apu generar --concepto "<texto>" --unidad m2 --alcance suministro_colocacion --provider gemini`
* `apu lote --entrada data/exports/conceptos_sin_apu.csv --filtro sin_match,crear_apu --provider deepseek`
* `apu exportar --borrador BR-PRE-0023 --salida salida.xlsx`
* `apu importar --borrador BR-PRE-0023 --entrada revisado.xlsx`
* `apu validar --borrador BR-PRE-0023`
* `apu promover --borrador BR-PRE-0023 --aprobado-por "<ingeniero>"`

---

## 10. CRITERIOS DE ACEPTACIÓN

* **AP-01 a AP-19:** Pruebas funcionales base (análogos, búsqueda previa a propuesta, bloqueo de claves/temporales inventados, validación dimensional, confianza, anti-outliers `0.33x–3.0x`, bloqueo de precios, bloqueo de promoción con pendientes, correcciones, lotes).
* **AP-20 (Compatibilidad `apu_lineas` y triggers v1.8):** Todo borrador aprobado mapea sin pérdida a `apu_lineas` y respeta los triggers de `salario`/`auxiliar`/`equipo`.


* **AP-21 (Promoción controlada):** La promoción cambia estado a `promovido` en `laboratorio_apu.db`, alerta si existe `precio_unitario_publicado` y realiza inserción atómica en `costos_canonico.db` v1.8.


* **AP-22 (Paridad CLI/TUI sin Streamlit):** Todas las operaciones (incluido `/tako`) corren en `src/apu_cli.py` sin servidor web.


* **AP-23 (Aislamiento de credenciales `.env`):** `src/llm_client.py` lee únicamente de `.env` local; soporta Gemini y DeepSeek; falla limpiamente si falta `.env` o la key del proveedor seleccionado, sin consultar variables globales del sistema ni filtrar claves en bitácora.

---

## 11. QUÉ DEBE CAMBIAR DE LO EXISTENTE (`C:\Pontem_dev\PU_LAB\`)

| Archivo / Componente existente | Estado actual | Cambio requerido para v2.2.0 |
| --- | --- | --- |
| **`app_chat_apu.py` (Streamlit)** | App conversacional web.

 | **Eliminar definitivamente.** Reemplazar por `src/apu_cli.py` (TUI/CLI estilo OpenCode con modo `/tako`). |
| **`canonico_lab.db`** | Clon de `costos_canonico.db` v1.4.

 | **Actualizar a clon de `costos_canonico.db` v1.8** para disponer de `conceptos_fts`, `recetas_referencia`, `rendimientos_referencia`, `elementos_pesos`, `consumos_corte_soldadura` y vistas nuevas.

 |
| **`.env` y `.env.example`** | No estandarizados para Gemini/DeepSeek. | Crear `.env.example` (y `.env` local en `.gitignore`) con claves de Gemini y DeepSeek; leer exclusivamente vía `dotenv_values(".env")` en `src/llm_client.py`. |
| **`docs/prompt_apu.md`** | Incluye `costo_referencia` y omite campos v1.8.

 | Reemplazar por el **System Prompt v2.2.0** (Sección 7). |
| **`laboratorio_apu.db` y `sql/esquema_laboratorio_apu.sql`** | No existen aún.

 | Crear con solo **4 tablas operativas** (Sección 4), sin duplicar tablas técnicas del canónico v1.8. |
| **`scripts/generar_borrador_con_ia.py`** | Llama API directa sin herramientas ni bitácora.

 | Refactorizar como wrapper CLI hacia `src/apu_builder.py` usando `src/llm_client.py` (Gemini/DeepSeek vía `.env`). |
| **`scripts/validar_apu.py`** | Guardias básicas sobre JSON.

 | Conectar con `src/apu_guardrails.py` (Pydantic `extra='forbid'`, triggers v1.8, bloqueo de `costo_referencia`/`override`, anti-outliers). |
| **`scripts/crear_borrador.py`** | Escribe solo en `data/borradores/`.

 | Registrar primero en `apu_borrador` (`laboratorio_apu.db`) y generar `data/borradores/BR-*.json` como espejo. |
| **`scripts/promocionar_apu.py` y `sql/promocion_apu.sql`** | Pendientes de completar.

 | Completar transacción hacia `costos_canonico.db` v1.8 validando triggers, pendientes y alerta de `precio_unitario_publicado`. |
| **Nuevo paquete `src/`** | No existe.

 | Crear `llm_client.py`, `apu_models.py`, `apu_repository.py`, `apu_tools.py`, `apu_guardrails.py`, `apu_hooks.py`, `apu_builder.py`, `apu_excel.py`, `apu_cli.py`, `llm_3.py`. |

---

FIN DE LA ESPECIFICACIÓN FUNCIONAL Y TÉCNICA — APU PONTEM v2.2.0
