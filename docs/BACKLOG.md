# BACKLOG — Laboratorio APU (PU_LAB)

> Fecha: 20/12/2026  
> Último commit: `5390fec`  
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

## 1. Bugs confirmados (pendientes de corregir)

### 1.1 Function calling — El agente no es agente

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.6 | 🔴 | `apu_builder.py` | `_llamar_llm` no envía `tools` en el payload; el LLM no puede invocar `buscar_insumo`, `proponer_insumo_nuevo`, `consultar_referencia_tecnica` |
| 4.46 | 🔴 | `apu_builder.py` | No hay bucle de `tool_calls` (single-shot, no agente). Sin function calling el LLM responde "a ciegas" |
| 4.73 | 🔴 | `apu_tools.py` | `claves_autorizadas` siempre vacío porque el LLM nunca llama `buscar_insumo` → guardrails bloquean todos los componentes con clave |

**Solución:** Convertir `_llamar_llm` en bucle con `tools` en el payload (formato OpenAI), ejecutar tool_calls, devolver resultado como `role: "tool"`, y continuar hasta que el LLM devuelva JSON final o se agote presupuesto.

---

### 1.2 RAG de similitud no implementado

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.33 | 🟡 | `apu_builder.py` | `base_similar_id` existe como parámetro pero nunca se usa para nada real |
| 4.34 | 🟡 | `apu_builder.py` | `apus_similares.csv` se genera pero nadie lo consume; no hay RAG de similitud |
| 4.5 | 🔴 | `apu_builder.py` | `contexto_catalogo` siempre vacío `{"insumos": [], "cuadrillas": [], "equipos": []}`. El LLM no ve el catálogo |

**Solución:** El function calling (1.1) resuelve 4.5 automáticamente. Para 4.33/4.34: cargar `apus_similares.csv` o usar `v_rendimientos_concepto` para encontrar análogos antes del LLM.

---

### 1.3 Promoción a SQL canónica no segura

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 2.1 | 🔴 | `promocion_apu.sql` | SQL con `:param` no ejecutable con `executescript`. `ATTACH` no acepta parámetros enlazados |
| 2.2 | 🔴 | `promocion_apu.sql` | `ATTACH DATABASE :ruta_canonica AS produccion;` es inválido. La ruta debe ir como string literal |
| 2.4 | 🔴 | `promocion_apu.sql` | No hay transacción explícita (`BEGIN`/`COMMIT`). Si falla `apu_lineas`, quedan `conceptos` y `apus` huérfanos |
| 2.3 | 🟡 | `promocion_apu.sql` | `INSERT OR IGNORE` + `concepto_id` no refleja el `SELECT` posterior para obtener el ID real |
| 2.6 | 🟡 | `promocion_apu.sql` | `pct_indirecto_*` no tienen fuente. El LLM no puede emitirlos (guardrail). ¿De dónde salen? |
| 2.9 | 🟡 | `promocion_apu.sql` | `version = 1` hardcodeada. Si el concepto ya tiene APU, viola unicidad o deja dos vigentes |
| 4.10 | 🔴 | `apu_cli.py` | `/promover` solo marca estado en laboratorio, **no escribe en producción**. Falsa promoción |
| 4.11 | 🔴 | `apu_hooks.py` | `verificar_pre_promocion` existe pero nunca se llama antes de `ejecutar_promocion` |
| 4.57 | 🟡 | `apu_hooks.py` | `verificar_pre_promocion` valida claves contra clon, no contra producción |

**Solución:** Reescribir `promocion_apu.sql` como lógica Python en `scripts/promocionar_apu.py` con transacción explícita, `ATTACH` seguro, verificación de estado `aprobado`, deprecación del APU vigente anterior, y parámetros de región/indirectos desde configuración. Llamar `verificar_pre_promocion` antes de promover.

---

### 1.4 Bitácora con pasos duplicados

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.18 | 🔴 | `apu_repository.py`, `apu_tools.py`, `apu_hooks.py` | Dos contadores de `paso` compiten: `HerramientasApu` usa `self.paso` local, `registrar_bitacora` usa `_contador_paso_global`. Pasos se solapan |
| 4.19 | 🔴 | `apu_tools.py` | `HerramientasApu._registrar()` llama `registrar_bitacora` con `paso=self._siguiente_paso()` (local). `HooksApu` no pasa `paso` (usa global). Desorden en `llm_bitacora` |

**Solución:** Unificar contador: o todos pasan `paso=None` y usan el global, o `HerramientasApu` deja de llevar su propio contador y se alinea con el global.

---

### 1.5 consultar_referencia_tecnica revienta

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.75 | 🔴 | `apu_tools.py`, `esquema_laboratorio_apu.sql` | `consultar_referencia_tecnica` consulta `rendimiento_referencia` y `consumo_perfil_acero` en `laboratorio_apu.db`, pero esas tablas NO existen (se quitaron en v2.2.0). La tool revienta |

**Solución:** La tool debe consultar `canonico_lab.db` (RO) o agregar las tablas de vuelta a `laboratorio_apu.db`. Decidir y alinear.

---

### 1.6 Guardrails de presupuesto muertos

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.76 | 🟡 | `apu_hooks.py`, `apu_tools.py` | `before_tool`/`after_tool` nunca se llaman desde ningún lado. Los límites de presupuesto no se enforcean |
| 4.77 | 🟡 | `apu_hooks.py` | Código muerto: `before_tool`, `after_tool` no se ejecutan |

**Solución:** Llamar `before_tool` desde el bucle de function calling (1.1) antes de ejecutar cada tool.

---

### 1.7 Anti-outliers no implementado

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.12 | 🟡 | `apu_guardrails.py` | Parámetro `costos_analogos` existe pero el cuerpo del guardrail lo ignora (`pass`). Anti-outliers no implementado |

**Solución:** Implementar comparación de cantidades/rendimientos contra análogos. Rango 0.33x–3.0x.

---

### 1.8 Promoción no verifica coherencia

| # | Prioridad | Archivo | Problema |
|---|-----------|---------|----------|
| 4.59 | 🟡 | `apu_builder.py` | `aprobar_borrador` no llama `validar_borrador_existente`. Se puede aprobar un borrador con bloqueos |
| 4.30 | 🟡 | `apu_cli.py` | `/aprobar` no verifica que el borrador tenga `payload_json` válido ni que haya pasado guardrails |

**Solución:** Llamar `validar_borrador_existente` antes de aprobar. Verificar que no haya bloqueos.

---

## 2. Funcionalidad faltante

### 2.1 Comandos CLI

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.50 | 🟢 | `apu_cli.py` | No hay `/cancelar` ni `/rechazar`. El estado `rechazado` existe en SQL pero no se puede alcanzar |
| 4.51 | 🟢 | `apu_cli.py` | No hay `/estado <codigo>` para ver estado detallado de un borrador |
| 4.64 | 🟢 | `apu_cli.py` | No hay `/nuevo` para limpiar el borrador activo y empezar de cero |
| 4.80 | 🟢 | `apu_cli.py` | No hay `/validar` que ejecute `validar_borrador_existente` |
| 4.78 | 🟢 | `apu_hooks.py` | No hay `/review`. El hook `review` existe pero nunca se llama |

### 2.2 UX del CLI

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.25 | 🟢 | `apu_cli.py` | Layout se reimprime completo en cada iteración. Usar `Live` de Rich para actualización in-place |
| 4.65 | 🟢 | `apu_cli.py` | `/apu` no muestra el payload completo del borrador. Solo resumen. UX |

### 2.3 Importación/exportación Excel

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.20 | 🟢 | `apu_excel.py` | `importar_excel_revisado` no actualiza estado a `en_revision` |
| 4.22 | 🟢 | `apu_excel.py` | No exporta `supuestos`/`alertas` como columnas estructuradas. Se pierden al reimportar |
| 4.55 | 🟢 | `apu_excel.py` | No detecta componentes eliminados por humano (`rechazo_componente`) |

### 2.4 Coherencia y validación

| # | Prioridad | Archivo | Funcionalidad |
|---|-----------|---------|---------------|
| 4.43 | 🟢 | `apu_guardrails.py` | No valida que `componentes` no esté vacío. Borrador vacío pasa guardrails |
| 4.44 | 🟢 | `apu_guardrails.py` | No valida que `concepto`/`unidad` coincidan con el input del usuario |
| 4.45 | 🟢 | `apu_guardrails.py` | No valida coherencia entre `confianza_global` y confianza de componentes |

---

## 3. Bugs menores y limpieza

### 3.1 Imports muertos

| # | Archivo | Imports sin usar |
|---|---------|-----------------|
| 4.1 | `apu_builder.py` | `ComandoSLASH` |
| 4.7 | `apu_cli.py` | `validar_clave_existe` (de `llm_3`) |
| 4.8 | `apu_cli.py` | `ComandoSLASH` |
| 4.9 | `apu_cli.py` | `conectar_laboratorio`, `ahora_iso` |
| 4.85 | `apu_cli.py` | `Live`, `Columns`, `Text` (de `rich`) |
| 4.86 | `apu_cli.py` | `os` |
| 4.87 | `apu_builder.py` | `re` |
| 4.89 | `apu_guardrails.py` | `ComponenteAPU` |
| 4.91 | `apu_hooks.py` | `ComandoSLASH` |
| 4.92 | `apu_hooks.py` | `crear_borrador_db`, `ahora_iso` |
| 4.93 | `apu_repository.py` | `LlmBitacoraDB`, `ApuCorreccionDB`, `InsumoPendienteDB` |
| 4.95 | `apu_excel.py` | `Optional` |
| 4.82 | `apu_models.py` | `LlmBitacoraDB`, `ApuCorreccionDB`, `InsumoPendienteDB` |
| 4.83 | `apu_models.py` | `ComandoSLASH` |
| 4.84 | `apu_models.py` | `CalidadDato`, `FamiliaPerfil`, `ProcesoAcero` |

### 3.2 Código muerto

| # | Archivo | Código |
|---|---------|--------|
| 4.77 | `apu_hooks.py` | `before_tool()`, `after_tool()` — nunca se llaman |
| 4.78 | `apu_hooks.py` | `review()` — el CLI no tiene `/review` |
| 4.79 | `apu_hooks.py` | `verificar_pre_promocion()` — nunca se llama |
| 4.80 | `apu_cli.py` | `validar_borrador_existente` — no se llama desde el CLI |
| 4.81 | `apu_tools.py` | `BuscarInsumoArgs`, `ProponerInsumoNuevoArgs`, `ConsultarReferenciaTecnicaArgs` — nunca se construyen desde el LLM (no hay function calling) |
| 4.82 | `apu_repository.py` | `InsumoPendienteDB`, `LlmBitacoraDB`, `ApuCorreccionDB` — importados pero no usados |

### 3.3 Bugs latentes

| # | Archivo | Bug |
|---|---------|-----|
| 4.68 | `apu_repository.py` | ✅ **Corregido** |
| 4.90 | `apu_guardrails.py` | `Optional` no importado. `from __future__ import annotations` lo salva en runtime, pero `get_type_hints()` revienta |
| 4.16 | `apu_repository.py`, `apu_hooks.py` | Rutas de BD inconsistentes: el laboratorio usa `canonico_lab.db`, la verificación de promoción usa `costos_canonico.db` (producción) hardcodeada |
| 4.26 | `apu_cli.py` | `cargar_config()` solo lee `.secrets/.env`. Docstring dice que también lee variables del sistema, pero no es cierto |

### 3.4 Cosméticos

| # | Archivo | Detalle |
|---|---------|---------|
| 4.21 | `apu_excel.py` | Typo: `"Borrarador APU"` → `"Borrador APU"` |
| 4.23 | `apu_cli.py` | Regex de clave no acepta formatos como `CUAD-01` (2 dígitos) |
| 4.27 | `apu_cli.py` | Banner no menciona `/ayuda` |
| 4.53 | `apu_models.py` | `BorradorAPU` no tiene `borrador_codigo` en el payload, solo en nombre de archivo |

---

## Resumen por prioridad

| Prioridad | Cantidad | Ejemplos |
|-----------|----------|----------|
| 🔴 Crítico | 9 | Function calling, promoción no segura, bitácora duplicada, consultar_referencia_tecnica revienta |
| 🟡 Alto | 12 | RAG similitud, anti-outliers, guardrails de presupuesto, aprobar sin validación |
| 🟢 Medio | 18 | Comandos CLI faltantes, imports/código muerto, coherencia de validación, Excel |
| ⚪ Bajo | 6 | Cosméticos, tipografías, banner |

**Total pendientes: ~45 items**

---

*Documento generado para el laboratorio PU_LAB · C:\Pontem_dev\PU_LAB\docs\BACKLOG.md · 2026-12-20*