# PU_LAB — Repositorio laboratorio de APU (Análisis de Precios Unitarios)

> **Repositorio de prueba aislado** para entrenar, curar y promover APUs antes de tocar la base canónica de producción.  
> Ruta: `C:\Pontem_dev\PU_LAB\`  
> Base de pruebas: `canonico_lab.db` (copia isolada de `costos_canonico.db` del repo `costeo`).  
> Estado: laboratorio / staging de ingeniería de costos · versión 1.0 · 2026-12-17

---

## 0. Entorno virtual (venv)

Las dependencias del laboratorio están fijadas en `requirements.txt` (Python 3.12):

- `streamlit`, `pandas`, `numpy`
- `requests`, `pydantic`
- `openpyxl`, `rich`, `prompt_toolkit`
- `ezdxf`

Para crear o actualizar el entorno virtual del proyecto (`.venv` local, ignorado por git):

```powershell
cd C:\Pontem_dev\PU_LAB
.\crear_venv.bat
```

Equivalente manual:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Los lanzadores `iniciar_laboratorio.bat`, `apu_headless.bat` y `lain_headless.bat` usan automáticamente `.venv\Scripts\python.exe` si existe (si no, caen a `python` del sistema).

Para abrir el laboratorio con doble clic o desde consola:

```powershell
C:\Pontem_dev\PU_LAB\iniciar_laboratorio.bat
```

`iniciar_laboratorio.bat` abre el navegador automáticamente (`headless = false` en `.streamlit/config.toml`). Si el laboratorio ya está corriendo en `http://localhost:8501`, detecta el servidor activo y solo abre el navegador en esa URL.

Para ejecutar comandos manualmente con el venv:

```powershell
.\.venv\Scripts\python.exe -m streamlit run apps\laboratorio_app.py
.\.venv\Scripts\python.exe -m src.apu_headless info
.\.venv\Scripts\python.exe -m src.lain_headless info
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

---

## 1. ¿Qué es este repo y por qué existe

Este es un **pequeño repositorio laboratorio**, separado de producción, con su **propia base de datos de pruebas** (`canonico_lab.db`). Su propósito es iterar de forma segura y rápida sobre el ciclo de generación de APUs:

> **generar borrador → revisar qué cambia y qué falla → vigilar → promover lo bueno a la SQL canónica**

Es decir, un ciclo de **curaduría y promoción de conocimiento** (un *staging* de costos). Cada APU revisado y aprobado que se promueve a la base canónica hace que el sistema tenga que "inventar menos" en el próximo presupuesto: conceptos iguales o muy parecidos ya existen como APUs validados y solo hay buscar, adaptar o confirmar.

> **Regla de oro:** nunca se escribe directamente en la BD viva de producción (`C:\Pontem_dev\costeo\costos_canonico.db`). Todo se ensaya primero aquí.

---

## 2. Origen de los datos

La base de pruebas `canonico_lab.db` es una **copia clonada** de la BD canónica de `costeo` (`costos_canonico.db`, esquema v1.4, fecha 2026-12-17), región CHIHUAHUA, moneda MXN, IVA no incluido.

Conteos de la BD clonada (activos):

| Tabla / métrica | Cantidad |
|---|---:|
| Conceptos | 20,726 |
| Conceptos con APU vigente | 7,023 |
| Conceptos **sin APU** | **13,703** |
| APUs (versiones) | 7,023 |
| Líneas de APU | 26,449 |
| Insumos | 27,554 |
| Precios de insumos | 27,132 |
| Cuadrillas | 91 |
| Categorías de MO | 33 |
| Equipos | 85 |

Cadena de datos del modelo canónico:

```
CATÁLOGO ──► INSUMOS ──► APU ──► PU
(lista de   (material,  (concepto +  (precio
precios)    MO, equipo) su desglose) unitario)
```

- **Conceptos**: partida de obra con clave, descripción, unidad, jerarquía (`nivel_1`…`nivel_4`, `paquete`).
- **APU**: análisis de precio unitario de un concepto; desglose en líneas (material, mano de obra/cuadrilla, equipo, herramienta, auxiliar, servicio).
- **PU**: precio unitario calculado por vistas desde el APU (no se duplica).

---

## 3. Los dos CSV de arranque (listos para usar)

Se generaron automáticamente al clonar la base y se encuentran en `data/exports/`.

### 3.1 `conceptos_sin_apu.csv` — conceptos sin APU ni insumos

Listado de los **13,703 conceptos activos que no tienen APU vigente**. Son los candidatos naturales a que el sistema arme un **borrador de APU**.

Columnas principales:
- `concepto_clave`, `concepto_descripcion`, `concepto_unidad`
- `paquete`, `nivel_1`, `nivel_2`, `nivel_3`, `nivel_4` (jerarquía de obra)
- `aplicacion`, `procedencia`
- `precio_unitario_manual`, `precio_unitario_publicado`, `origen_precio`
- `pu_actual` (PU que se usa hoy, normalmente manual o publicado)

Uso típico: este CSV es la **cola de trabajo** del borrador IA. Cada fila es un concepto para el cual se debe generar un desglose propuesto (materiales, cuadrilla/MO, equipo, herramientas, cantidades/rendimientos).

### 3.2 `apus_similares.csv` — APUs similares (patrones de referencia)

Listado de **6,561 APUs agrupados en 406 grupos de similitud** dentro del mismo rubro (`nivel_1`) y con descripción afín (misma familia de tokens). Sirven como **patrones/plantilla** al armar borradores de conceptos nuevos.

Columnas principales:
- `nivel_1`, `grupo_tokens` (clave del grupo de similitud)
- `concepto_clave`, `concepto_descripcion`, `concepto_unidad`, `paquete`, `nivel_2`
- `apu_codigo`, `apu_nombre`, `apu_version`, `region`
- `costo_directo`, `apu_precio_unitario`
- desglose por tipo: `materiales`, `mano_obra`, `equipos`, `auxiliares`, `servicios`, `otros`
- `total_apus_en_grupo` (cuántos APUs comparten ese patrón)

Uso típico: al proponer un APU para un concepto sin coincidencia exacta, se busca aquí el grupo más parecido y se reutiliza su estructura de cuadrilla, unidad y criterio de aplicación (lo que "no cambia"), adaptando solo las cantidades o insumos que difieran.

---

## 4. Ciclo de vida del APU (staging de costos)

Cada intento de APU nuevo para un concepto sin match o marcado para crear se guarda como **borrador** con este ciclo de vida:

```
borrador_ia  →  en_revision  →  aprobado  →  promovido  (a SQL canónica)
                        └─→  rechazado
```

| Estado | Significado |
|---|---|
| `borrador_ia` | Generado automáticamente por el sistema/IA, aún no revisado por un humano. |
| `en_revision` | Un revisor humano está examinando el desglose, cantidades, precios y coherencia. |
| `aprobado` | Revisado y validado; listo para promover a la base canónica. |
| `rechazado` | Descartado; no se promoverá. Puede regenerarse con correcciones. |
| `promovido` | Ya ingresado en la SQL canónica (`costos_canonico.db` de `costeo`) mediante el script de promoción controlado. |

### 4.1 Formato del borrador (`data/borradores/`)

Cada borrador se guarda como JSON (o fila en tabla `apu_borrador`) con, al menos:

```json
{
  "borrador_id": "BR-20261217-001",
  "concepto": {
    "clave": "PRE-0023",
    "descripcion": "CONST. DE POZO DE VISITA COMUN HASTA 1.60MTS ...",
    "unidad": "PZA",
    "paquete": "ACABADOS",
    "nivel_1": "ACABADOS",
    "cantidad": 1
  },
  "origen": "concepto_sin_apu",
  "estado": "borrador_ia",
  "creado_en": "2026-12-17T09:00:00",
  "desglose_propuesto": [
    {
      "orden": 1,
      "tipo": "material",
      "insumo_clave": "MAT-CEMENTO",
      "insumo_descripcion": "Cemento gris",
      "unidad": "kg",
      "modo_cantidad": "cantidad",
      "cantidad": 35.0,
      "factor_desperdicio": 0.05,
      "procedencia_insumo": "match_exacto_catalogo",
      "notas": ""
    },
    {
      "orden": 2,
      "tipo": "mano_obra",
      "cuadrilla_clave": "MOCU-029",
      "rendimiento": 12.0,
      "unidad_rendimiento": "m2/jor",
      "procedencia_insumo": "analogo",
      "notas": "ajustar rendimiento de 18 a 12 m2/jor"
    }
  ],
  "totales_estimados": {
    "materiales": 0,
    "mano_obra": 0,
    "equipos": 0,
    "costo_directo": 0,
    "pu_estimado": 0
  },
  "feedback": null
}
```

Campos clave de trazabilidad de cada insumo:
- `procedencia_insumo`: `match_exacto_catalogo` | `analogo` | `estimado_faltante` — de dónde salió cada insumo.
- `factor_desperdicio`: merma sobre la cantidad (0.05 = 5%).
- `modo_cantidad`: `cantidad` (consumo directo por unidad de concepto) o `rendimiento` (unidades de concepto por unidad de recurso; la cantidad = 1/rendimiento).

### 4.2 Registro de cambios y fallos (`data/feedback/`)

Cuando se revisa un borrador, la retroalimentación humana se registra de forma estructurada (no se pierde en el chat):

| Bloque | Qué registrar | Ejemplo |
|---|---|---|
| **Qué cambió y por qué** | Modificación concreta con justificación | *se cambió la cuadrilla de MOCU-029 a MOCU-045* |
| **Qué no cambia** | Núcleo técnico que ya quedó bien (patrón a conservar) | *estructura de cuadrilla, unidad PZA, criterio de aplicación* |
| **Qué está fallando** | Etiqueta de tipo de fallo | `unidad_incompatible`, `rendimiento_irreal`, `insumo_inexistente`, `alcance_incompleto`, `costo_atipico` |

Tipos de fallo sugeridos (etiquetar al menos uno):
- `unidad_incompatible` — unidad del concepto vs. del insumo no tiene sentido físico.
- `rendimiento_irreal` — rendimiento fuera de rango (p. ej. 18 → 12 m²/jor).
- `insumo_inexistente` — no hay insumo/cuadrilla real en el catálogo.
- `alcance_incompleto` — falta colocación, acarreo, retiro, etc.
- `costo_atipico` — PU o costo directo muy alejado de conceptos vecinos.

---

## 5. Vigilancia antes de aprobar o promover

Antes de dar por bueno un APU —y sobre todo antes de meterlo a la SQL canónica— se aplican revisiones automáticas que actúan como **guardia**:

1. **Coherencia de unidades y cantidades:** las cantidades por unidad de concepto tienen sentido físico (no infladas ni invertidas).
2. **Comparación contra vecinos / medianas:** se contrasta el costo directo o el PU resultante contra conceptos parecidos del mismo rubro (`nivel_1`) para detectar saltos bruscos (análogo a la guardia de outliers de `constructor.py`).
3. **Insumos completos y trazables:** cada renglón apunta a un insumo/cuadrilla real o tiene marcado explícitamente qué falta cotizar (`estimado_faltante`).

Solo si pasa estas guardias pasa de `en_review` a `aprobado`.

---

## 6. Promoción a la SQL canónica

El efecto de aprendizaje real ocurre cuando los APUs **aprobados** se promueven a la base canónica mediante un **script de promoción controlado**, nunca de forma automática sin filtro:

1. Se revisa el borrador aprobado.
2. El script de promoción escribe el concepto/APU/líneas en `costos_canonico.db` (producción) —o en una rama de pruebas si aún no se confía.
3. Al entrar a la canónica, el `Matcher` y la búsqueda de candidatos ya los encuentran como conceptos/APUs existentes.
4. En el siguiente presupuesto, conceptos iguales o parecidos ya no requieren armarse desde cero: se busca, adapta o confirma.
5. Con el tiempo, el sistema pasa de **crear APUs nuevos** a **reutilizar APUs validados**, concentrando la atención solo en casos realmente nuevos o atípicos.

> La promoción es manual/controlada: un revisor confirma y ejecuta el script; nunca se promueve un `borrador_ia` directamente.

> **Fase 2 — bandeja staging SQL:** los borradores `aprobado` se envían primero a `costos_staging.db` (`promover-staging`, tabla `propuesta_costeo`, idempotente por `(borrador_codigo, payload_hash)`). Esa bandeja nunca escribe en `costos_canonico.db`: Costeo revisa e importa desde ahí. La promoción directa `promover --confirmar` queda como ruta legacy / solo uso interno del laboratorio.

---

## 7. Estructura del repositorio

```
C:\Pontem_dev\PU_LAB\
├── README.md                      # este archivo
├── canonico_lab.db                # BD aislada de pruebas (clon de costos_canonico.db)
├── setup_lab.py                   # script que clonó la BD y generó los 2 CSV
├── inspeccionar_bd.py             # script de inspección de conteos y esquemas
├── data/
│   ├── borradores/                # JSON de APU en estado borrador_ia / en_revision
│   ├── feedback/                  # retroalimentación estructurada de revisiones
│   └── exports/                   # CSV de arranque
│       ├── conceptos_sin_apu.csv  # 13,703 conceptos sin APU (cola de borradores)
│       └── apus_similares.csv     # 6,561 APUs en 406 grupos de similitud (patrones)
├── sql/
│   ├── esquema_lab.sql            # esquema de la BD de pruebas (copia del canónico)
│   └── promocion_apu.sql          # script/template de promoción a la BD canónica
├── scripts/
│   ├── crear_borrador.py          # genera un borrador JSON para un concepto sin APU
│   ├── validar_apu.py             # aplica las guardias de vigilancia antes de aprobar
│   └── promocionar_apu.py         # promueve un APU aprobado a la SQL canónica
└── docs/                          # notas adicionales, prompt de IA, reglas de validación
```

---

## 8. Cómo empezar (flujo operativo recomendado)

1. **Revisar la cola de trabajo:** abrir `data/exports/conceptos_sin_apu.csv` y elegir un concepto (o un paquete/rubro) para el cual generar un borrador.
2. **Buscar patrón:** consultar `data/exports/apus_similares.csv` por el mismo `nivel_1` y ver si hay un APU similar que sirva de plantilla (copiar su estructura de cuadrilla, unidad y criterio de aplicación).
3. **Crear borrador:** usar `scripts/crear_borrador.py <clave_concepto>` para generar el JSON en `data/borradores/` con estado `borrador_ia`.
4. **Revisar:** un humano pasa el borrador a `en_revision`, anota qué cambió, qué no cambia y qué falla, y guarda el feedback en `data/feedback/`.
5. **Validar:** ejecutar `scripts/validar_apu.py` (unidades, comparación vs. vecinos, trazabilidad de insumos). Si pasa, pasa a `aprobado`.
6. **Promover:** ejecutar `scripts/promocionar_apu.py` para llevar el APU aprobado a la base canónica de `costeo` (bajo confirmación explícita).

---

## 9. Variables de entorno y conexión

La BD de pruebas es SQLite local, por lo que no requiere servidor. Para consultarla desde Python:

```python
import sqlite3
con = sqlite3.connect(r"C:\Pontem_dev\PU_LAB\canonico_lab.db")
```

Si se quiere consumir la API read-only del repo `costeo` (solo lectura, nunca escribir en producción):

```powershell
setx PONTEM_COSTOS_DB "C:\Pontem_dev\costeo\costos_canonico.db"
pip install -e C:\Pontem_dev\costeo
```

```python
from pontem_costos import consultas_sql as q
q.buscar("muro de block 15 cm", limite=10)
q.obtener_apu("40-1730")
```

---

## 10. Notas importantes

- `canonico_lab.db` es una **copia de pruebas**. Los cambios hechos aquí no afectan a producción hasta que se ejecute la promoción controlada.
- Los precios son **MXN, sin IVA**, región **CHIHUAHUA**.
- El **rendimiento** se define como unidades de concepto producidas por una unidad de recurso (p. ej. 12 m²/jor); la cantidad de recurso por unidad de concepto es `1/rendimiento`.
- El `factor_desperdicio` es decimal (0.05 = 5%).
- Nunca promover un borrador en estado `borrador_ia` directamente: debe pasar por `en_revision` → `aprobado` y pasar las guardias de vigilancia.

---

*Repositorio laboratorio de APU — PONTEM · C:\Pontem_dev\PU_LAB · 2026-12-17*

---

## 11. El equipo del laboratorio: Apu, Tako y Lain

El laboratorio funciona con tres especialistas, cada uno con su propio system prompt en `docs/`:

| Especialista | Rol | Archivo de prompt | Qué produce |
|---|---|---|---|
| **Apu** | Análisis de Precios Unitarios | `docs/prompt_apu.md` | Estructura del precio unitario: materiales, mano de obra/cuadrilla, equipo, herramienta, auxiliares, rendimientos y supuestos, listos para revisión y promoción. |
| **Tako** | Takeoffs / cuantificación | `docs/prompt_tako.md` | Volúmenes, áreas, piezas y cantidades por concepto, con criterios de medición y alertas de falta de información. |
| **Lain** | Generación de DXF a partir de prompts | `docs/prompt_lain.md` | Dibujos DXF válidos con capas, bloques, textos y cotas; supuestos y alertas de revisión, sin precios ni costos. |

### Flujo operativo recomendado

1. **Tako** recibe el alcance/planos/listado y devuelve la cuantificación por concepto (`cantidad`, `unidad`, `criterio_medicion`, `requiere_revision`).
2. **Apu** recibe el concepto, su unidad, las cantidades de Tako y las referencias del catálogo (`canonico_lab.db` + `apus_similares.csv`) y devuelve el borrador de APU en JSON (`componentes`, `supuestos`, `alertas`, `es_estimado`, `requiere_revision`).
3. **Lain** convierte instrucciones de dibujo en DXF mediante `ezdxf`, sin tocar costos ni la base canónica.
4. El ingeniero revisa en `data/borradores/` y anota feedback en `data/feedback/` (`qué cambió`, `qué no cambia`, `qué falló`).
5. `scripts/validar_apu.py` aplica las guardias (unidades, comparación vs. vecinos, trazabilidad).
6. Si pasa, se promueve a la SQL canónica con `sql/promocion_apu.sql`.

> Ninguno de los especialistas modifica la base canónica por su cuenta. Solo generan borradores; el humano y el script de validación deciden qué se aprueba y qué se promueve.

---

## 12. Arranque del CLI conversacional (Apu + Tako + Lain)

El manejo del laboratorio se hace desde la terminal con un CLI interactivo estilo OpenCode. La única interfaz Streamlit separada es el módulo de cancelería paramétrica (`apps/canceleria_app.py`), que no usa LLM ni mezcla el flujo del agente Apu.

### 12.1 Configurar la API key (una sola vez)

Edita el archivo `C:\Pontem_dev\PU_LAB\.secrets\PONTEM_API_KEY` y pega tu clave de API (sin comillas, solo el texto):

```
tu_api_key_real_aqui
```

También puedes ajustar `PONTEM_BASE_URL` y `PONTEM_MODEL` si usas un endpoint diferente al de OpenAI. El CLI lee estos valores automáticamente desde `.secrets/` al iniciar.

### 12.2 Lanzar el CLI

Desde PowerShell, dentro de la carpeta del laboratorio:

```powershell
cd C:\Pontem_dev\PU_LAB
python src\apu_cli.py
```

Al iniciar verás el banner con el modelo y el endpoint configurados.

### 12.3 Comandos slash disponibles

Escribe `/ayuda` dentro del CLI para ver la lista completa. Principales:

| Comando | Qué hace |
|---|---|
| `/apu <concepto> [unidad] [alcance]` | Genera borrador de APU con Apu (RAG + herramientas + guardrails) |
| `/tako <instrucción>` | Modo Tako: cuantificación de takeoffs |
| `/buscar <texto>` | Busca insumo/cuadrilla/equipo en el catálogo (solo lectura) |
| `/ref <tabla> <consulta>` | Consulta referencia técnica en `canonico_lab.db` (`v_concepto_rendimientos_ref`, `v_receta_componentes`, `rendimientos_referencia`, `v_elementos_pesos_insumos`) |
| `/matriz` | Muestra tabla de componentes del borrador activo |
| `/revisar [código]` | Revisión legible con descripción completa, cantidades, notas, supuestos y alertas |
| `/diff` | Vista de diferencias IA vs revisión humana |
| `/exportar [archivo.xlsx]` | Exporta borrador activo a Excel |
| `/importar <archivo.xlsx> [revisado_por]` | Importa Excel revisado y registra deltas en `apu_correccion` |
| `/pendientes [código]` | Lista insumos temporales pendientes de asignar clave oficial |
| `/resolver <id_temporal> <clave>` | Asigna una clave oficial a un insumo pendiente y actualiza el borrador |
| `/aprobar` | Aprueba borrador activo (pide nombres de revisor y aprobador) |
| `/promover` | Marca como promovido (requiere confirmación explícita) |
| `/lista` | Lista borradores en `laboratorio_apu.db` |
| `/ver <código>` | Carga un borrador existente como activo |
| `/salir` | Sale del CLI |

### 12.3 Flujo rápido desde el CLI

```
/apu PRE-0023 m2 suministro_colocacion
/matriz
/diff
/exportar revisado.xlsx
/importar revisado.xlsx ingeniero
/aprobar
/promover
```

---

## 13. Sincronización con la canónica y lote Grupo C

```powershell
cd C:\Pontem_dev\PU_LAB
python setup_lab.py
```

Regenera `canonico_lab.db` (solo lectura), `data/exports/apus_similares.csv` (22,170 APUs vigentes sin columnas financieras), `data/exports/conceptos_sin_apu.csv` y `data/exports/cola_grupo_c.csv` (862 conceptos: 742 CONSOLIDADO 2026 + 120 ACUEDUCTO CUCHILLO II TRAMO 3).

Para generar borradores del lote sin promover a producción:

```powershell
python scripts\generar_lote_grupo_c.py --limite 3 --concurrencia 2 --reanudar
```

El oráculo silencioso valúa cada borrador en Python (fuera del LLM), asigna semáforo VERDE/AMARILLO/ROJO y exporta `data/exports/revision_lote_grupo_c.xlsx`.

## 14. Módulo de cancelería paramétrica (sin LLM)

Paquete separado `src/canceleria/` (modelo WLS, auditoría, APU y exportador Excel) con interfaz Streamlit:

```powershell
cd C:\Pontem_dev\PU_LAB
python -m streamlit run apps\canceleria_app.py
```

- Pestaña **Auditoría de cotizaciones**: 102 partidas de 9 folios desde `canonico_lab.db → canceleria_items`, filtros, banderas y validación de subtotales PDF ±$0.05 MXN.
- Pestaña **Simulador de partida y APU**: precio paramétrico WLS por grupo técnico exacto, rango ±10%, desglose APU editable con jornales de referencia de `v_cuadrilla_costo_jornal` y descarga de Excel de 4 hojas (Resumen, Catálogo 102 Partidas, Paramétrico por Grupo, Calculadora APU).

## 15. Front end del laboratorio (Apu + Tako + Lain)

Interfaz Streamlit principal con selector de los tres asistentes:

```powershell
cd C:\Pontem_dev\PU_LAB
python -m streamlit run apps\laboratorio_app.py
```

- **Apu (foco principal)**: generar borradores desde lenguaje natural, revisar matriz de componentes, supuestos/alertas, insumos pendientes (`/resolver`), validación de guardrails, aprobar/rechazar, bitácora/diff, exportar/importar Excel, **enviar a staging SQL Fase 2** (`costos_staging.db`, idempotente, con vista de propuestas registradas) y promoción directa legacy con confirmación explícita. Incluye pestaña de consulta de catálogo sin precios y **Captura manual**: escribes insumos en texto libre (`0.5 m3 concreto f'c=250`), el sistema los normaliza contra insumos/cuadrillas/equipos/APUs/AUX y puedes crear un borrador manual o agregarlos a un borrador existente.
- **Flujo de revisión asistida en Apu**: Apu intenta y presenta el borrador; en «Editar y normalizar» ves las fallas detectadas, puedes editar la matriz directamente, pedir a Apu que normalice un componente contra el catálogo y, si no existe el insumo, crearlo en la cola pendiente (`id_temporal`) y asignarlo al componente.
- **Tako**: cuantificación de takeoffs desde el prompt del especialista.
- **Lain**: generación de **esquemas y detalles técnicos DXF** desde prompts. Lain devuelve código Python `ezdxf` validado, lo ejecuta localmente y entrega el `.dxf` (R2010, mm 1:1, capas ISO 13567) con vista previa SVG, resumen de capas/entidades/bbox y descarga del código fuente y del DXF. Usa `docs/prompt_lain.md` y el paquete `src/lain/`.

## 16. Contrato CLI local para otros repos (`apu_headless`)

**Contrato completo:** [`docs/CONTRATO_CLI_APU.md`](docs/CONTRATO_CLI_APU.md)  
**Implementación:** `src/apu_headless.py` (CLI) y `src/apu_service.py` (fachada local).  
**Wrapper Windows:** `apu_headless.bat`.

Es una entrada **100% local** (sin Streamlit, sin servidor propio, sin HTTPS) para que `presupuestos`, `Presupuestos-excel`, `presupuestos-vbs` u otros front ends generen/consulten borradores APU y presenten el resultado en su propia interfaz.

### 16.1 Invocación

Desde `C:\Pontem_dev\PU_LAB`:

```powershell
python -m src.apu_headless <comando> [opciones]
```

Desde cualquier otro directorio (el script resuelve rutas absolutas y agrega `PU_LAB` a `sys.path`):

```powershell
python C:\Pontem_dev\PU_LAB\src\apu_headless.py <comando> [opciones]
C:\Pontem_dev\PU_LAB\apu_headless.bat <comando> [opciones]
```

La configuración LLM se lee exclusivamente de `C:\Pontem_dev\PU_LAB\.secrets\.env` (`PONTEM_API_KEY`, `PONTEM_BASE_URL`, `PONTEM_MODEL`). La API key nunca se pasa por argumento ni se imprime.

### 16.2 Respuesta JSON (stdout)

**stdout** contiene un único documento JSON UTF-8; el progreso (`[tool] ...`) y los diagnósticos van a **stderr**.

```json
{
  "schema_version": "1.0",
  "comando": "normalizar",
  "ok": true,
  "exit_code": 0,
  "data": { "texto": "0.5 m3 concreto f'c=250", "total": 5, "candidatos": [] },
  "errores": [],
  "advertencias": []
}
```

Si falla: `ok=false`, `data=null` y `errores=[{"codigo": "...", "mensaje": "...", "detalle": ...}]`.

### 16.3 Códigos de salida

| Código | Significado |
|---|---|
| `0` | OK |
| `1` | Error interno / exportación / promoción |
| `2` | Entrada inválida, JSON inválido, falta API key, confirmación requerida |
| `3` | Validación / guardrail / insumo pendiente / estado no editable |
| `4` | Error del LLM o conexión con el proveedor |
| `5` | No encontrado (borrador, archivo) |

Códigos de error principales: `entrada_invalida`, `sin_api_key`, `no_encontrado`, `validacion`, `guardrail`, `llm_error`, `estado_invalido`, `confirmacion_requerida`, `exportacion`, `promocion`, `staging_no_configurado`, `staging_prohibido`, `staging_error`, `error_interno`, `io_error`.

### 16.4 Comandos disponibles

| Comando | Entrada | Devuelve en `data` |
|---|---|---|
| `info` | — | Estado local: rutas, comandos, LLM configurado, conteos de canónica (sin secretos) |
| `generar` | `--concepto` (req), `--unidad` (def. `m2`), `--alcance` (`ambiguo`/`suministro_colocacion`/`suministro`), `--clave-concepto`, `--sesion-id` | `borrador_codigo`, `estado`, `clave_concepto`, `confianza_global`, `componentes`, `payload`, `alertas`, `supuestos`, `advertencias` |
| `normalizar` | `--texto` (req), `--tipo` opcional, `--limite` (def. 8) | `candidatos` sin precios: `clave`, `descripcion`, `tipo`, `unidad`, `fuente`, `coincidencia` |
| `normalizar-lineas` | `--texto` (multilínea) o `--archivo`, `--limite-por-linea` | `lineas[]` con `linea_original`, `cantidad`, `unidad`, `descripcion`, `candidatos[]` |
| `crear-manual` | request JSON (`concepto`, `unidad`, `componentes[]`, ...) | `borrador_codigo`, `clave_concepto`, `componentes`, `payload` |
| `obtener` | `--borrador` (req), `--sin-pendientes` | Metadatos del borrador, `payload` y `pendientes[]` |
| `listar` | `--estado` opcional, `--limite` (def. 50) | `total`, `borradores[]` (resumen) |
| `validar` | `--borrador` (req) | `valido`, `bloqueos[]`, `advertencias[]`, `pre_promocion{puede_promover, errores[], advertencias[]}` |
| `editar-componentes` | request JSON: `borrador_codigo`, `componentes[]`, `actor` | `componentes`, `payload`; valida Pydantic y registra diff |
| `agregar-componentes` | request JSON: `borrador_codigo`, `componentes[]`, `actor` | `agregados`, `total_componentes`, `payload` |
| `crear-insumo-faltante` | request JSON: `descripcion`, `unidad`, `tipo`, `borrador_codigo` opcional, `justificacion`, `actor` | `id_temporal`, `estado`, `mensaje` (cola pendiente) |
| `resolver-pendiente` | `--id-temporal`, `--clave-oficial`, `--estado` (`aprobado`/`fusionado`/`descartado`) | `id_temporal`, `clave_oficial`, `payload_actualizado` |
| `aprobar` | `--borrador`, `--revisado-por` (def. `USUARIO`), `--aprobado-por` (def. `USUARIO`) | Resultado de aprobación (valida guardrails) |
| `rechazar` | `--borrador`, `--motivo`, `--actor` | `estado=rechazado` |
| `exportar-excel` | `--borrador`, `--salida` opcional | `archivo` `.xlsx` |
| `importar-excel` | `--borrador`, `--archivo`, `--revisado-por` | Resumen de deltas importados |
| `promover-staging` | `--borrador`, `--aprobado-por`, `--staging-db` opcional o env `PONTEM_STAGING_DB`, `--request-file`/`--response-file` | Registra propuesta en `costos_staging.db` (Fase 2, idempotente); **nunca** toca `costos_canonico.db` |
| `promover` | `--borrador`, `--aprobado-por`, **`--confirmar`** (obligatorio) | Legacy / uso interno del lab: promoción directa a `costos_canonico.db` |

### 16.5 Request/response por archivo (VBS / Excel / automatizaciones)

Comandos estructurados (`crear-manual`, `editar-componentes`, `agregar-componentes`, `crear-insumo-faltante`, `promover-staging`):

```powershell
apu_headless.bat crear-manual --request-file req.json --response-file resp.json
```

- `--request-file RUTA` o `--request-file -` (stdin) o `--request-json '{"..."}'`.
- `--response-file RUTA` escribe además el mismo JSON en archivo UTF-8.
- Todos los comandos aceptan `--response-file`.

Ejemplo de request para `crear-manual`:

```json
{
  "concepto": "poste enterrado y embebido en concreto",
  "unidad": "pza",
  "clave_concepto": "PRE-9001",
  "alcance": "suministro_colocacion",
  "componentes": [
    {
      "tipo": "material",
      "clave": "APU:10304-203",
      "descripcion": "Demolición de firme de concreto 8 cm",
      "unidad": "m2",
      "modo_cantidad": "cantidad",
      "cantidad": 0.25,
      "factor_desperdicio": 0.0,
      "confianza": 0.85
    }
  ]
}
```

### 16.6 Flujo recomendado desde otro front end

1. `generar` → mostrar `data.payload.componentes`, `data.advertencias` y `data.alertas`.
2. Ante dudas o fallas: `normalizar --texto "<descripción>"` y dejar que el usuario elija candidato.
3. Aplicar cambios con `editar-componentes` o añadir con `agregar-componentes`.
4. Si no existe insumo: `crear-insumo-faltante` (devuelve `id_temporal`) y asignarlo al componente con `editar-componentes`.
5. `validar --borrador BR-...`.
6. `aprobar --borrador BR-... --revisado-por USUARIO --aprobado-por USUARIO`.
7. `exportar-excel` si se requiere archivo.
8. Enviar a la bandeja de staging SQL (Fase 2): `promover-staging --borrador BR-... --aprobado-por USUARIO --staging-db C:\Pontem_dev\costeo\costos_staging.db` (nunca escribe en `costos_canonico.db`).
9. La promoción directa a producción (`promover --borrador BR-... --confirmar`) queda separada como legacy / uso interno controlado del lab.

**Front end de pruebas (`apps/laboratorio_app.py`):** con un borrador `aprobado` seleccionado, ve a la pestaña **«Excel y promoción»** del borrador, sección **«Bandeja de staging SQL (Fase 2 — recomendada)»**, ajusta la ruta de `costos_staging.db` (por defecto `PONTEM_STAGING_DB` o `data/staging/costos_staging.db` del lab) y pulsa **«Enviar a staging SQL»**. La UI muestra `id`, `estado_costeo`, `duplicado`, `payload_hash`, advertencias y las propuestas registradas en la BD; los rechazos de guardrail (p. ej. `costos_canonico.db`) se muestran como error.

Ejemplo de integración Python/PySide6:

```python
import json, subprocess, sys
LAB = r"C:\Pontem_dev\PU_LAB"
proc = subprocess.run(
    [sys.executable, rf"{LAB}\src\apu_headless.py", "normalizar",
     "--texto", "demolicion firme concreto 8 cm", "--limite", "5"],
    capture_output=True, text=True, encoding="utf-8", cwd=LAB,
)
resp = json.loads(proc.stdout)
```

### 16.7 Reglas del contrato

- **Local:** sin HTTP/HTTPS propio ni publicación; solo proceso local + SQLite + API del LLM configurada.
- **Sin precios para el LLM:** las respuestas de `generar`/`normalizar`/`obtener` no exponen costos unitarios; los precios viven en `costos_canonico.db` y se consultan con las vistas de costeo.
- **Staging (Fase 2):** `promover-staging` solo escribe en `costos_staging.db`, exige borrador `aprobado` y es idempotente por `(borrador_codigo, payload_hash)`; rechaza `costos_canonico.db`, `PONTEM_COSTOS_DB` y la canónica del lab.
- **Promoción directa:** `promover --confirmar` es legacy / solo uso interno del lab; no automatizar desde el front sin confirmación humana.
- **Versionado:** cada respuesta incluye `schema_version` (`1.0` actual).
- **Detalle completo** (request JSON de todos los comandos, ejemplos, manejo de errores): [`docs/CONTRATO_CLI_APU.md`](docs/CONTRATO_CLI_APU.md).

## 17. Lain — esquemas y detalles técnicos DXF

Lain recibe un prompt describiendo un esquema o detalle constructivo (por ejemplo, un detalle de anclaje a muro con ménsula, charola, cables y tubería CPVC) y:

1. Genera un **script Python con `ezdxf`** (R2010, unidades mm 1:1, capas ISO 13567, textos y directrices en español).
2. Lo **valida con AST** (solo imports `ezdxf`, `random`, `math`; sin `os`, `open`, `eval`, rutas en `saveas`, etc.).
3. Lo **ejecuta** en un directorio temporal con timeout.
4. Verifica el DXF con `ezdxf` (capas, entidades, bounding box, unidades).
5. Guarda `.dxf` + `.py` en `data/dxf/` sin sobrescribir y devuelve resumen + vista previa SVG opcional.

### 17.1 Desde el front end

```powershell
python -m streamlit run apps\laboratorio_app.py
```

Cambia a **Lain**, escribe o carga el prompt de ejemplo y pulsa **Generar esquema DXF**. Verás vista previa, código Python, resumen técnico y botones de descarga DXF/PY.

### 17.2 CLI local JSON (`lain_headless`)

```powershell
python -m src.lain_headless info
python -m src.lain_headless generar --prompt "detalle en corte de muro de concreto con ménsula y charola 66x100"
python -m src.lain_headless generar --prompt-file prompt.txt --nombre detalle_charofil --incluir-svg
python -m src.lain_headless validar --archivo data\dxf\detalle_charofil.dxf
```

Wrapper Windows: `lain_headless.bat`.  
Contrato completo (envelope JSON, códigos de salida, seguridad AST, integración): [`docs/CONTRATO_CLI_LAIN.md`](docs/CONTRATO_CLI_LAIN.md).

Ejemplo generado y validado localmente: `data\dxf\detalle_charofil_cpvc.dxf` (135 entidades, 11 capas, R2010/mm) y su fuente `data\dxf\detalle_charofil_cpvc.py`.

---

*Repositorio laboratorio de APU — PONTEM · C:\Pontem_dev\PU_LAB · 2026-12-24*

