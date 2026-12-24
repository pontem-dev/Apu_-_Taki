"""
src/lain/service.py
===================
Servicio local de Lain: prompt -> código Python ezdxf -> ejecución -> DXF.

Sin Streamlit, sin servidor/HTTPS. Configuración LLM exclusivamente desde
C:\\Pontem_dev\\PU_LAB\\.secrets\\.env.
"""

from __future__ import annotations

import json
import re
import shutil
import time
import unicodedata
from pathlib import Path
from typing import Any, Optional

import requests

from src.lain.executor import (
    ErrorLain,
    ejecutar_codigo_dxf,
    extraer_codigo_python,
    inspeccionar_dxf,
    render_svg,
    validar_codigo_python,
)

LAB_DIR = Path(__file__).resolve().parent.parent.parent
PROMPT_LAIN = LAB_DIR / "docs" / "prompt_lain.md"
DXF_DIR = LAB_DIR / "data" / "dxf"
MAX_INTENTOS = 2


def _config_llm() -> dict[str, str]:
    datos: dict[str, str] = {}
    ruta = LAB_DIR / ".secrets" / ".env"
    if ruta.exists():
        for linea in ruta.read_text(encoding="utf-8", errors="ignore").splitlines():
            linea = linea.strip()
            if not linea or linea.startswith("#") or "=" not in linea:
                continue
            k, v = linea.split("=", 1)
            datos[k.strip()] = v.strip().strip('"').strip("'")
    return {
        "api_key": datos.get("PONTEM_API_KEY", ""),
        "base_url": (datos.get("PONTEM_BASE_URL") or "https://api.deepseek.com").rstrip("/"),
        "modelo": datos.get("PONTEM_MODEL") or "deepseek-flash",
    }


def _system_prompt() -> str:
    if PROMPT_LAIN.exists():
        return PROMPT_LAIN.read_text(encoding="utf-8")
    return (
        "Eres Lain, especialista DXF. Responde solo con código Python usando ezdxf "
        "que dibuje un esquema técnico en mm y guarde un .dxf con doc.saveas()."
    )


def _llamar_llm(mensajes: list[dict[str, str]]) -> str:
    cfg = _config_llm()
    if not cfg["api_key"]:
        raise ErrorLain("sin_api_key", "Falta PONTEM_API_KEY en .secrets/.env", exit_code=2)
    try:
        r = requests.post(
            f"{cfg['base_url']}/chat/completions",
            headers={
                "Authorization": f"Bearer {cfg['api_key']}",
                "Content-Type": "application/json",
            },
            json={
                "model": cfg["modelo"],
                "temperature": 0.1,
                "max_tokens": 8192,
                # Lain genera código directo: desactivar thinking evita que el
                # presupuesto de tokens se consuma en reasoning_content.
                "thinking": {"type": "disabled"},
                "messages": mensajes,
            },
            timeout=180,
        )
    except Exception as exc:
        raise ErrorLain("llm_error", f"Error de conexión con el LLM: {exc}", exit_code=4)
    if r.status_code != 200:
        raise ErrorLain(
            "llm_error",
            f"HTTP {r.status_code} del LLM",
            exit_code=4,
            detalle=r.text[:800],
        )
    try:
        data = r.json()
        msg = data["choices"][0]["message"]
        contenido = msg.get("content") or msg.get("reasoning_content") or ""
        return str(contenido)
    except Exception as exc:
        raise ErrorLain("llm_error", f"Respuesta inesperada del LLM: {exc}", exit_code=4)


def _slug(texto: str) -> str:
    base = unicodedata.normalize("NFKD", texto or "")
    base = base.encode("ascii", "ignore").decode("ascii").lower()
    base = re.sub(r"[^a-z0-9]+", "_", base).strip("_")
    partes = [p for p in base.split("_") if p]
    slug = "_".join(partes[:7])[:60].strip("_")
    return slug or "esquema_lain"


def _ruta_unica(directorio: Path, nombre_base: str, sufijo: str) -> Path:
    directorio.mkdir(parents=True, exist_ok=True)
    candidato = directorio / f"{nombre_base}{sufijo}"
    n = 2
    while candidato.exists():
        candidato = directorio / f"{nombre_base}_{n}{sufijo}"
        n += 1
    return candidato


def generar_esquema(
    prompt: str,
    nombre: Optional[str] = None,
    salida: Optional[str] = None,
    incluir_svg: bool = False,
    timeout: int = 60,
) -> dict[str, Any]:
    """Genera código ezdxf con el LLM, lo ejecuta y entrega el DXF verificado."""
    if not str(prompt or "").strip() or len(str(prompt).strip()) < 8:
        raise ErrorLain("entrada_invalida", "Describe el esquema técnico a generar (mínimo 8 caracteres)", exit_code=2)

    system_prompt = _system_prompt()
    mensajes = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": (
                "Genera el esquema técnico DXF solicitado. Devuelve ÚNICAMENTE el código Python completo "
                "con ezdxf (R2010, milímetros, capas ISO 13567, textos en español, doc.saveas con nombre "
                "de archivo simple).\n\nSOLICITUD:\n" + str(prompt).strip()
            ),
        },
    ]

    ultimo_error: Optional[dict[str, Any]] = None
    codigo = ""
    ejecucion: Optional[dict[str, Any]] = None
    intento_final = 1

    for intento in range(1, MAX_INTENTOS + 1):
        intento_final = intento
        respuesta = _llamar_llm(mensajes)
        try:
            codigo = extraer_codigo_python(respuesta)
            errores_codigo = validar_codigo_python(codigo)
            if errores_codigo:
                raise ErrorLain(
                    "codigo_invalido",
                    "El código generado no pasó la validación",
                    exit_code=3,
                    detalle=errores_codigo,
                )
            ejecucion = ejecutar_codigo_dxf(codigo, timeout=timeout, incluir_svg=incluir_svg)
            ultimo_error = None
            break
        except ErrorLain as exc:
            ultimo_error = {
                "codigo": exc.codigo,
                "mensaje": exc.mensaje,
                "detalle": exc.detalle,
            }
            if intento >= MAX_INTENTOS:
                break
            mensajes.append({"role": "assistant", "content": respuesta})
            mensajes.append(
                {
                    "role": "user",
                    "content": (
                        "El código falló al validarse/ejecutarse. Corrige el error y devuelve ÚNICAMENTE "
                        "el código Python completo y ejecutable.\nERROR:\n"
                        + json.dumps(ultimo_error, ensure_ascii=False, indent=2)
                    ),
                }
            )

    if ejecucion is None or ultimo_error is not None:
        raise ErrorLain(
            "generacion_fallida",
            f"No se pudo generar un DXF válido tras {intento_final} intento(s): "
            + (ultimo_error or {}).get("mensaje", "error desconocido"),
            exit_code=4,
            detalle={"ultimo_error": ultimo_error, "codigo_python": codigo},
        )

    temp_dir = Path(ejecucion["temp_dir"])
    try:
        if salida:
            ruta_dxf = Path(salida)
            if ruta_dxf.suffix.lower() != ".dxf":
                ruta_dxf = ruta_dxf.with_suffix(".dxf")
            if ruta_dxf.exists():
                ruta_dxf = _ruta_unica(ruta_dxf.parent, ruta_dxf.stem, ".dxf")
            else:
                ruta_dxf.parent.mkdir(parents=True, exist_ok=True)
        else:
            base = _slug(nombre or prompt)
            ruta_dxf = _ruta_unica(DXF_DIR, base, ".dxf")
        ruta_py = ruta_dxf.with_suffix(".py")
        shutil.copy2(ejecucion["temp_dxf"], ruta_dxf)
        ruta_py.write_text(codigo, encoding="utf-8")

        metadata = dict(ejecucion["metadata"])
        metadata["archivo"] = str(ruta_dxf.resolve())
        svg = None
        if incluir_svg:
            svg = ejecucion.get("svg") or render_svg(ruta_dxf)
        return {
            "ok": True,
            "archivo_dxf": str(ruta_dxf.resolve()),
            "archivo_python": str(ruta_py.resolve()),
            "codigo_python": codigo,
            "metadata": metadata,
            "capas": metadata.get("capas", []),
            "entidades_por_tipo": metadata.get("entidades_por_tipo", {}),
            "total_entidades": metadata.get("total_entidades", 0),
            "unidades": metadata.get("unidades"),
            "dxf_version": metadata.get("dxf_version"),
            "bbox": metadata.get("bbox"),
            "stdout": ejecucion.get("stdout", ""),
            "stderr": ejecucion.get("stderr", ""),
            "intentos": intento_final,
            "svg": svg,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def validar_archivo_dxf(archivo: str, incluir_svg: bool = False) -> dict[str, Any]:
    meta = inspeccionar_dxf(archivo)
    salida = dict(meta)
    if incluir_svg:
        salida["svg"] = render_svg(archivo)
    return salida


def info_lain() -> dict[str, Any]:
    cfg = _config_llm()
    try:
        import ezdxf

        ezdxf_version = getattr(ezdxf, "__version__", "desconocida")
    except Exception:
        ezdxf_version = None
    return {
        "schema_version": "1.0",
        "especialista": "Lain",
        "rol": "esquemas DXF desde prompts",
        "local": True,
        "sin_servidor": True,
        "llm_configurado": bool(cfg["api_key"]),
        "modelo": cfg["modelo"],
        "base_url": cfg["base_url"],
        "ezdxf": ezdxf_version,
        "prompt_lain": str(PROMPT_LAIN),
        "directorio_dxf": str(DXF_DIR),
        "capacidades": [
            "esquemas/detalles técnicos en corte, planta o elevación esquemática",
            "capas ISO 13567, R2010, milímetros escala 1:1",
            "código Python ezdxf validado y ejecutado localmente",
            "DXF + resumen de capas/entidades/bbox + vista previa SVG opcional",
        ],
    }
