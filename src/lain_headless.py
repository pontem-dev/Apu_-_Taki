"""
src/lain_headless.py
====================
CLI local JSON de Lain (esquemas técnicos DXF desde prompts).

Contrato: docs/CONTRATO_CLI_LAIN.md
stdout = un único JSON UTF-8; stderr = diagnóstico.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional

LAB_DIR = Path(__file__).resolve().parent.parent
if str(LAB_DIR) not in sys.path:
    sys.path.insert(0, str(LAB_DIR))

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from src.lain.executor import ErrorLain  # noqa: E402
from src.lain.service import generar_esquema, info_lain, validar_archivo_dxf  # noqa: E402

SCHEMA_VERSION = "1.0"


def _emitir(
    comando: str,
    ok: bool,
    data: Any = None,
    exit_code: int = 0,
    errores: Optional[list[dict[str, Any]]] = None,
    response_file: Optional[str] = None,
) -> int:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "comando": comando,
        "ok": bool(ok),
        "exit_code": int(exit_code),
        "data": data,
        "errores": errores or [],
        "advertencias": [],
    }
    texto = json.dumps(payload, ensure_ascii=False, indent=2)
    if response_file:
        try:
            ruta = Path(response_file)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(texto + "\n", encoding="utf-8")
        except Exception as exc:
            print(
                json.dumps(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "comando": comando,
                        "ok": False,
                        "exit_code": 2,
                        "data": None,
                        "errores": [{"codigo": "io_error", "mensaje": str(exc), "detalle": None}],
                        "advertencias": [],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                flush=True,
            )
            return 2
    print(texto, flush=True)
    return int(exit_code)


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="lain_headless", description="CLI local JSON de Lain (esquemas DXF)")
    sub = p.add_subparsers(dest="comando", required=True)

    q = sub.add_parser("info", help="Estado local de Lain")
    q.add_argument("--response-file", default=None)

    q = sub.add_parser("generar", help="Genera un esquema DXF desde un prompt")
    q.add_argument("--prompt", default=None)
    q.add_argument("--prompt-file", default=None, help="Archivo de texto con el prompt")
    q.add_argument("--nombre", default=None, help="Nombre base del archivo")
    q.add_argument("--salida", default=None, help="Ruta .dxf de salida (opcional)")
    q.add_argument("--incluir-svg", action="store_true", help="Incluir vista previa SVG en la respuesta")
    q.add_argument("--timeout", type=int, default=60)
    q.add_argument("--response-file", default=None)

    q = sub.add_parser("validar", help="Inspecciona un DXF existente")
    q.add_argument("--archivo", required=True)
    q.add_argument("--incluir-svg", action="store_true")
    q.add_argument("--response-file", default=None)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = construir_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    comando = getattr(args, "comando", "desconocido")
    response_file = getattr(args, "response_file", None)
    try:
        if comando == "info":
            return _emitir(comando, True, info_lain(), 0, response_file=response_file)
        if comando == "generar":
            prompt = args.prompt
            if args.prompt_file:
                ruta_prompt = Path(args.prompt_file)
                if not ruta_prompt.exists():
                    raise ErrorLain("entrada_invalida", f"No existe prompt-file: {args.prompt_file}", exit_code=2)
                prompt = ruta_prompt.read_text(encoding="utf-8")
            if not prompt:
                raise ErrorLain("entrada_invalida", "Debe indicar --prompt o --prompt-file", exit_code=2)
            data = generar_esquema(
                prompt=prompt,
                nombre=args.nombre,
                salida=args.salida,
                incluir_svg=bool(args.incluir_svg),
                timeout=int(args.timeout),
            )
            return _emitir(comando, True, data, 0, response_file=response_file)
        if comando == "validar":
            data = validar_archivo_dxf(args.archivo, incluir_svg=bool(args.incluir_svg))
            return _emitir(comando, True, data, 0, response_file=response_file)
        raise ErrorLain("comando_invalido", f"Comando no soportado: {comando}", exit_code=2)
    except ErrorLain as exc:
        return _emitir(
            comando,
            False,
            None,
            exc.exit_code,
            errores=[{"codigo": exc.codigo, "mensaje": exc.mensaje, "detalle": exc.detalle}],
            response_file=response_file,
        )
    except Exception as exc:
        import traceback

        traceback.print_exc(file=sys.stderr)
        return _emitir(
            comando,
            False,
            None,
            1,
            errores=[{"codigo": "error_interno", "mensaje": f"{type(exc).__name__}: {exc}", "detalle": None}],
            response_file=response_file,
        )


if __name__ == "__main__":
    raise SystemExit(main())
