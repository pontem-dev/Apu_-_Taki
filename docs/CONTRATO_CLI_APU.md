# Contrato CLI local — PONTEM APU (`apu_headless`)

> Versión de contrato: **1.0** · Local únicamente (sin servidor HTTPS, sin Streamlit, sin publicación).
> Entrada para otros repos/front ends: `presupuestos`, `Presupuestos-excel`, `presupuestos-vbs` u otros.

## 1. Objetivo

Permitir que otros repositorios usen el laboratorio APU **sin pasar por Streamlit**:

```
otro repo / front end  ──(subprocess + JSON)──>  apu_headless.py  ──>  PU_LAB (LLM + tools + SQLite local)
```

- Todo corre en local.
- El consumidor solo envía un comando/JSON y recibe un JSON.
- El front end de cada repo presenta el resultado como quiera (PySide6, consola, web interna, etc.).
- **Regla financiera:** el LLM nunca ve precios y las respuestas de `apu_headless` tampoco devuelven precios/costos unitarios.
- La ruta recomendada para otros repos es `promover-staging`: registra el borrador aprobado en `costos_staging.db` (bandeja de propuestas, Fase 2) y **nunca** escribe en `costos_canonico.db`.
- La escritura directa a producción (`costos_canonico.db`) es el comando legacy `promover`, que exige `--confirmar` explícito y queda reservado para uso interno controlado del laboratorio.

## 2. Formas de invocación

Desde `C:\Pontem_dev\PU_LAB`:

```powershell
python -m src.apu_headless <comando> [opciones]
```

O desde cualquier directorio (el script agrega `PU_LAB` a `sys.path` y usa rutas absolutas):

```powershell
python C:\Pontem_dev\PU_LAB\src\apu_headless.py <comando> [opciones]
```

O mediante el wrapper:

```powershell
C:\Pontem_dev\PU_LAB\apu_headless.bat <comando> [opciones]
```

Requisitos del proceso: Python 3.12 con `requests`, `pydantic`, `openpyxl` (disponibles en el Python del sistema de esta máquina). La configuración LLM se lee exclusivamente de `C:\Pontem_dev\PU_LAB\.secrets\.env`; no se pasa la API key por argumentos ni se imprime.

## 3. Salida estándar (contrato de respuesta)

**stdout** contiene **un único documento JSON UTF-8** (sin texto extra). Los avisos de progreso (`[tool] ...`) y errores técnicos van a **stderr**.

```json
{
  "schema_version": "1.0",
  "comando": "obtener",
  "ok": true,
  "exit_code": 0,
  "data": {},
  "errores": [],
  "advertencias": []
}
```

- `ok=true` ⇒ el comando se ejecutó (no implica que el borrador sea aprobable; ver `data.valido`).
- `ok=false` ⇒ `data=null` y `errores=[{codigo, mensaje, detalle}]`.
- `--response-file RUTA`: además de stdout, escribe el mismo JSON en archivo (útil para VBS/Excel/automatizaciones que no capturan stdout con facilidad).
- `--request-file RUTA` / `--request-json JSON`: entrada para comandos estructurados (`-` en `--request-file` lee stdin).

### Códigos de salida (`exit_code` / proceso)

| Código | Significado |
|---|---|
| `0` | OK |
| `1` | Error interno / exportación / promoción inesperada |
| `2` | Entrada inválida, JSON inválido, falta API key, confirmación requerida |
| `3` | Validación / guardrail / insumo pendiente / estado no editable |
| `4` | Error del LLM o de conexión con el proveedor |
| `5` | Recurso no encontrado (borrador, archivo) |

### Códigos de error principales

`entrada_invalida`, `sin_api_key`, `no_encontrado`, `validacion`, `guardrail`, `llm_error`, `estado_invalido`, `confirmacion_requerida`, `exportacion`, `promocion`, `staging_no_configurado`, `staging_prohibido`, `staging_error`, `error_interno`, `io_error`.

## 4. Comandos

| Comando | Entrada | `data` principal |
|---|---|---|
| `info` | — | Estado local: rutas, comandos, LLM configurado, conteos de canónica. No incluye secretos. |
| `generar` | `--concepto` (req), `--unidad` (def. `m2`), `--alcance` (`ambiguo`/`suministro_colocacion`/`suministro`), `--clave-concepto`, `--sesion-id` | `borrador_codigo`, `estado`, `clave_concepto`, `payload`, `componentes`, `alertas`, `supuestos`, `advertencias`, `presupuesto` |
| `normalizar` | `--texto` (req), `--tipo` opcional (`material`/`mano_obra`/`equipo`/`herramienta`/`auxiliar`), `--limite` | `candidatos` sin precios (`clave`, `descripcion`, `tipo`, `unidad`, `fuente`, `coincidencia`) |
| `normalizar-lineas` | `--texto` (multilínea) o `--archivo`, `--limite-por-linea` | `lineas[]` con `linea_original`, `cantidad`, `unidad`, `descripcion`, `candidatos[]` |
| `crear-manual` | request JSON (ver §5) | `borrador_codigo`, `clave_concepto`, `componentes`, `payload` |
| `obtener` | `--borrador` (req), `--sin-pendientes` | Metadatos + `payload` + `pendientes[]` |
| `listar` | `--estado` opcional, `--limite` (def. 50) | `total`, `borradores[]` (resumen) |
| `validar` | `--borrador` (req) | `valido`, `bloqueos[]`, `advertencias[]`, `pre_promocion{puede_promover, errores[], advertencias[]}` |
| `editar-componentes` | request JSON: `borrador_codigo`, `componentes[]`, `actor` | `ok`, `componentes`, `payload`; registra correcciones/diff |
| `agregar-componentes` | request JSON: `borrador_codigo`, `componentes[]`, `actor` | `agregados`, `total_componentes`, `payload` |
| `crear-insumo-faltante` | request JSON: `descripcion`, `unidad`, `tipo`, `borrador_codigo` opcional, `sesion_id` opcional, `justificacion`, `actor` | `id_temporal`, `estado`, `mensaje` (queda en cola pendiente) |
| `resolver-pendiente` | `--id-temporal`, `--clave-oficial`, `--estado` (`aprobado`/`fusionado`/`descartado`) | `id_temporal`, `clave_oficial`, `payload_actualizado` |
| `aprobar` | `--borrador`, `--revisado-por` (def. `USUARIO`), `--aprobado-por` (def. `USUARIO`) | resultado de aprobación (valida guardrails) |
| `rechazar` | `--borrador`, `--motivo`, `--actor` | `estado=rechazado` |
| `exportar-excel` | `--borrador`, `--salida` opcional | `archivo` `.xlsx` |
| `importar-excel` | `--borrador`, `--archivo`, `--revisado-por` | resumen de deltas importados |
| `promover-staging` | `--borrador` (req), `--aprobado-por`, `--staging-db` opcional o env `PONTEM_STAGING_DB`, `--notas` opcional; también `--request-file`/`--request-json`/`--response-file` | `borrador_codigo`, `clave_concepto`, `estado_costeo`, `payload_hash`, `duplicado`, `db`, `id`; advertencias en el sobre |
| `promover` | `--borrador`, `--aprobado-por`, **`--confirmar`** | LEGACY / solo uso interno del lab: promoción directa a `costos_canonico.db`; advertencias |

## 5. Request JSON para comandos estructurados

### `crear-manual`

```json
{
  "concepto": "poste enterrado y embebido en concreto",
  "unidad": "pza",
  "clave_concepto": "PRE-9001",
  "alcance": "suministro_colocacion",
  "sesion_id": "opcional",
  "actor": "USUARIO",
  "componentes": [
    {
      "tipo": "material",
      "clave": "APU:10304-203",
      "id_temporal": null,
      "descripcion": "Demolición de firme de concreto 8 cm",
      "unidad": "m2",
      "modo_cantidad": "cantidad",
      "cantidad": 0.25,
      "factor_desperdicio": 0.0,
      "es_porcentual": false,
      "es_estimado": false,
      "requiere_revision": false,
      "confianza": 0.85,
      "nota": "Captura manual"
    }
  ],
  "supuestos": ["..."],
  "alertas": []
}
```

### `editar-componentes` / `agregar-componentes`

```json
{
  "borrador_codigo": "BR-xxxxxxxx",
  "actor": "USUARIO",
  "componentes": [
    {
      "tipo": "material",
      "clave": "APU:10304-203",
      "id_temporal": null,
      "descripcion": "Demolición de firme de concreto 8 cm",
      "unidad": "m2",
      "modo_cantidad": "cantidad",
      "cantidad": 0.35,
      "rendimiento": null,
      "factor_desperdicio": 0.0,
      "es_porcentual": false,
      "es_estimado": false,
      "requiere_revision": false,
      "confianza": 0.85,
      "nota": "Ajuste manual"
    }
  ]
}
```

Para `editar-componentes`, `componentes` es la lista completa que reemplaza la actual. Para `agregar-componentes`, solo se añaden.

### `crear-insumo-faltante`

```json
{
  "descripcion": "Poste especial C120 de 1.65 m",
  "unidad": "pza",
  "tipo": "material",
  "borrador_codigo": "BR-xxxxxxxx",
  "justificacion": "No existe equivalente en catálogo",
  "actor": "USUARIO"
}
```

Devuelve `id_temporal` (ej. `tmp-2026...-001`). Después se asigna al componente usando `editar-componentes`/`agregar-componentes` con `clave=null` e `id_temporal=...`.

### `promover-staging` (Fase 2 — bandeja `costos_staging.db`)

Invocación exacta que consume `Presupuestos-excel`:

```powershell
python src\apu_headless.py promover-staging --borrador <CODIGO> --aprobado-por <ACTOR> [--staging-db <RUTA>]
```

También acepta `--request-file <json>` / `--request-json '<json>'` (campos `borrador` o `borrador_codigo`, `aprobado_por`, `staging_db`, `notas`) y `--response-file <ruta>`.

**Resolución de la BD de staging y guardrail absoluto:**
- Ruta: `--staging-db` o variable de entorno `PONTEM_STAGING_DB`. Si falta: `ok=false`, error `staging_no_configurado` (exit 2).
- Se rechaza con `staging_prohibido` (exit 3) si el destino se llama `costos_canonico.db` o resuelve a la misma ruta que `PONTEM_COSTOS_DB`, `repo.PRODUCCION_DB` (`costos_canonico.db` de Costeo) o `canonico_lab.db` del lab. La validación ocurre **antes** de crear directorios o abrir la BD.
- `promover-staging` nunca toca `costos_canonico.db` ni modifica el estado del borrador en `laboratorio_apu.db`.

**Reglas del borrador:**
- Debe existir en `laboratorio_apu.db` y estar en estado exactamente `aprobado`; si no, `ok=false` (`no_encontrado` exit 5 / `estado_invalido` exit 3) sin escribir en staging.
- Debe tener `clave_concepto`.
- Si hay `insumo_pendiente` sin resolver o componentes provisionales (`id_temporal`/sin clave), se registran explícitamente en `advertencias[]` y en `payload_json` (`insumos_faltantes`, `componentes_provisionales`), sin inventar claves oficiales.

**Tabla de control e idempotencia:**
`costos_staging.db` (si no existe se crea con esta tabla; si ya existe como clon/esquema canónico se conserva) asegura:

```sql
CREATE TABLE IF NOT EXISTS propuesta_costeo (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    borrador_codigo  TEXT NOT NULL,
    clave_concepto   TEXT NOT NULL,
    accion           TEXT NOT NULL DEFAULT 'alta_apu',
    estado_costeo    TEXT NOT NULL DEFAULT 'pendiente'
                     CHECK (estado_costeo IN ('pendiente','aprobada','rechazada','importada')),
    aprobado_por_lab TEXT NOT NULL DEFAULT '',
    payload_json     TEXT NOT NULL,
    payload_hash     TEXT NOT NULL,
    creado_en        TEXT NOT NULL,
    actualizado_en   TEXT NOT NULL,
    notas            TEXT NOT NULL DEFAULT '',
    UNIQUE (borrador_codigo, payload_hash)
);
CREATE INDEX IF NOT EXISTS idx_propuesta_costeo_estado
    ON propuesta_costeo (estado_costeo);
CREATE INDEX IF NOT EXISTS idx_propuesta_costeo_borrador
    ON propuesta_costeo (borrador_codigo);
```

- `payload_json`: `json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)`.
- `payload_hash`: SHA-256 hex del `payload_json` UTF-8.
- Idempotencia por `(borrador_codigo, payload_hash)`: si ya existe, devuelve `ok=true`, `duplicado=true`, mismo `id` y sin insertar otra fila.
- Contenido de `payload_json`: `tipo="propuesta_apu"`, `borrador_codigo`, `clave_concepto`, `descripcion`, `unidad`, `alcance`, `base_similar_id`, `componentes[]`, `insumos_faltantes[]`, `componentes_provisionales[]`, `supuestos[]`, `alertas[]`, `referencias_usadas[]`, `rendimiento_referencia`, `revision{estado, revisado_por, aprobado_por, aprobado_en, aprobado_por_lab, actualizado_en}`, `advertencias_staging[]`. Sin precios ni costos.

**Respuesta `data` (éxito):**

```json
{
  "borrador_codigo": "BR-a288931c",
  "clave_concepto": "PRE-0332",
  "estado_costeo": "pendiente",
  "payload_hash": "64-hex-sha256",
  "duplicado": false,
  "db": "C:\\Pontem_dev\\costeo\\costos_staging.db",
  "id": 1
}
```

Los avisos (insumos pendientes/provisionales) van en el arreglo `advertencias[]` del sobre JSON.

## 6. Flujos típicos desde otro front end

### A. Generar con Apu y presentar fallas para edición

1. `generar --concepto "..." --unidad m2`
2. Mostrar al usuario `data.payload.componentes`, `data.advertencias`, `data.alertas`.
3. Para cada componente dudoso: `normalizar --texto "<descripción>"` y mostrar `candidatos`.
4. Aplicar cambios con `editar-componentes`.
5. Si no hay insumo: `crear-insumo-faltante` y asignar `id_temporal` al componente con `editar-componentes`.
6. `validar --borrador BR-...`
7. Cuando el ingeniero apruebe: `aprobar --borrador BR-... --revisado-por USUARIO --aprobado-por USUARIO`
8. Opcional: `exportar-excel --borrador BR-... --salida ...`
9. Enviar a la bandeja de staging SQL (Fase 2): `promover-staging --borrador BR-... --aprobado-por USUARIO --staging-db C:\Pontem_dev\costeo\costos_staging.db`
10. La promoción directa a producción (`promover --borrador BR-... --aprobado-por USUARIO --confirmar`) queda separada como uso interno controlado del lab; **nunca** se usa desde `promover-staging`.

### B. Borrador manual desde cero

1. `normalizar-lineas` con las líneas escritas por el usuario.
2. El front permite elegir candidatos/cantidades y arma `componentes[]`.
3. `crear-manual --request-file request.json --response-file response.json`.
4. `validar`, `aprobar`, exportar/promover según flujo.

## 7. Ejemplo de integración local

### Python / PySide6 (`presupuestos`)

```python
import json, subprocess, sys

LAB = r"C:\Pontem_dev\PU_LAB"
proc = subprocess.run(
    [sys.executable, rf"{LAB}\src\apu_headless.py", "normalizar",
     "--texto", "demolicion firme concreto 8 cm", "--limite", "5"],
    capture_output=True, text=True, encoding="utf-8", cwd=LAB,
)
resp = json.loads(proc.stdout)  # contrato: stdout JSON puro
if proc.returncode == 0 and resp["ok"]:
    candidatos = resp["data"]["candidatos"]
```

Para `generar`, usar timeout amplio (puede tardar decenas de segundos por tool calls/LLM) y no capturar stderr como JSON.

### VBS / Excel / cualquier lenguaje (modo archivo)

```text
apu_headless.bat crear-manual --request-file C:\ruta\req.json --response-file C:\ruta\resp.json
```

Leer `resp.json` (UTF-8) y revisar `ok`, `exit_code`, `data`, `errores`. `--response-file` evita problemas de stdout/quotings en Windows.

## 8. Reglas y límites

- **Local:** no hay endpoint HTTP/HTTPS ni publicación; solo proceso/SQLite/API del LLM configurada.
- **Sin precios al LLM ni a las respuestas de generación/normalización.** Los costos reales viven en `costos_canonico.db` y se consultan por las vistas de costeo, no por este contrato.
- **Concurrencia:** SQLite local usa `busy_timeout`; evitar ejecuciones masivas concurrentes sobre el mismo borrador.
- **Staging (Fase 2):** `promover-staging` solo escribe en `costos_staging.db` (nunca en `costos_canonico.db`), es idempotente por `(borrador_codigo, payload_hash)` y exige borrador `aprobado`.
- **Promoción directa:** `promover --confirmar` queda como legacy/solo uso interno del lab; no automatizar desde el front sin confirmación humana explícita.
- **Versionado:** `schema_version` en cada respuesta; cambios incompatibles incrementan la versión.
- **Auditoría:** las operaciones modifican `laboratorio_apu.db` (borradores, eventos, correcciones) y la bitácora; `info` nunca muestra la API key.
