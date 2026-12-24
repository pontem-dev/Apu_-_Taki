# Contrato CLI local — PONTEM Lain (`lain_headless`)

> Versión de contrato: **1.0** · Local únicamente (sin servidor HTTPS ni publicación).
> Lain genera **esquemas/detalles técnicos** DXF a partir de prompts.

## 1. Objetivo

```
prompt de esquema ──> LLM (código Python ezdxf) ──> validación AST/segura ──> ejecución local ──> DXF verificado + SVG preview
```

- Devuelve el **código Python generado** y el **archivo `.dxf`** listo para abrir en CAD.
- Capas ISO 13567, DXF R2010, unidades mm a escala 1:1.
- Sin precios, costos ni APUs.
- No requiere Streamlit para otros repos.

## 2. Invocación

```powershell
cd C:\Pontem_dev\PU_LAB
python -m src.lain_headless info
python -m src.lain_headless generar --prompt "detalle en corte de muro de concreto con ménsula y charola..." --nombre detalle_charofil
python -m src.lain_headless generar --prompt-file prompt.txt --salida data\dxf\detalle.dxf --incluir-svg
python -m src.lain_headless validar --archivo data\dxf\detalle.dxf
```

Desde cualquier directorio:

```powershell
python C:\Pontem_dev\PU_LAB\src\lain_headless.py generar --prompt "..."
```

Configuración LLM: `C:\Pontem_dev\PU_LAB\.secrets\.env` (`PONTEM_API_KEY`, `PONTEM_BASE_URL`, `PONTEM_MODEL`).

## 3. Respuesta JSON (stdout)

Igual que el contrato APU:

```json
{
  "schema_version": "1.0",
  "comando": "generar",
  "ok": true,
  "exit_code": 0,
  "data": {
    "archivo_dxf": "C:\\Pontem_dev\\PU_LAB\\data\\dxf\\detalle_charofil.dxf",
    "archivo_python": "C:\\Pontem_dev\\PU_LAB\\data\\dxf\\detalle_charofil.py",
    "codigo_python": "import ezdxf...",
    "capas": ["0", "A-WALL-CONC", "E-SUPP-BRKT", "G-ANNO-TEXT"],
    "entidades_por_tipo": {"LWPOLYLINE": 12, "CIRCLE": 7, "TEXT": 9},
    "total_entidades": 28,
    "unidades": "mm",
    "dxf_version": "AC1024",
    "bbox": {"xmin": 0.0, "ymin": -34.0, "xmax": 320.0, "ymax": 320.0},
    "intentos": 1,
    "svg": "<svg ...>..."
  },
  "errores": [],
  "advertencias": []
}
```

`--response-file RUTA` escribe además el mismo JSON a archivo (útil para VBS/automatizaciones).

## 4. Comandos

| Comando | Opciones | `data` |
|---|---|---|
| `info` | — | Estado local, ezdxf, modelo LLM configurado, directorio de salida |
| `generar` | `--prompt` (req) o `--prompt-file`; `--nombre`; `--salida`; `--incluir-svg`; `--timeout` | DXF + código Python + metadata + SVG opcional |
| `validar` | `--archivo` (req), `--incluir-svg` | Metadata de un DXF existente (capas, entidades, bbox, unidades) |

## 5. Códigos de salida

| Código | Significado |
|---|---|
| `0` | OK |
| `2` | Entrada inválida / falta API key |
| `3` | Código inválido, ejecución/DXF inválido o vacío |
| `4` | Error LLM / ejecución del script / timeout |
| `5` | Archivo no encontrado |

Errores principales: `entrada_invalida`, `sin_api_key`, `llm_error`, `codigo_invalido`, `ejecucion_fallida`, `sin_dxf`, `dxf_invalido`, `dxf_vacio`, `generacion_fallida`, `timeout`, `no_encontrado`.

## 6. Seguridad de ejecución

El script generado por el LLM pasa por validación AST antes de ejecutarse:

- Imports permitidos únicamente: `ezdxf`, `random`, `math`.
- Bloqueados: `os`, `sys`, `subprocess`, `pathlib`, `shutil`, `socket`, `requests`, `open`, `eval`, `exec`, `__import__`, atributos dunder, etc.
- `doc.saveas("archivo.dxf")` debe usar un nombre simple sin rutas (`../` o unidades).
- Se ejecuta en un directorio temporal, con timeout y variables de entorno mínimas.
- Se valida con `ezdxf` que el DXF abra y contenga entidades; luego se copia a `data/dxf/` sin sobrescribir archivos existentes.
- Se guarda el `.py` fuente junto al `.dxf` para auditoría/reutilización.
- El front end muestra vista previa SVG generada con `ezdxf.addons.drawing`.

## 7. Ejemplo de integración (otro front end)

```python
import json, subprocess, sys
LAB = r"C:\Pontem_dev\PU_LAB"
proc = subprocess.run(
    [sys.executable, rf"{LAB}\src\lain_headless.py", "generar",
     "--prompt", "detalle en corte de muro de concreto con ménsula y charola 66x100"],
    capture_output=True, text=True, encoding="utf-8", cwd=LAB, timeout=300,
)
resp = json.loads(proc.stdout)
if resp["ok"]:
    dxf = resp["data"]["archivo_dxf"]
    codigo = resp["data"]["codigo_python"]
```
