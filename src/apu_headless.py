"""
src/apu_headless.py
===================
CLI local headless de PONTEM APU para consumo por otros repos/front ends.

Contrato: docs/CONTRATO_CLI_APU.md
- stdout: un único documento JSON UTF-8 (sin texto extra).
- stderr: progreso/diagnóstico (incluye [tool] del agente).
- Sin Streamlit, sin servidor, sin HTTPS.
- Configuración LLM: C:\\Pontem_dev\\PU_LAB\\.secrets\\.env

Ejemplos:
    python -m src.apu_headless info
    python -m src.apu_headless listar --estado aprobado
    python -m src.apu_headless generar --concepto "muro de block 15 cm" --unidad m2
    python -m src.apu_headless normalizar --texto "0.5 m3 concreto f'c=250"
    python -m src.apu_headless obtener --borrador BR-...
    python -m src.apu_headless crear-manual --request-file req.json --response-file resp.json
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

from src import apu_service  # noqa: E402
from src.apu_service import ErrorServicio, SCHEMA_VERSION  # noqa: E402


def _add_output_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--response-file",
        default=None,
        help="Ruta opcional para escribir también el mismo JSON de respuesta.",
    )


def _add_request_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--request-file", default=None, help="Archivo JSON de entrada (o '-' para stdin).")
    parser.add_argument("--request-json", default=None, help="JSON de entrada inline.")
    _add_output_args(parser)


def _leer_request(args: argparse.Namespace) -> dict[str, Any]:
    texto: Optional[str] = None
    if getattr(args, "request_file", None):
        ruta = args.request_file
        if ruta == "-":
            texto = sys.stdin.read()
        else:
            p = Path(ruta)
            if not p.exists():
                raise ErrorServicio("entrada_invalida", f"No existe request-file: {ruta}", exit_code=2)
            texto = p.read_text(encoding="utf-8")
    elif getattr(args, "request_json", None):
        texto = args.request_json
    if texto is None:
        raise ErrorServicio(
            "entrada_invalida",
            "Debe indicar --request-file o --request-json",
            exit_code=2,
        )
    try:
        data = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise ErrorServicio("entrada_invalida", f"JSON de entrada inválido: {exc}", exit_code=2)
    if not isinstance(data, dict):
        raise ErrorServicio("entrada_invalida", "El request JSON debe ser un objeto", exit_code=2)
    return data


def _emitir(
    comando: str,
    ok: bool,
    data: Any = None,
    exit_code: int = 0,
    errores: Optional[list[dict[str, Any]]] = None,
    advertencias: Optional[list[Any]] = None,
    response_file: Optional[str] = None,
) -> int:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "comando": comando,
        "ok": bool(ok),
        "exit_code": int(exit_code),
        "data": data,
        "errores": errores or [],
        "advertencias": advertencias or [],
    }
    texto = json.dumps(payload, ensure_ascii=False, indent=2)
    if response_file:
        try:
            ruta = Path(response_file)
            ruta.parent.mkdir(parents=True, exist_ok=True)
            ruta.write_text(texto + "\n", encoding="utf-8")
        except Exception as exc:
            payload_err = {
                "schema_version": SCHEMA_VERSION,
                "comando": comando,
                "ok": False,
                "exit_code": 2,
                "data": None,
                "errores": [{"codigo": "io_error", "mensaje": f"No se pudo escribir response-file: {exc}", "detalle": None}],
                "advertencias": [],
            }
            print(json.dumps(payload_err, ensure_ascii=False, indent=2), flush=True)
            return 2
    print(texto, flush=True)
    return int(exit_code)


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="apu_headless",
        description="CLI local JSON de PONTEM APU (sin Streamlit, sin red propia).",
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("info", help="Estado local del laboratorio (sin secretos)")
    _add_output_args(p)

    p = sub.add_parser("generar", help="Genera borrador de APU con Apu")
    p.add_argument("--concepto", required=True)
    p.add_argument("--unidad", default="m2")
    p.add_argument("--alcance", default="ambiguo", choices=["ambiguo", "suministro_colocacion", "suministro"])
    p.add_argument("--clave-concepto", default=None)
    p.add_argument("--sesion-id", default=None)
    _add_output_args(p)

    p = sub.add_parser("normalizar", help="Normaliza un texto de insumo contra catálogo")
    p.add_argument("--texto", required=True)
    p.add_argument("--tipo", default=None, choices=["material", "mano_obra", "equipo", "herramienta", "auxiliar"])
    p.add_argument("--limite", type=int, default=8)
    _add_output_args(p)

    p = sub.add_parser("normalizar-lineas", help="Normaliza varias líneas (un insumo por línea)")
    p.add_argument("--texto", default=None)
    p.add_argument("--archivo", default=None)
    p.add_argument("--limite-por-linea", type=int, default=8)
    _add_output_args(p)

    p = sub.add_parser("crear-manual", help="Crea borrador manual con componentes normalizados")
    _add_request_args(p)

    p = sub.add_parser("obtener", help="Obtiene un borrador por código")
    p.add_argument("--borrador", required=True)
    p.add_argument("--sin-pendientes", action="store_true")
    _add_output_args(p)

    p = sub.add_parser("listar", help="Lista borradores del laboratorio")
    p.add_argument("--estado", default=None)
    p.add_argument("--limite", type=int, default=50)
    _add_output_args(p)

    p = sub.add_parser("validar", help="Valida un borrador (guardrails + pre-promoción)")
    p.add_argument("--borrador", required=True)
    _add_output_args(p)

    p = sub.add_parser("editar-componentes", help="Reemplaza componentes de un borrador editable")
    _add_request_args(p)

    p = sub.add_parser("agregar-componentes", help="Agrega componentes manuales a un borrador")
    _add_request_args(p)

    p = sub.add_parser("crear-insumo-faltante", help="Crea insumo pendiente con id_temporal")
    _add_request_args(p)

    p = sub.add_parser("resolver-pendiente", help="Asigna clave oficial a un insumo pendiente")
    p.add_argument("--id-temporal", required=True)
    p.add_argument("--clave-oficial", required=True)
    p.add_argument("--estado", default="aprobado", choices=["aprobado", "fusionado", "descartado"])
    _add_output_args(p)

    p = sub.add_parser("aprobar", help="Aprueba un borrador (valida guardrails)")
    p.add_argument("--borrador", required=True)
    p.add_argument("--revisado-por", default="USUARIO")
    p.add_argument("--aprobado-por", default="USUARIO")
    _add_output_args(p)

    p = sub.add_parser("rechazar", help="Rechaza un borrador")
    p.add_argument("--borrador", required=True)
    p.add_argument("--motivo", default="")
    p.add_argument("--actor", default="USUARIO")
    _add_output_args(p)

    p = sub.add_parser("exportar-excel", help="Exporta un borrador a Excel")
    p.add_argument("--borrador", required=True)
    p.add_argument("--salida", default=None)
    _add_output_args(p)

    p = sub.add_parser("importar-excel", help="Importa Excel revisado y registra deltas")
    p.add_argument("--borrador", required=True)
    p.add_argument("--archivo", required=True)
    p.add_argument("--revisado-por", default="USUARIO")
    _add_output_args(p)

    p = sub.add_parser("promover", help="Promoción controlada a producción (requiere --confirmar)")
    p.add_argument("--borrador", required=True)
    p.add_argument("--aprobado-por", default="USUARIO")
    p.add_argument("--confirmar", action="store_true")
    _add_output_args(p)

    p = sub.add_parser(
        "promover-staging",
        help="Registra un borrador aprobado en costos_staging.db (Fase 2; nunca toca la canónica)",
    )
    p.add_argument("--borrador", default=None)
    p.add_argument("--aprobado-por", default=None)
    p.add_argument("--staging-db", default=None)
    p.add_argument("--notas", default=None)
    _add_request_args(p)
    return parser


def _despachar(args: argparse.Namespace) -> tuple[Any, list[Any]]:
    cmd = args.comando
    if cmd == "info":
        return apu_service.info(), []
    if cmd == "generar":
        data = apu_service.generar(
            concepto=args.concepto,
            unidad=args.unidad,
            alcance=args.alcance,
            clave_concepto=args.clave_concepto,
            sesion_id=args.sesion_id,
        )
        return data, data.get("advertencias") or []
    if cmd == "normalizar":
        return apu_service.normalizar(args.texto, tipo_opcional=args.tipo, limite=args.limite), []
    if cmd == "normalizar-lineas":
        texto = args.texto
        if args.archivo:
            p = Path(args.archivo)
            if not p.exists():
                raise ErrorServicio("entrada_invalida", f"No existe archivo: {args.archivo}", exit_code=2)
            texto = p.read_text(encoding="utf-8")
        if not texto:
            raise ErrorServicio("entrada_invalida", "Debe indicar --texto o --archivo", exit_code=2)
        return apu_service.normalizar_lineas(texto, limite_por_linea=args.limite_por_linea), []
    if cmd == "crear-manual":
        return apu_service.crear_manual(_leer_request(args)), []
    if cmd == "obtener":
        return apu_service.obtener(args.borrador, incluir_pendientes=not args.sin_pendientes), []
    if cmd == "listar":
        return apu_service.listar(estado=args.estado, limite=args.limite), []
    if cmd == "validar":
        data = apu_service.validar(args.borrador)
        return data, data.get("advertencias") or []
    if cmd == "editar-componentes":
        return apu_service.editar_componentes(_leer_request(args)), []
    if cmd == "agregar-componentes":
        return apu_service.agregar_componentes(_leer_request(args)), []
    if cmd == "crear-insumo-faltante":
        return apu_service.crear_insumo_faltante(_leer_request(args)), []
    if cmd == "resolver-pendiente":
        return apu_service.resolver_pendiente(args.id_temporal, args.clave_oficial, estado=args.estado), []
    if cmd == "aprobar":
        return apu_service.aprobar(
            args.borrador, revisado_por=args.revisado_por, aprobado_por=args.aprobado_por
        ), []
    if cmd == "rechazar":
        return apu_service.rechazar(args.borrador, motivo=args.motivo, actor=args.actor), []
    if cmd == "exportar-excel":
        return apu_service.exportar_excel(args.borrador, salida=args.salida), []
    if cmd == "importar-excel":
        return apu_service.importar_excel(args.borrador, args.archivo, revisado_por=args.revisado_por), []
    if cmd == "promover":
        return apu_service.promover(
            args.borrador, aprobado_por=args.aprobado_por, confirmar=bool(args.confirmar)
        ), []
    if cmd == "promover-staging":
        req: dict[str, Any] = {}
        if getattr(args, "request_file", None) or getattr(args, "request_json", None):
            req = _leer_request(args)
        borrador = (
            getattr(args, "borrador", None)
            or req.get("borrador")
            or req.get("borrador_codigo")
        )
        if not borrador:
            raise ErrorServicio(
                "entrada_invalida", "Debe indicar --borrador (o borrador/borrador_codigo en request)", exit_code=2
            )
        aprobado_por = (
            getattr(args, "aprobado_por", None)
            or req.get("aprobado_por")
            or req.get("actor")
            or "USUARIO"
        )
        staging_db = getattr(args, "staging_db", None) or req.get("staging_db")
        notas = getattr(args, "notas", None)
        if notas is None:
            notas = req.get("notas") or ""
        data = apu_service.promover_staging(
            borrador_codigo=str(borrador),
            aprobado_por=str(aprobado_por),
            staging_db=str(staging_db) if staging_db else None,
            notas=str(notas),
        )
        advertencias = data.pop("advertencias", []) or []
        return data, advertencias
    raise ErrorServicio("comando_invalido", f"Comando no soportado: {cmd}", exit_code=2)


def main(argv: Optional[list[str]] = None) -> int:
    parser = construir_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    comando = getattr(args, "comando", "desconocido")
    response_file = getattr(args, "response_file", None)
    try:
        data, advertencias = _despachar(args)
        return _emitir(
            comando,
            ok=True,
            data=data,
            exit_code=0,
            advertencias=advertencias,
            response_file=response_file,
        )
    except ErrorServicio as exc:
        return _emitir(
            comando,
            ok=False,
            data=None,
            exit_code=exc.exit_code,
            errores=[{"codigo": exc.codigo, "mensaje": exc.mensaje, "detalle": exc.detalle}],
            response_file=response_file,
        )
    except Exception as exc:
        import traceback

        traceback.print_exc(file=sys.stderr)
        return _emitir(
            comando,
            ok=False,
            data=None,
            exit_code=1,
            errores=[{"codigo": "error_interno", "mensaje": f"{type(exc).__name__}: {exc}", "detalle": None}],
            response_file=response_file,
        )


if __name__ == "__main__":
    raise SystemExit(main())
