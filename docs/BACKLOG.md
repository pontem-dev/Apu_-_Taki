# BACKLOG — Laboratorio APU (PU_LAB)

> Fecha: 24/12/2026  
> Último commit: `30c49a4`  
> Ramas: `main`

---

## Leyenda

| Símbolo | Significado |
|---------|-------------|
| ✅ | Corregido |
| 🔴 | Crítico (rompe ejecución o datos) |
| 🟡 | Alto (funcionalidad incompleta) |
| 🟢 | Medio (limpieza, consistencia) |
| ⚪ | Bajo (cosmético, mejora) |

---

## 0. Items corregidos

| # | Archivo | Corrección | Commit |
|---|---------|-----------|--------|
| 4.68/4.71 | `apu_repository.py` | `_construir_like_flexible` devuelve `list[str]` siempre (NUNCA `str`). `filtrar_por_texto` maneja tokens vacíos sin romper búsquedas | `5390fec` |
| 1.1/4.15 | `apu_models.py`, `apu_repository.py`, `apu_builder.py` | `proveedor_llm` y `modelo_llm` NOT NULL alineados en SQL, modelo Pydantic e INSERT | `5390fec` |
| 4.35 | `apu_repository.py` | `buscar_apu_similar_por_concepto` ya NO devuelve precios al LLM (solo estructura) | `5390fec` |
| 4.6 | `apu_builder.py` | `_llamar_con_tools` implementa bucle de function calling con `tools` en payload. ✅ **Corregido** | `423a383` |
| 4.46 | `apu_builder.py` | Bucle de `tool_calls` con hasta 12 iteraciones. LLM puede invocar herramientas. ✅ **Corregido** | `423a383` |
| 4.73 | `apu_tools.py` | `claves_autorizadas` se llena durante las llamadas a `buscar_insumo` vía tool_calls. ✅ **Corregido** | `423a383` |
| 4.5 | `apu_builder.py` | Ya no se llena `context_catalogo` previamente. El LLM obtiene datos via tools. ✅ **Corregido** | `423a383` |
| 4.76/4.77 | `apu_hooks.py`, `apu_builder.py` | Presupuesto efectivo: tras 8 tools, se fuerza JSON final sin tools. ✅ **Corregido** | `423a383` |
| 4.81 | `apu_tools.py` | `BuscarInsumoArgs`, etc. ahora se construyen desde el bucle de tool_calls. ✅ **Corregido** | `423a383` |
| 2.1/2.2/2.4 | `scripts/promocionar_apu.py` | Promoción reescrita en Python: transacción `BEGIN`/`COMMIT`/`ROLLBACK`, `ATTACH` con ruta validada y escapada (literal, no `:param`) | `65967b6` |
| 2.3 | `scripts/promocionar_apu.py` | `SELECT id` tras `INSERT OR IGNORE` para obtener el `concepto_id` real | `65967b6` |
| 2.6 | `scripts/promocionar_apu.py` | `pct_indirecto_*` vienen de parámetros del script, nunca del LLM (guardrail) | `65967b6` |
| 2.9 | `scripts/promocionar_apu.py` | Depreca el APU vigente anterior (`es_vigente = 0`) antes de insertar el nuevo | `65967b6` |
| 4.10 | `apu_cli.py` | `/promover` llama a `scripts.promocionar_apu.promover()` real (escribe en producción) | `65967b6` |
| 4.11/4.57 | `scripts/promocionar_apu.py` | `validar_claves_borrador` contra la BD de producción antes de promover | `65967b6` |
| 2.7 | `scripts/promocionar_apu.py` | `region`/`moneda` configurables vía `--region`/`--moneda` | `65967b6` |
| 4.18/4.19 | `apu_tools.py` | `HerramientasApu` ya no lleva `self.paso`; `_registrar` pasa `paso=None` y usa el contador global. Pasos consecutivos sin solape | `d374b0f` |
| 4.75 | `apu_tools.py` | `consultar_referencia_tecnica` consulta `canonico_lab.db` (RO), verifica existencia de tabla y devuelve vacío en vez de reventar | `901b0b0` |
| A-01 | `esquema_laboratorio_apu.sql`, `apu_repository.py`, `apu_builder.py` | Columnas `prompt_enviado`/`respuesta_cruda` en `llm_bitacora` (con migración idempotente v2.3.0). El bucle de function calling registra prompt exacto y respuesta cruda en cada iteración | `05d3f44` |
| A-02 | `esquema_laboratorio_apu.sql`, `apu_repository.py` | Nueva tabla `evento_bitacora` + `registrar_evento()`. Eventos registrados en generación, aprobación, importación Excel y promoción | `05d3f44` |
| 4.12 | `apu_guardrails.py`, `apu_repository.py`, `apu_builder.py` | Anti-outliers implementado (0.33x-3.0x) comparando cantidad/rendimiento contra análogos del mismo `nivel_3` (`obtener_referencias_analogas`). Outlier → advertencia + revisión forzada + confianza máx 0.5 | `d410682` |
| 4.90 | `apu_guardrails.py` | Import `Optional` agregado (antes faltaba) | `d410682` |
| 4.59/4.30 | `apu_builder.py` | `aprobar_borrador` valida payload y guardrails (`validar_borrador_existente`) antes de aprobar; rechaza borradores con bloqueos o payload inválido. `validar_borrador_existente` reconstruye claves autorizadas contra canónico y temporales de la sesión | `947b7e3` |
| 4.33/4.34 | `apu_repository.py`, `apu_builder.py` | RAG de similitud: `buscar_apus_similares()` consume `apus_similares.csv` (solo columnas no financieras); `obtener_estructura_apu_similar()` devuelve componentes sin precios. `base_similar_id` se asigna del top RAG y se pasa en el prompt inicial | `4abeaf2` |
| A-03/A-04 | `scripts/promocionar_apu.py`, `apu_models.py` | `apu_lineas` no existe en `laboratorio_apu.db`; CHECK de `cantidad > 0` / `rendimiento > 0` aplicado en la frontera de promoción revalidando con Pydantic `BorradorAPU` antes de escribir en producción | `1863711` |
| 4.50/4.51/4.64/4.80/4.78 | `apu_cli.py` | Nuevos comandos: `/cancelar`, `/rechazar [motivo]`, `/estado [código]`, `/nuevo`, `/validar [código]`, `/review <tipo_delta> <campo> [comentario]` | d3fbc3c |
| 4.29 | `apu_cli.py`, `apu_repository.py` | `/diff` real: lee `apu_correccion` vía `listar_correcciones()` y muestra IA vs humano | d3fbc3c |
| - | `apu_cli.py` | `/ref` ahora usa `consultar_referencia_tecnica` real (antes placeholder) | d3fbc3c |
| 4.7/4.8/4.9/4.85/4.86 | `apu_cli.py` | Imports muertos eliminados (`os`, `Live`, `Text`, `Columns`, `ComandoSLASH`, `conectar_laboratorio`, `ahora_iso`, `validar_clave_existe`) | d3fbc3c |
| 4.27 | `apu_cli.py` | Banner menciona `/ayuda` | d3fbc3c |
| 4.20/4.22/4.55 | `apu_excel.py` | Import pasa borrador a `en_revision`; exporta supuestos/alertas en Resumen y detecta cambios; detecta componentes eliminados (`rechazo_componente`) | f6ee2a6 |
| 4.54 | `apu_excel.py` | Valida columnas esperadas de la hoja `Componentes` antes de importar | f6ee2a6 |
| 4.43/4.44/4.45 | `apu_guardrails.py` | Bloquea borrador sin componentes; advierte si concepto/unidad no coinciden con el input; advierte si `confianza_global` excede promedio de componentes | f6ee2a6 |
| 4.95/4.21 | `apu_excel.py` | Import `Optional` muerto eliminado; typo "Borrarador APU" → "Borrador APU" | `f6ee2a6` |
| 4.16 | `apu_repository.py`, `apu_hooks.py` | `conectar_canonico_ro(ruta=None)` acepta ruta opcional; `PRODUCCION_DB` coherente y usado en `verificar_pre_promocion` | 91b0899 |
| 4.79 | `scripts/promocionar_apu.py` | `verificar_pre_promocion` ahora se llama antes de promover (claves contra producción, estado, pendientes) | 91b0899 |
| 4.26 | `apu_cli.py` | Docstring corregido: config se lee solo de `.secrets/.env` | 91b0899 |
| 4.47 | `apu_builder.py` | Ya aborta inmediatamente en HTTP no-200 (no reintenta 401/403) | 91b0899 |
| 4.48 | `apu_builder.py` | Cubierto por A-01 (prompt y respuesta cruda en llm_bitacora) | `05d3f44` |
| 4.89/4.91/4.92/4.93 | `apu_guardrails.py`, `apu_hooks.py`, `apu_repository.py` | Imports muertos eliminados | 91b0899 |
| 4.25/4.65 | `apu_cli.py` | Layout se reimprime solo al cambiar estado; `/apu` muestra matriz y alertas completas | 91b0899 |
| 4.53/4.23 | `apu_models.py`, `apu_builder.py`, `apu_cli.py` | `borrador_codigo` agregado al payload; regex de clave acepta `CUAD-01` (2+ dígitos) | 91b0899 |
| 2.5/2.8/2.10 | `scripts/promocionar_apu.py` | Promoción corregida: `version = MAX(version)+1` por concepto (respeta `UNIQUE(concepto_id, version)`), actualiza `promovido_apu_id` y hace un solo `COMMIT` atómico producción+laboratorio. Rollback verificado | `6099c87` |
| 2.11 | `scripts/promocionar_apu.py`, `apu_repository.py` | Borrador sin `clave_concepto` recibe clave provisional `PRE-XXXX` sin colisiones (considera canónico, borradores del laboratorio y producción). Al promover, inserta el concepto nuevo si no existe | `6099c87` |
| 2.12 | `scripts/promocionar_apu.py`, `apu_repository.py` | Componentes porcentuales exigen clave oficial al promover (`apu_lineas.insumo_id NOT NULL`); `buscar_insumo` con tipo `herramienta` localiza `HERR-MENOR` (tipo `servicio`) | `6099c87` |
| AP-21 | `apu_hooks.py`, `scripts/promocionar_apu.py`, `apu_cli.py` | Advertencia si el concepto ya tiene `precio_unitario_publicado` activo; se devuelve en el resultado de promoción y se muestra en `/promover` | `6099c87` |
| 4.96 | `apu_repository.py`, `apu_tools.py`, `apu_builder.py` | `insumo_pendiente` se asocia al borrador al persistirlo (`asociar_insumos_pendientes_sesion`); `id_temporal` único por sesión aunque se generen varios borradores (`generar_id_temporal_pendiente`) | `6099c87` |
| 4.97 | `apu_repository.py`, `apu_cli.py` | Nuevos comandos `/pendientes [código]` y `/resolver <id_temporal> <clave>` (incluye reasignación). `validar_claves_borrador` bloquea `id_temporal` sin resolver antes de promover | `6099c87` |
| 4.98 | `apu_excel.py` | Import Excel normaliza tipos, actualiza el `payload_json` del borrador con la revisión humana y compara defaults sin generar deltas espurios | `6099c87` |
| 4.99 | `apu_builder.py`, `apu_tools.py`, `docs/prompt_apu.md` | DeepSeek: reenvía `reasoning_content` en el mensaje `assistant` con `tool_calls` y agrupa todos los `tool_calls`; claves de la estructura RAG autorizadas; prompt con presupuesto de 8 tools y guía para `HERR-MENOR`/`proponer_insumo_nuevo` | `6099c87` |
| 4.100 | `apu_cli.py`, `apu_repository.py` | Salida UTF-8 en Windows (evita `UnicodeEncodeError` en cp1252), `/promover` muestra advertencias y se agregan helpers de pendientes | `6099c87` |
| 4.101 | `tests/test_lab_offline.py` | Suite offline (7 pruebas) de promoción (versión, rollback, concepto provisional, porcentual, precio publicado), pendientes, Excel y A-06 | `6099c87` |
| A-06 | `apu_repository.py` | `apu_correccion` es append-only: cada corrección inserta una fila nueva con su fecha, sin sobrescribir; `listar_correcciones` devuelve el historial completo ordenado. Cubierto por prueba en `tests/test_lab_offline.py` | `6099c87` |
| 4.76/4.77 | `apu_hooks.py` | Hooks muertos `before_tool`/`after_tool`/`ejecutar_promocion` eliminados: las tools ya registran `tool_call`/`tool_result` internamente y la promoción real vive en `scripts/promocionar_apu.py` | `6099c87` |
| 4.102 | `apu_cli.py`, `docs/prompt_apu.md`, `README.md` | Nuevo comando `/revisar [código]` con descripciones completas, cantidades/rendimientos, notas, supuestos, alertas y pendientes sin truncar; prompt indica reutilizar insumos `auxiliar` existentes para subprocesos completos | `eb1a480` |
| 4.103 | `docs/prompt_apu.md` | Regla 8b: verificar si la cantidad del APU análogo ya incluye desperdicio antes de usar `factor_desperdicio` (evita doble conteo, p. ej. 0.37 hoja/m2 ya incluye ~10%) y duplicar solo los componentes que corresponden al cambiar a dos caras | `dfe5695` |
| 4.104 | `apu_repository.py`, `apu_tools.py`, `apu_builder.py`, `scripts/promocionar_apu.py`, `docs/prompt_apu.md`, `tests/test_lab_offline.py` | **Cualquier APU existente puede usarse como auxiliar** (`APU:<codigo>`): `buscar_insumo(tipo_opcional="auxiliar")` devuelve APUs vigentes y los autoriza; validación pre-promoción acepta la referencia; la promoción crea/vincula el insumo `tipo='auxiliar'` + `apus.insumo_id` para expandir el APU en las vistas de costo y hereda el vínculo al promover nuevas versiones. Prompt 7d con ejemplo de poste enterrado (APUs de excavación, concreto y limpieza + poste y cuadrilla) | `0e002c8` |
| 4.105 | `apu_repository.py`, `apu_tools.py`, `apu_builder.py`, `scripts/promocionar_apu.py`, `docs/prompt_apu.md`, `tests/test_lab_offline.py` | **Auxiliares de catálogo con precio (`AUX:<clave>`)**: los conceptos sin APU con precio manual/publicado (p. ej. partidas PU2026 como `10304-203`, `020237`, `10401-294`) se buscan con `tipo_opcional="auxiliar"` sin exponer el precio al LLM; al promover se crea/reutiliza un insumo `tipo='auxiliar'` y su precio en `insumo_precios` desde el concepto. Búsqueda normalizada sin acentos/puntuación (`f'c`, `T.M.A`) | `1c0597c` |
| 4.106 | `docs/prompt_lain.md`, `README.md` | Registro del asistente **Lain** (generación de DXF a partir de prompts) en el equipo Apu/Tako/Lain; contrato JSON y reglas técnicas sin precios | `589b304` |
| 4.107 | `setup_lab.py`, `apu_repository.py`, `apu_tools.py`, `apu_models.py`, `apu_builder.py`, `apu_cli.py`, `scripts/generar_lote_grupo_c.py`, `docs/prompt_apu.md`, `tests/test_lab_offline.py` | **Parte 1**: clon consistente de la nueva canónica (29,470 conceptos; 22,174 APUs ligados a auxiliar; 517 cuadrillas; 418 equipos; `canceleria_items` 102), `apus_similares.csv` con 22,170 APUs sin columnas financieras, `conceptos_sin_apu.csv` filtrado (5,379), `cola_grupo_c.csv` (862: 742 CONSOLIDADO + 120 ACUEDUCTO), `consultar_referencia_tecnica` en las 4 vistas técnicas nuevas con whitelist sin precios, y generador de lote con oráculo silencioso/semáforo/Excel | `f600285` |
| 4.108 | `src/canceleria/model.py`, `src/canceleria/apu.py`, `src/canceleria/export_excel.py`, `apps/canceleria_app.py`, `tests/test_lab_offline.py` | **Parte 2**: paquete de cancelería sin LLM con 102 partidas/9 folios desde `canonico_lab.db`, auditoría (subtotales ±$0.05, banderas DOBLE V3.1, descripción/perfil, cambios de medidas/escuadra, duplicados), modelo paramétrico WLS por grupo técnico exacto (peso 1/PU, error global ~0.33%), APU editable con jornadas híbridas y jornales de `v_cuadrilla_costo_jornal`, Excel de 4 hojas con fórmulas dinámicas y app Streamlit con 2 pestañas (AppTest carga 102 filas sin excepción) | `655e7be` |
| 4.109 | `src/apu_builder.py`, `docs/prompt_apu.md` | `max_tokens=8192` y regla 19b de concisión para evitar JSON truncado del LLM en conceptos largos del lote Grupo C; piloto `--limite 3` generó 2 borradores (1 bloqueado correctamente por guardrail de clave no autorizada), sin promover a producción | `655e7be` |
| 4.110 | `apps/laboratorio_app.py`, `.streamlit/config.toml`, `README.md`, `tests/test_lab_offline.py` | Front end Streamlit principal con cambio entre **Apu / Tako / Lain** (Apu como foco): generación, matriz, supuestos/alertas, pendientes con resolución, validación, aprobación/rechazo, bitácora/diff, Excel y promoción controlada; Tako conectado a `modo_tako`; Lain registrado con estatus y prompt visible. AppTest valida conmutación y 20/20 pruebas | `e8bf4c1` |
| 4.111 | `src/apu_manual.py`, `apps/laboratorio_app.py`, `tests/test_lab_offline.py`, `README.md` | **Captura manual de insumos**: el ingeniero escribe líneas libres (`cantidad unidad descripción`), el sistema normaliza contra insumos/cuadrillas/equipos/APU/AUX sin precios, permite editar coincidencias/cantidades/rendimientos/porcentuales y crear un borrador manual o agregar componentes a un borrador existente con evento y correcciones. 21/21 tests OK | `f96b0cb` |
| 4.112 | `src/apu_manual.py`, `apps/laboratorio_app.py`, `tests/test_lab_offline.py`, `README.md` | **Flujo Apu intenta → presenta fallas → edición manual → normalización/creación**: pestaña «Editar y normalizar» con fallas detectadas, editor de matriz validado con diff estructurado (`guardar_componentes_editados`), normalizador asistido por componente y alta de insumo faltante en `insumo_pendiente` (`crear_insumo_faltante`) asignado al componente. 21/21 tests OK | `5208bd1` |
| 4.113 | `src/apu_service.py`, `src/apu_headless.py`, `apu_headless.bat`, `docs/CONTRATO_CLI_APU.md`, `README.md`, `tests/test_lab_offline.py` | **Contrato CLI local JSON para otros repos**: `apu_headless` con stdout JSON único, stderr para progreso, request/response-file, envelope `schema_version 1.0`, exit codes y comandos generar/normalizar/obtener/listar/validar/editar/agregar/crear-insumo-faltante/resolver/aprobar/rechazar/Excel/promover con `--confirmar`. Documento de contrato para `presupuestos`/`presupuestos-vbs` y wrapper `.bat`. 24/24 tests OK | `60e8fb4` |
| 4.114 | `src/lain/executor.py`, `src/lain/service.py`, `src/lain_headless.py`, `lain_headless.bat`, `docs/prompt_lain.md`, `docs/CONTRATO_CLI_LAIN.md`, `apps/laboratorio_app.py`, `tests/test_lab_offline.py`, `README.md` | **Lain operativo para esquemas DXF**: prompt → código Python `ezdxf` → validación AST/ejecución aislada con timeout → DXF verificado (capas ISO 13567, R2010, mm, bbox, entidades) + vista previa SVG; `thinking=disabled` para evitar JSON/código truncado; reintento si falla. Front end con prompt de ejemplo, código, preview y descargas. Prueba real del detalle Charofil 66x100 + CPVC generada en `data/dxf/` (135 entidades, 11 capas). 29/29 tests OK | `6b9cbec` |
| 4.115 | `requirements.txt`, `crear_venv.bat`, `iniciar_laboratorio.bat`, `apu_headless.bat`, `lain_headless.bat`, `README.md` | **Entorno virtual reproducible**: `requirements.txt` con versiones fijadas (streamlit 1.65, pandas 3.0.6, numpy 2.5.3, pydantic 2.13.5, openpyxl 3.1.5, ezdxf 1.4.4, etc.), `crear_venv.bat` para crear/actualizar `.venv`, lanzadores con detección automática de `.venv`; `.venv` local creado y tests 29/29 OK dentro del venv | `2ff1f9e` |
| 4.116 | `src/apu_service.py`, `src/apu_headless.py`, `docs/CONTRATO_CLI_APU.md`, `tests/test_lab_offline.py`, `README.md` | **`promover-staging` (Fase 2, bandeja SQL `costos_staging.db`)**: resuelve ruta por `--staging-db`/`PONTEM_STAGING_DB`; guardrail absoluto contra `costos_canonico.db`, `PONTEM_COSTOS_DB` y canónicas del lab (valida antes de abrir/crear la BD); solo borradores `aprobado`; tabla `propuesta_costeo` + índices; inserción atómica e idempotente por `(borrador_codigo, payload_hash)` SHA-256 determinista; insumos pendientes/provisionales en `advertencias[]` y `payload_json` sin inventar claves ni precios; soporte `--request-file`/`--response-file`; `promover --confirmar` queda legacy interno. 31/31 tests OK | `a205a80` |
| 4.117 | `apps/laboratorio_app.py`, `tests/test_lab_offline.py`, `README.md` | **Front end de pruebas enlazado a staging SQL Fase 2**: pestaña «Excel y promoción» con sección «Bandeja de staging SQL (recomendada)», ruta `PONTEM_STAGING_DB` o `data/staging/costos_staging.db`, actor, botón «Enviar a staging SQL», resultado con id/estado/duplicado/hash/advertencias, errores de guardrail visibles y listado read-only de `propuesta_costeo`; promoción directa marcada como legacy. AppTest cubre envío real, idempotencia y rechazo de `costos_canonico.db`. 32/32 tests OK | `a98f8e3` |
| 4.118 | `.streamlit/config.toml`, `iniciar_laboratorio.bat`, `README.md` | **Arranque del front de pruebas**: `headless=false` para abrir el navegador automáticamente al lanzar el laboratorio y `iniciar_laboratorio.bat` que detecta si `http://localhost:8501/_stcore/health` ya responde para solo abrir el navegador en vez de duplicar el servidor | `30c49a4` |

---

## 1. Bugs confirmados (pendientes de corregir)

### 1.3 Promoción a SQL canónica no segura ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 2.1 | ✅ | `scripts/promocionar_apu.py` | Lógica movida a Python; ya no se usa `executescript` con `:param` |
| 2.2 | ✅ | `scripts/promocionar_apu.py` | `ATTACH` con ruta validada, escapada y pasada como literal |
| 2.4 | ✅ | `scripts/promocionar_apu.py` | Transacción explícita `BEGIN`/`COMMIT`/`ROLLBACK` |
| 2.3 | ✅ | `scripts/promocionar_apu.py` | `SELECT id` tras `INSERT OR IGNORE` |
| 2.6 | ✅ | `scripts/promocionar_apu.py` | `pct_indirecto_*` desde parámetros del script |
| 2.9 | ✅ | `scripts/promocionar_apu.py` | Depreca APU vigente anterior antes de insertar |
| 4.10 | ✅ | `apu_cli.py` | `/promover` ejecuta la promoción real |
| 4.11 | ✅ | `scripts/promocionar_apu.py` | Valida claves contra producción antes de promover |
| 4.57 | ✅ | `scripts/promocionar_apu.py` | Validación contra la BD de producción, no contra el clon |
| 2.7 | ✅ | `scripts/promocionar_apu.py` | `region`/`moneda` configurables |

**Commit:** `65967b6` (mecanismo base) y `6099c87` (versionado, atomicidad, clave provisional, porcentual y advertencia de precio publicado). Probado en copias temporales de `costos_canonico.db`; la primera promoción real controlada queda pendiente de confirmación explícita del usuario.

---

### 1.4 Bitácora con pasos duplicados ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.18 | ✅ | `apu_tools.py` | Contador unificado: `HerramientasApu` y `HooksApu` usan `_contador_paso_global` |
| 4.19 | ✅ | `apu_tools.py` | `_registrar()` pasa `paso=None` (usa global). Se eliminó `self.paso`/`_siguiente_paso()` |

**Commit:** `d374b0f`.

---

### 1.5 consultar_referencia_tecnica revienta ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.75 | ✅ | `apu_tools.py` | Consulta `canonico_lab.db` (RO), verifica existencia de tabla vía `sqlite_master` y devuelve vacío si no existe |

**Commit:** `901b0b0`. Nota: las tablas `rendimiento_referencia`/`consumo_perfil_acero` no existen aún en `canonico_lab.db` (clon v1.4); la tool queda lista para cuando se pueblen.

---

### 1.6 Guardrails de presupuesto muertos (parcial)

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.76/4.77 | ✅ | `apu_hooks.py`, `apu_tools.py` | **Corregido en `423a383`**: el bucle de tool_calls enforcea el presupuesto directamente (tras 8 tools, fuerza JSON final sin tools). |
| - | ✅ | `apu_hooks.py` | **Resuelto en `6099c87`**: eliminados `before_tool`, `after_tool` y `ejecutar_promocion` por código muerto; las tools registran `tool_call`/`tool_result` internamente y la promoción real está en `scripts/promocionar_apu.py`. |

---

### 1.7 Anti-outliers no implementado ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.12 | ✅ | `apu_guardrails.py` | `costos_analogos` ya se usa: compara cantidad/rendimiento contra referencia análoga. Rango 0.33x–3.0x. Outlier → advertencia, `requiere_revision_forzado=True`, `confianza_max=0.5` |
| - | ✅ | `apu_repository.py` | Nueva `obtener_referencias_analogas(clave_concepto)`: promedios de cantidad/rendimiento por clave de insumo en APUs del mismo `nivel_3` (sin precios) |
| - | ✅ | `apu_builder.py` | `generar_borrador` y `validar_borrador_existente` pasan los análogos a `validar_borrador()` |

---

### 1.8 Promoción no verifica coherencia ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.59 | ✅ | `apu_builder.py` | `aprobar_borrador` llama `validar_borrador_existente` y rechaza si hay bloqueos o payload inválido |
| 4.30 | ✅ | `apu_builder.py` | `/aprobar` (vía `aprobar_borrador`) verifica `payload_json` válido y que haya pasado guardrails |

**Extra:** `validar_borrador_existente` reconstruye `claves_autorizadas` verificando claves contra `canonico_lab.db` y `temporales_sesion` desde `insumo_pendiente` de la sesión (antes pasaba sets vacíos y bloqueaba todo).

---

### 1.9 RAG de similitud no implementado ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.33 | ✅ | `apu_builder.py` | `base_similar_id` se asigna automáticamente al `apu_codigo` del top RAG si no se proporciona, y se pasa en el prompt inicial |
| 4.34 | ✅ | `apu_repository.py` | `buscar_apus_similares(concepto)` consume `data/exports/apus_similares.csv` por similitud de tokens (columna financiera excluida). `obtener_estructura_apu_similar(clave)` trae componentes sin precios del APU análogo |

**Nota:** las columnas financieras del CSV (`costo_directo`, `apu_precio_unitario`, `materiales`, etc.) nunca se exponen al LLM (`_COLUMNAS_RAG_SEGURAS`).

---

## 2. Funcionalidad faltante

### 2.1 Comandos CLI ✅ CORREGIDO

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.50 | ✅ | `apu_cli.py` | `/cancelar` desactiva el borrador activo; `/rechazar [motivo]` marca estado `rechazado` y registra evento |
| 4.51 | ✅ | `apu_cli.py` | `/estado [código]` muestra estado detallado y eventos del borrador |
| 4.64 | ✅ | `apu_cli.py` | `/nuevo` limpia borrador activo, stream y sesión |
| 4.80 | ✅ | `apu_cli.py` | `/validar [código]` ejecuta `validar_borrador_existente` |
| 4.78 | ✅ | `apu_cli.py` | `/review <tipo_delta> <campo> [comentario]` llama al hook `review` |

### 2.2 UX del CLI ✅ CORREGIDO

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.25 | ✅ | `apu_cli.py` | Layout se reimprime solo cuando cambia el snapshot de estado |
| 4.65 | ✅ | `apu_cli.py` | `/apu` muestra la matriz de componentes y alertas tras generar |

### 2.3 Importación/exportación Excel ✅ CORREGIDO

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.20 | ✅ | `apu_excel.py` | `importar_excel_revisado` actualiza estado a `en_revision` (si está en `borrador_ia`/`en_revision`) |
| 4.22 | ✅ | `apu_excel.py` | Supuestos/alertas exportados como filas estructuradas en Resumen; se reimportan y detectan cambios |
| 4.55 | ✅ | `apu_excel.py` | Detecta componentes eliminados por humano (`rechazo_componente`) |

### 2.4 Coherencia y validación ✅ CORREGIDO

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.43 | ✅ | `apu_guardrails.py` | Bloquea borradores sin componentes |
| 4.44 | ✅ | `apu_guardrails.py` | Advierte si concepto/unidad no coinciden con el input del usuario |
| 4.45 | ✅ | `apu_guardrails.py` | Advierte y acota confianza si `confianza_global` excede el promedio de componentes |

---

## 4. Hallazgos transversales desde auditoría Control Obras

Items tomados de la auditoría de integridad del proyecto Control Obras (Supabase PostgreSQL) que aplican por analogía al laboratorio APU (SQLite local).

### 4.1 Bitácora de auditoría (H-05) ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| A-01 | ✅ | `apu_builder.py`, `llm_bitacora` | Columnas `prompt_enviado` y `respuesta_cruda` agregadas a `llm_bitacora`. El bucle `_llamar_con_tools` registra el prompt exacto y la respuesta cruda en cada iteración |
| A-02 | ✅ | `apu_repository.py`, `evento_bitacora` | Nueva tabla `evento_bitacora` + `registrar_evento()`. Registra generación, aprobación, importación Excel y promoción con actor y detalle |

**Commit:** ver `git log`. Migración idempotente vía `_asegurar_tablas` (ALTER TABLE si faltan columnas).

### 4.2 Restricciones CHECK en SQLite (H-06) ✅ RESUELTO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| A-03 | ✅ | `scripts/promocionar_apu.py` | `apu_lineas` no existe en `laboratorio_apu.db`. Se revalida el payload con Pydantic `BorradorAPU` en la frontera de promoción (rechaza cantidad ≤ 0) |
| A-04 | ✅ | `scripts/promocionar_apu.py` | Igual: rechaza rendimiento ≤ 0 antes de insertar en producción |
| A-05 | ✅ | — | No aplica: `laboratorio_apu.db` no tiene columnas `fecha_vigencia_*` (viven en producción). Se deja como nota para la BD canónica |

### 4.3 Trazabilidad de cambios en importes (H-05 aplicado a APU)

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| A-06 | ✅ | `apu_correccion` | **Resuelto en `6099c87`**: `registrar_correccion()` es append-only (inserta una fila nueva por cada evento, con `creado_en` y `revisado_por`), nunca sobrescribe. `listar_correcciones()` devuelve todo el historial ordenado; validado en `tests/test_lab_offline.py` |

**Nota (A-06):** no se requiere `historico_json` porque el historial completo ya vive como filas sucesivas en `apu_correccion`.

---

## 5. Orden de prioridad consolidado

| Prioridad | Items | Orden recomendado |
|-----------|-------|-------------------|
| 🔴 Crítico | 0 pendientes (1.3, 1.4, 1.5 ✅) | — |
| 🟡 Alto | 0 pendientes ✅ | — |
| 🟢 Medio | 0 | — |
| ⚪ Bajo | 0 | — |

---

## 3. Bugs menores y limpieza

### 3.1 Diff real no implementado ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.29 | ✅ | `apu_cli.py`, `apu_repository.py` | `/diff` lee `apu_correccion` mediante `listar_correcciones()` y muestra IA vs humano |
| 4.54 | ✅ | `apu_excel.py` | Valida columnas esperadas al importar (ver 2.3) |

### 3.2 Importación Excel frágil ✅ CORREGIDO

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.54 | ✅ | `apu_excel.py` | Valida columnas esperadas de la hoja `Componentes` |

### 3.3 Bugs latentes

| # | Archivo | Bug |
|---|---------|-----|
| 4.90 | `apu_guardrails.py` | ✅ Import `Optional` agregado (ver sección 0) |
| 4.16 | `apu_repository.py`, `apu_hooks.py` | ✅ `conectar_canonico_ro(ruta=None)` + `PRODUCCION_DB` coherente |
| 4.26 | `apu_cli.py` | ✅ Docstring corregido: solo `.secrets/.env` |
| 4.48 | `apu_builder.py` | ✅ Cubierto por A-01 |
| 4.47 | `apu_builder.py` | ✅ Aborta inmediatamente en HTTP no-200 |

### 3.4 Código muerto

| # | Archivo | Código |
|---|---------|--------|
| 4.79 | `apu_hooks.py` | ✅ `verificar_pre_promocion()` ahora se llama en `promover()` |
| 4.78 | `apu_hooks.py` | ✅ `review()` ahora se llama desde `/review` |

### 3.5 Imports muertos

| # | Archivo | Imports sin usar |
|---|---------|-----------------|
| 4.7 | `apu_cli.py` | ✅ `validar_clave_existe` eliminado |
| 4.8 | `apu_cli.py` | ✅ `ComandoSLASH` eliminado |
| 4.9 | `apu_cli.py` | ✅ `conectar_laboratorio`, `ahora_iso` eliminados |
| 4.85 | `apu_cli.py` | ✅ `Live`, `Columns`, `Text` eliminados |
| 4.86 | `apu_cli.py` | ✅ `os` eliminado |
| 4.87 | `apu_builder.py` | ✅ `re` sí se usa (limpieza de ```json y regex) — no era import muerto |
| 4.89 | `apu_guardrails.py` | ✅ `ComponenteAPU` eliminado |
| 4.91 | `apu_hooks.py` | ✅ `ComandoSLASH` eliminado |
| 4.92 | `apu_hooks.py` | ✅ `crear_borrador_db`, `ahora_iso` eliminados |
| 4.93 | `apu_repository.py` | ✅ `LlmBitacoraDB`, `ApuCorreccionDB`, `InsumoPendienteDB` eliminados |
| 4.95 | `apu_excel.py` | ✅ `Optional` eliminado |
| 4.82 | `apu_models.py` | ✅ `LlmBitacoraDB`, `ApuCorreccionDB`, `InsumoPendienteDB` eliminados |
| 4.83 | `apu_models.py` | ✅ `ComandoSLASH` eliminado |
| 4.84 | `apu_models.py` | ✅ `CalidadDato`, `ProcesoAcero` eliminados (`FamiliaPerfil` sí se usa) |

### 3.6 Cosméticos

| # | Archivo | Detalle |
|---|---------|---------|
| 4.21 | `apu_excel.py` | ✅ Typo corregido: `"Borrador APU"` |
| 4.23 | `apu_cli.py` | ✅ Regex de clave acepta 2+ dígitos (`CUAD-01`) |
| 4.27 | `apu_cli.py` | ✅ Banner menciona `/ayuda` |
| 4.53 | `apu_models.py` | ✅ `borrador_codigo` incluido en payload |
| 4.24 | `apu_cli.py` | ✅ Solo separa unidad si quedan ≥2 palabras de concepto (`muro m2` no se rompe) |

---

## Resumen por prioridad

| Prioridad | Cantidad | Ejemplos |
|-----------|----------|----------|
| ✅ Corregido | 97 | Todo el backlog crítico, alto y medio corregido, incluyendo A-06, hooks muertos, revisión legible, lógica de desperdicio, APUs como auxiliares, auxiliares de catálogo PU2026, Lain operativo (DXF), sincronización Parte 1, cancelería Parte 2, front end, captura manual, edición/normalización, contrato CLI local, venv reproducible, staging SQL Fase 2, front end de pruebas enlazado y arranque del laboratorio |
| 🔴 Crítico | 0 | — |
| 🟡 Alto | 0 | — |
| 🟢 Medio | 0 | — |
| ⚪ Bajo | 0 | — |

**Total pendientes: 0 items**

---

*Hallazgos transversales incorporados desde auditoría Control Obras (Supabase PostgreSQL) aplicables por analogía al laboratorio APU.*
*Documento generado para el laboratorio PU_LAB · C:\Pontem_dev\PU_LAB\docs\BACKLOG.md · Actualizado: 21/12/2026*
