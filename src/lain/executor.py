"""
src/lain/executor.py
====================
Validación AST, ejecución aislada y verificación de scripts Python (ezdxf)
generados por Lain.

El script del LLM solo puede importar ezdxf/random/math y llamar
doc.saveas("archivo.dxf") con un nombre simple; se ejecuta en un directorio
temporal con timeout y luego se inspecciona el DXF resultante.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Optional

IMPORTS_PERMITIDOS = {"ezdxf", "random", "math"}
NOMBRES_PROHIBIDOS = {
    "eval", "exec", "compile", "__import__", "open", "input", "exit", "quit",
    "breakpoint", "globals", "locals", "vars", "getattr", "setattr", "delattr",
    "hasattr", "memoryview", "os", "sys", "subprocess", "pathlib", "shutil",
    "socket", "requests", "urllib", "pickle", "marshal", "ctypes", "shlex",
    "tempfile",
}
MAX_CARACTERES_CODIGO = 120_000
MAX_NODOS_AST = 30_000
_TIMEOUT_EJECUCION = 60

_UNIDADES = {
    0: "unitless",
    1: "in",
    2: "ft",
    3: "mi",
    4: "mm",
    5: "cm",
    6: "m",
    7: "km",
    8: "microin",
    9: "mil",
    10: "yd",
    11: "angstrom",
    12: "nm",
    13: "um",
    14: "dm",
    15: "dam",
    16: "hm",
}


class ErrorLain(Exception):
    """Error controlado de Lain con código/exit code para CLI/front end."""

    def __init__(
        self,
        codigo: str,
        mensaje: str,
        exit_code: int = 4,
        detalle: Optional[Any] = None,
    ):
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje
        self.exit_code = exit_code
        self.detalle = detalle


def extraer_codigo_python(texto: str) -> str:
    """Extrae el bloque de código Python de la respuesta del LLM."""
    contenido = str(texto or "").strip()
    if not contenido:
        raise ErrorLain("respuesta_vacia", "El LLM devolvió una respuesta vacía", exit_code=4)
    m = re.search(r"```(?:python|py)?\s*(.*?)```", contenido, flags=re.DOTALL | re.IGNORECASE)
    if m:
        contenido = m.group(1).strip()
    else:
        # Si no hay fences, intentar desde el primer import/doc= hasta el final
        inicios = [
            pos for pos in (
                contenido.find("import ezdxf"),
                contenido.find("import random"),
                contenido.find("doc = ezdxf"),
            )
            if pos >= 0
        ]
        if inicios:
            contenido = contenido[min(inicios):].strip()
    if not contenido:
        raise ErrorLain("respuesta_vacia", "No se encontró código Python en la respuesta del LLM", exit_code=4)
    return contenido


def validar_codigo_python(codigo: str) -> list[str]:
    """Valida el código generado antes de ejecutarlo. Devuelve lista de errores."""
    errores: list[str] = []
    if not codigo or not codigo.strip():
        return ["El código está vacío"]
    if len(codigo) > MAX_CARACTERES_CODIGO:
        errores.append(f"El código excede el máximo de {MAX_CARACTERES_CODIGO} caracteres")
    try:
        tree = ast.parse(codigo)
    except SyntaxError as exc:
        return [f"Error de sintaxis: {exc}"]
    nodos = list(ast.walk(tree))
    if len(nodos) > MAX_NODOS_AST:
        errores.append(f"El código tiene demasiados nodos AST ({len(nodos)})")

    tiene_saveas = False
    dxf_consts: list[str] = []
    for node in nodos:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = (alias.name or "").split(".")[0]
                if root not in IMPORTS_PERMITIDOS:
                    errores.append(f"Import no permitido: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root not in IMPORTS_PERMITIDOS:
                errores.append(f"Import no permitido: {node.module}")
        elif isinstance(node, ast.Name):
            if node.id in NOMBRES_PROHIBIDOS:
                errores.append(f"Nombre prohibido en el código: {node.id}")
            if node.id.startswith("__") and node.id.endswith("__") and node.id != "__name__":
                errores.append(f"Identificador dunder prohibido: {node.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                errores.append(f"Atributo dunder prohibido: {node.attr}")
            if node.attr == "saveas":
                tiene_saveas = True
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in NOMBRES_PROHIBIDOS:
                errores.append(f"Llamada prohibida: {node.func.id}")
            if isinstance(node.func, ast.Attribute) and node.func.attr == "saveas":
                tiene_saveas = True
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            valor = node.value.strip()
            if valor.lower().endswith(".dxf"):
                dxf_consts.append(valor)
                if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.dxf$", valor):
                    errores.append(f"Nombre de DXF no permitido (sin rutas): {valor!r}")

    if not tiene_saveas:
        errores.append("El código debe llamar doc.saveas(\"archivo.dxf\")")
    if not dxf_consts:
        errores.append("El código debe incluir un nombre de archivo .dxf literal")
    return errores


def _bbox_a_dict(ext: Any) -> Optional[dict[str, float]]:
    if not getattr(ext, "has_data", False):
        return None
    try:
        return {
            "xmin": round(float(ext.extmin.x), 3),
            "ymin": round(float(ext.extmin.y), 3),
            "xmax": round(float(ext.extmax.x), 3),
            "ymax": round(float(ext.extmax.y), 3),
        }
    except Exception:
        return None


def inspeccionar_dxf(archivo: str | Path) -> dict[str, Any]:
    """Abre un DXF con ezdxf y devuelve metadatos verificables (sin precios)."""
    import ezdxf
    from ezdxf import bbox

    ruta = Path(archivo)
    if not ruta.is_file():
        raise ErrorLain("no_encontrado", f"No existe el DXF: {archivo}", exit_code=5)
    try:
        doc = ezdxf.readfile(str(ruta))
    except Exception as exc:
        raise ErrorLain("dxf_invalido", f"No se pudo abrir el DXF: {exc}", exit_code=3)
    msp = doc.modelspace()
    entidades = Counter(e.dxftype() for e in msp)
    capas = sorted(str(l.dxf.name) for l in doc.layers)
    try:
        ext = bbox.extents(msp)
        bbox_dict = _bbox_a_dict(ext)
    except Exception:
        bbox_dict = None
    return {
        "archivo": str(ruta.resolve()),
        "dxf_version": str(getattr(doc, "dxfversion", "") or ""),
        "unidades_codigo": int(getattr(doc, "units", 0) or 0),
        "unidades": _UNIDADES.get(int(getattr(doc, "units", 0) or 0), str(getattr(doc, "units", ""))),
        "capas": capas,
        "entidades_por_tipo": dict(sorted(entidades.items())),
        "total_entidades": int(sum(entidades.values())),
        "bbox": bbox_dict,
    }


def render_svg(archivo: str | Path, ancho_mm: float = 420.0, alto_mm: float = 297.0) -> Optional[str]:
    """Renderiza el DXF a SVG (sin matplotlib) para vista previa local."""
    try:
        import ezdxf
        from ezdxf.addons.drawing import Frontend, RenderContext
        from ezdxf.addons.drawing import layout as draw_layout
        from ezdxf.addons.drawing.svg import SVGBackend

        doc = ezdxf.readfile(str(archivo))
        msp = doc.modelspace()
        ctx = RenderContext(doc)
        backend = SVGBackend()
        Frontend(ctx, backend).draw_layout(msp, finalize=True)
        page = draw_layout.Page(width=float(ancho_mm), height=float(alto_mm), units=draw_layout.Units.mm)
        svg = backend.get_string(page, xml_declaration=False)
        return str(svg)
    except Exception:
        return None


def ejecutar_codigo_dxf(
    codigo: str,
    timeout: int = _TIMEOUT_EJECUCION,
    incluir_svg: bool = False,
) -> dict[str, Any]:
    """Valida el script, lo ejecuta aislado y verifica el DXF generado.

    Devuelve copia temporal del DXF + metadatos; el llamador debe mover/borrar
    el directorio temporal indicado en `_temp_dir`."""
    errores = validar_codigo_python(codigo)
    if errores:
        raise ErrorLain(
            "codigo_invalido",
            "El código generado no pasó la validación de seguridad/sintaxis",
            exit_code=3,
            detalle=errores,
        )
    tmp_dir = Path(tempfile.mkdtemp(prefix="lain_exec_"))
    try:
        script_path = tmp_dir / "esquema_lain.py"
        script_path.write_text(codigo, encoding="utf-8")
        env = {
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "PATH": os.environ.get("PATH", ""),
            "TEMP": os.environ.get("TEMP", ""),
            "TMP": os.environ.get("TMP", ""),
            "USERPROFILE": os.environ.get("USERPROFILE", ""),
            "HOME": os.environ.get("HOME", os.environ.get("USERPROFILE", "")),
            "APPDATA": os.environ.get("APPDATA", ""),
            "LOCALAPPDATA": os.environ.get("LOCALAPPDATA", ""),
            "HOMEDRIVE": os.environ.get("HOMEDRIVE", ""),
            "HOMEPATH": os.environ.get("HOMEPATH", ""),
            "PYTHONIOENCODING": "utf-8",
        }
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(script_path)],
                cwd=str(tmp_dir),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=env,
            )
        except subprocess.TimeoutExpired:
            raise ErrorLain("timeout", f"El script excedió {timeout}s de ejecución", exit_code=4)
        if proc.returncode != 0:
            raise ErrorLain(
                "ejecucion_fallida",
                "El script Python falló al ejecutarse",
                exit_code=4,
                detalle={"stdout": proc.stdout[-2000:], "stderr": proc.stderr[-3000:]},
            )
        dxfs = sorted(tmp_dir.glob("*.dxf"))
        if not dxfs:
            raise ErrorLain(
                "sin_dxf",
                "El script terminó sin generar un archivo .dxf en el directorio temporal",
                exit_code=4,
                detalle={"stdout": proc.stdout[-2000:], "stderr": proc.stderr[-2000:]},
            )
        dxf_path = dxfs[0]
        meta = inspeccionar_dxf(dxf_path)
        if meta["total_entidades"] <= 0:
            raise ErrorLain("dxf_vacio", "El DXF generado no contiene entidades en modelspace", exit_code=3)
        meta.pop("archivo", None)
        svg = render_svg(dxf_path) if incluir_svg else None
        return {
            "ok": True,
            "temp_dir": str(tmp_dir),
            "temp_dxf": str(dxf_path),
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "metadata": meta,
            "svg": svg,
        }
    except ErrorLain:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
