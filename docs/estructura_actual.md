# Estructura del Repositorio Laboratorio PU_LAB

> Ruta: `C:\Pontem_dev\PU_LAB\`  
> Fecha: 2026-12-20  
> Propósito: Laboratorio aislado de entrenamiento, curaduría y promoción de APU (Análisis de Precios Unitarios) y costos de construcción en México.  
> Base de pruebas: `canonico_lab.db` (clon aislado de `costos_canonico.db` del repo `costeo`).

---

## 1. Estructura de directorios

```
C:\Pontem_dev\PU_LAB\
├── README.md                      # Documentación principal del laboratorio
├── app_chat_apu.py                # App conversacional (Streamlit): chat con Apu y Tako
├── canonico_lab.db                # BD aislada de pruebas (clon de costos_canonico.db)
├── inspeccionar_bd.py             # Script de inspección de conteos y esquemas (CLI)
├── setup_lab.py                   # Script que clonó la BD y generó los 2 CSV de arranque
│
├── data/
│   ├── borradores/                # JSON de APU en estado borrador_ia / en_revision / aprobado
│   │   ├── BR-PRE-0023.json
│   │   └── BR-PRE-0061.json
│   ├── feedback/                  # Retroalimentación estructurada de revisiones humanas
│   │   └── FB-<borrador_id>.json
│   └── exports/                   # CSV de arranque (generados por setup_lab.py)
│       ├── conceptos_sin_apu.csv  # 13,703 conceptos activos sin APU (cola de borradores)
│       └── apus_similares.csv     # 6,561 APUs en 406 grupos de similitud (patrones de referencia)
│
├── docs/
│   ├── prompt_apu.md              # System prompt de Apu (Análisis de Precios Unitarios)
│   ├── prompt_tako.md             # System prompt de Tako (Takeoffs / cuantificación)
│   └── estructura_actual.md       # Este archivo: estructura del repo, directorio y SQL
│
├── scripts/
│   ├── crear_borrador.py          # Genera borrador JSON para un concepto sin APU (CLI)
│   ├── validar_apu.py             # Aplica guardias de vigilancia antes de aprobar (CLI)
│   ├── generar_borrador_con_ia.py # Genera borrador vía API key (OpenAI-compatible)
│   └── promocionar_apu.py         # Promueve un APU aprobado a la SQL canónica (pendiente de completar)
│
└── sql/
    ├── esquema_lab.sql            # Esquema de la BD de pruebas (copia del canónico)
    └── promocion_apu.sql          # Plantilla de promoción controlada a la BD canónica
```

---

## 2. Componentes principales

| Componente | Archivo | Rol |
|---|---|---|
| **Base de pruebas** | `canonico_lab.db` | SQLite aislada. Contiene conceptos, insumos, APUs, cuadrillas, equipos, precios y vistas de cálculo. Nunca se escribe directamente en producción desde aquí. |
| **App conversacional** | `app_chat_apu.py` | Interfaz web (Streamlit) con chat para Apu y Tako. Se usa desde el navegador, sin comandos de terminal. |
| **Prompts del sistema** | `docs/prompt_apu.md`, `docs/prompt_tako.md` | Instrucciones para los especialistas de IA: Apu arma APUs, Tako cuantifica takeoffs. |
| **CSV de arranque** | `data/exports/` | `conceptos_sin_apu.csv` (cola de trabajo) y `apus_similares.csv` (patrones/plantillas por rubro). |
| **Scripts de apoyo** | `scripts/` | Crear borradores, validar con guardias, generar vía IA por API key, promocionar a SQL canónica. |
| **SQL de laboratorio** | `sql/` | Esquema de la BD de pruebas y plantilla de promoción a producción. |

---

## 3. Estructura actual de la base de datos SQL (`canonico_lab.db`)

La BD es una copia del esquema canónico v1.4 (2026-12-17) del repo `costeo`. Región: CHIHUAHUA. Moneda: MXN. IVA no incluido.

### 3.1. Tablas principales

| Tabla | Descripción |
|---|---|
| `esquema_meta` | Versión del esquema, fecha, moneda, región, año de costos. |
| `migracion_log` | Registro de cargas/migraciones masivas con conteos. |
| `conceptos` | Catálogo maestro de conceptos de obra: clave, descripción, unidad, jerarquía (`nivel_1`…`nivel_4`, `paquete`), precio manual, precio publicado, procedencia, notas. |
| `concepto_alias` | Alias de conceptos para deduplicación (concepto canonico ↔ alias). |
| `insumos` | Catálogo de recursos: materiales, mano de obra, equipo, auxiliar, servicio, salario, otro. Con clave, descripción, tipo, unidad, familia, subfamilia. |
| `insumo_alias` | Alias normalizados de insumos hacia su insumo canonico con factor de presentación. |
| `insumo_precios` | Precios históricos con vigencia (`fecha_vigencia_desde`, `fecha_vigencia_hasta`). |
| `categorias_mo` | Categorías de mano de obra: salario base diario, FASAR, horas de jornada. |
| `cuadrillas` | Cuadrillas de mano de obra con composición de categorías y % herramienta menor. |
| `cuadrilla_integrantes` | Miembros de cada cuadrilla (categoría + cantidad). |
| `equipos` | Definición de equipos: valor adquisición, rescate, vida útil, tasas de interés/seguro/mantenimiento. |
| `equipo_consumos` | Consumos por hora de equipos (diésel, lubricante, energía). |
| `equipo_operaciones` | Operación de equipos con cuadrillas. |
| `apus` | APUs (Análisis de Precios Unitarios) versionados por concepto o insumo auxiliar. Porcentajes de indirecto, financiamiento y utilidad. |
| `apu_lineas` | Líneas del APU: insumo + cantidad o rendimiento + desperdicio. Soporta modo `cantidad` o `rendimiento`. |
| `canceleria_items` | Partidas de cancelería con detalle técnico (ventanas, puertas, medidas, precios). |

### 3.2. Vistas de cálculo (públicas para consumo)

Estas vistas leen el precio vigente y calculan en caliente, sin duplicar datos:

| Vista | Qué devuelve |
|---|---|
| `v_insumo_precio_actual` | Precio vigente más reciente por insumo (cubre fecha actual). |
| `v_insumos_canonicos` | Insumos canonicos con su precio vigente. |
| `v_insumos_sin_precio` | Canonicos sin precio vigente (cola de cotización). |
| `v_cuadrilla_detalle` | Desglose de cada cuadrilla con categorías y costo por jornada. |
| `v_cuadrilla_costo_jornal` | Costo jornal bruto, herramienta menor, costo jornal y costo hora por cuadrilla. |
| `v_equipo_costo_hora` | Costo horario de equipos (cargos fijos + consumos + operación). |
| `v_insumo_costo_base` | Costo unitario resuelto por tipo de insumo (material, mano de obra, equipo, servicio). |
| `v_apu_costo_expandido` | Expansión recursiva de auxiliares para calcular costo directo completo. |
| `v_apu_linea_costo` | Cada línea de APU valuada con su costo unitario e importe. |
| `v_apu_subtotales` | Subtotales por tipo (materiales, mano de obra, equipos, auxiliares, servicios, otros) y costo directo. |
| `v_apu_resumen` | Resumen del APU con indirectos, financiamiento, utilidad y precio unitario calculado. |
| `v_concepto_pu` | Precio unitario del concepto con origen (publicado, APU, manual, sin precio). |
| `v_concepto_alias` | Alias de conceptos con su clave canonica. |

### 3.3. Modelo de datos (cadena de cálculo)

```
CONCEPTO (clave, descripción, unidad, paquete, nivel_1..nivel_4)
    │
    └──► APU (versionado, es_vigente, indirectos, financiamiento, utilidad)
            │
            └──► APU_LINEAS (insumo_id, modo_cantidad, cantidad / rendimiento, factor_desperdicio)
                    │
                    ├── material     → insumo_precios (precio vigente)
                    ├── mano_obra    → cuadrillas → categorías_mo → salario + FASAR
                    ├── equipo       → equipos → costo horario (cargos fijos + consumos + operación)
                    ├── auxiliar     → APU recursivo (sub-análisis)
                    ├── servicio     → insumo_precios
                    └── otro         → precio manual
```

**Fórmula del PU (documentada en `v_apu_resumen`):**

```
CD  = costo directo (suma de líneas valuadas)
CI  = CD * (pct_indirecto_campo + pct_indirecto_oficina)
S1  = CD + CI
FIN = S1 * pct_financiamiento
S2  = S1 + FIN
UT  = S2 * pct_utilidad
PU  = S2 + UT
```

### 3.4. Conteos actuales de `canonico_lab.db`

| Métrica | Valor |
|---|---:|
| Conceptos activos | 20,726 |
| Conceptos con APU vigente | 7,023 |
| Conceptos **sin APU** | **13,703** |
| APUs (versiones) | 7,023 |
| Líneas de APU | 26,449 |
| Insumos | 27,554 |
| Precios de insumos | 27,132 |
| Cuadrillas | 91 |
| Categorías de MO | 33 |
| Equipos | 85 |
| Conceptos alias | 189 |
| Ítems de cancelería | 102 |

---

## 4. Ciclo de vida del APU en el laboratorio

```
borrador_ia  →  en_revision  →  aprobado  →  promovido (a SQL canónica)
                        └─→  rechazado
```

- **`borrador_ia`**: Generado por Apu (o Tako + Apu) a partir de un concepto sin APU, usando el catálogo real y APU similares como referencia.
- **`en_revision`**: El ingeniero revisa y anota feedback estructurado (`qué cambió`, `qué no cambia`, `qué falla`).
- **`aprobado`**: Pasó las guardias de vigilancia (unidades, comparación vs. vecinos, trazabilidad de insumos). Listo para promover.
- **`rechazado`**: Descartado. Puede regenerarse con correcciones.
- **`promovido`**: Ingresado en la base canónica (`costos_canonico.db` de `costeo`) mediante script de promoción controlado.

---

## 5. Reglas clave del modelo SQL

- **Unidades y rendimiento**: `rendimiento` = unidades de concepto producidas por una unidad de recurso (ej. 12 m²/jor). La cantidad de recurso por unidad de concepto es `1/rendimiento`.
- **Factor de desperdicio**: decimal (0.05 = 5%), se aplica sobre la cantidad base.
- **Precios sin IVA**: todos los costos son netos, moneda MXN, región CHIHUAHUA.
- **Precio vigente**: las vistas leen siempre el precio más reciente cuya vigencia cubre la fecha actual. No hay triggers de recálculo; el cambio de un insumo se propaga automáticamente en la siguiente consulta.
- **Solo lectura en consumo**: los repositorios consumidores consultan vistas; no escriben en la BD canónica.

---

## 6. ¿Cómo promover a la SQL canónica?

1. El borrador debe estar en estado `aprobado` (tras pasar `scripts/validar_apu.py` y el feedback humano).
2. Ejecutar `sql/promocion_apu.sql` (plantilla) o `scripts/promocionar_apu.py` contra `C:\Pontem_dev\costeo\costos_canonico.db`.
3. Nunca promover un `borrador_ia` directamente: debe pasar por `en_revision → aprobado` y pasar las guardias de vigilancia.

---

*Documento generado para el laboratorio PU_LAB · C:\Pontem_dev\PU_LAB\docs\estructura_actual.md · 2026-12-20*
