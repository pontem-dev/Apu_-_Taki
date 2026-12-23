"""
src/apu_cli.py
==============
CLI/TUI conversable estilo OpenCode para el laboratorio APU (v2.1.0).

No hay servidor web, no hay GUI, no hay Streamlit. Todo se maneja desde
la terminal con comandos slash y conversación directa con Apu y Tako.

Ejecución:
    python -m src.apu_cli
    o
    python src/apu_cli.py

Requiere:
    - PONTEM_API_KEY (unica fuente: archivo .secrets/.env)
    - PONTEM_BASE_URL (opcional, default https://api.deepseek.com)
    - PONTEM_MODEL (opcional, default deepseek-flash)
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# Permitir ejecutar como `python src\apu_cli.py` sin fallar al importar src.*
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Evitar UnicodeEncodeError en consolas Windows cp1252 / salida redirigida
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.layout import Layout

# Intentar importar prompt_toolkit para mejor entrada; si no, input simple
try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory
    HAS_PROMPT_TOOLKIT = True
except ImportError:
    HAS_PROMPT_TOOLKIT = False

from src.apu_builder import ApuBuilder
from src.apu_repository import (
    listar_borradores,
    obtener_borrador_por_codigo,
    listar_correcciones,
    listar_eventos_borrador,
    listar_insumos_pendientes,
    resolver_insumo_pendiente,
    actualizar_estado_borrador,
    registrar_evento,
    LAB_DIR,
)
from src.apu_excel import exportar_borrador_a_excel, importar_excel_revisado
from src.llm_3 import buscar_clave_por_descripcion

console = Console()

# ---------------------------------------------------------------------------
# Configuración por entorno
# ---------------------------------------------------------------------------


def _leer_env_simple(ruta: str = ".env") -> dict:
    datos = {}
    p = Path(ruta)
    if p.exists():
        for linea in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            linea = linea.strip()
            if not linea or linea.startswith("#") or "=" not in linea:
                continue
            k, v = linea.split("=", 1)
            datos[k.strip()] = v.strip().strip('"').strip("'")
    return datos


def cargar_config() -> dict:
    env = {}
    # Lee exclusivamente de .secrets/.env (ruta absoluta, no variables del sistema)
    secrets_env = LAB_DIR / ".secrets" / ".env"
    if secrets_env.exists():
        env = _leer_env_simple(str(secrets_env))
    return {
        "api_key": env.get("PONTEM_API_KEY", ""),
        "base_url": (env.get("PONTEM_BASE_URL") or "https://api.deepseek.com").rstrip("/"),
        "modelo": env.get("PONTEM_MODEL") or "deepseek-flash",
    }


# ---------------------------------------------------------------------------
# Estado de la sesión interactiva
# ---------------------------------------------------------------------------


class SesionCLI:
    def __init__(self, config: dict):
        self.config = config
        self.sesion_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        self.builder: Optional[ApuBuilder] = None
        self.borrador_actual_codigo: Optional[str] = None
        self.borrador_actual_payload: Optional[dict] = None
        self.stream_lineas: list[str] = []
        self.modo_tako_activo = False

    def agregar_stream(self, texto: str) -> None:
        self.stream_lineas.append(texto)
        if len(self.stream_lineas) > 30:
            self.stream_lineas = self.stream_lineas[-30:]

    def limpiar_stream(self) -> None:
        self.stream_lineas = []


# ---------------------------------------------------------------------------
# Renderizado de paneles
# ---------------------------------------------------------------------------


def render_estado(sesion: SesionCLI) -> Panel:
    presupuesto = ""
    if sesion.builder and sesion.builder.tools:
        p = sesion.builder.tools.presupuesto_disponible()
        presupuesto = (
            f"[cyan]Tools:[/cyan] {p['total_usado']}/{p['total_limite']}  "
            f"[magenta]Propuestas:[/magenta] {p['propuestas_usadas']}/{p['propuestas_limite']}  "
            f"[blue]Técnicas:[/blue] {p['tecnicas_usadas']}/{p['tecnicas_limite']}"
        )
    estado_b = ""
    confianza = ""
    if sesion.borrador_actual_codigo:
        estado_b = f"[green]{sesion.borrador_actual_codigo}[/green]"
        if sesion.borrador_actual_payload:
            confianza = f"[yellow]Confianza: {sesion.borrador_actual_payload.get('confianza_global', 0):.2f}[/yellow]"
    texto = (
        f"[bold]Sesión:[/bold] {sesion.sesion_id}   "
        f"[bold]BD:[/bold] canonico_lab.db [dim](RO)[/dim]   "
        f"{presupuesto}\n"
        f"{estado_b}   {confianza}   "
        f"[dim]Modo Tako: {'ON' if sesion.modo_tako_activo else 'OFF'}[/dim]"
    )
    return Panel(texto, title="Estado del laboratorio", border_style="blue")


def render_stream(sesion: SesionCLI) -> Panel:
    lineas = "\n".join(sesion.stream_lineas[-25:]) if sesion.stream_lineas else "(vacío)"
    return Panel(lineas, title="Stream de ejecución (en vivo)", border_style="green", height=20)


def render_matriz(sesion: SesionCLI) -> Panel:
    if not sesion.borrador_actual_payload:
        return Panel("No hay borrador activo. Usa /apu para generar uno.", title="Matriz de componentes", border_style="red")
    componentes = sesion.borrador_actual_payload.get("componentes", [])
    if not componentes:
        return Panel("El borrador no tiene componentes.", title="Matriz de componentes", border_style="yellow")
    tabla = Table(show_header=True, header_style="bold magenta")
    tabla.add_column("Tipo", style="cyan", width=14)
    tabla.add_column("Clave", style="green", width=12)
    tabla.add_column("Descripción", width=38)
    tabla.add_column("Unidad", width=10)
    tabla.add_column("Modo", width=10)
    tabla.add_column("Cantidad", width=10, justify="right")
    tabla.add_column("Rendimiento", width=11, justify="right")
    tabla.add_column("Desperdicio", width=10, justify="right")
    tabla.add_column("Est.", width=6, justify="center")
    tabla.add_column("Conf.", width=7, justify="right")
    for c in componentes:
        tabla.add_row(
            str(c.get("tipo", "")),
            str(c.get("clave") or c.get("id_temporal") or "—"),
            str(c.get("descripcion", ""))[:36],
            str(c.get("unidad", "")),
            str(c.get("modo_cantidad", "")),
            str(c.get("cantidad") or "—"),
            str(c.get("rendimiento") or "—"),
            str(c.get("factor_desperdicio", 0)),
            "Sí" if c.get("es_estimado") else "No",
            f"{c.get('confianza', 0):.2f}",
        )
    return Panel(tabla, title="Matriz de componentes (APU)", border_style="magenta")


def imprimir_revision(datos: dict) -> None:
    """Muestra el borrador en formato legible para revisión humana (sin truncar)."""
    payload = json.loads(datos["payload_json"])
    encabezado = (
        f"[bold]{escape(str(datos.get('concepto') or ''))}[/bold]\n"
        f"Código: {escape(str(datos.get('borrador_codigo') or ''))} | "
        f"Clave: {escape(str(datos.get('clave_concepto') or '—'))} | "
        f"Unidad: {escape(str(datos.get('unidad') or ''))} | "
        f"Alcance: {escape(str(datos.get('alcance') or ''))} | "
        f"Estado: {escape(str(datos.get('estado') or ''))} | "
        f"Confianza: {datos.get('confianza_global', 0):.2f}"
    )
    if datos.get("base_similar_id"):
        encabezado += f"\nAPU análogo: {escape(str(datos['base_similar_id']))}"
    console.print(Panel(encabezado, title="Revisión del borrador", border_style="cyan"))

    componentes = payload.get("componentes", [])
    for i, c in enumerate(componentes, start=1):
        clave = c.get("clave") or c.get("id_temporal") or "SIN CLAVE"
        extra = ""
        if c.get("es_porcentual"):
            extra += " | PORCENTUAL"
        if c.get("es_estimado"):
            extra += " | ESTIMADO"
        if c.get("requiere_revision"):
            extra += " | REQUIERE REVISIÓN"
        console.print(
            f"[bold]{i:2d}.[/bold] [cyan]{escape(str(c.get('tipo') or ''))}[/cyan] "
            f"[green]{escape(str(clave))}[/green] "
            f"[bold]{escape(str(c.get('descripcion') or ''))}[/bold]"
        )
        if c.get("modo_cantidad") == "rendimiento":
            unidad_base = str(c.get("unidad") or "")
            unidad_tiempo = str(c.get("unidad_tiempo") or "")
            if unidad_base and unidad_tiempo and unidad_tiempo != unidad_base and "/" not in unidad_tiempo:
                unidad_medida = f"{unidad_base}/{unidad_tiempo}"
            else:
                unidad_medida = unidad_tiempo or unidad_base
            medida = f"Rendimiento: {c.get('rendimiento')} {unidad_medida}".strip()
        else:
            medida = f"Cantidad: {c.get('cantidad')} {c.get('unidad') or ''}"
        desperdicio = float(c.get("factor_desperdicio") or 0.0) * 100
        console.print(
            f"    {escape(medida)} | Desperdicio: {desperdicio:g}% | "
            f"Confianza: {float(c.get('confianza') or 0.0):.2f}{extra}",
            highlight=False,
        )
        if c.get("nota"):
            console.print(f"    [dim]Nota: {escape(str(c['nota']))}[/dim]")

    if payload.get("supuestos"):
        console.print("\n[bold]Supuestos:[/bold]")
        for s in payload["supuestos"]:
            console.print(f"  - {escape(str(s))}")
    if payload.get("alertas"):
        console.print("\n[bold]Alertas:[/bold]")
        for a in payload["alertas"]:
            console.print(f"  - {escape(str(a))}")
    pendientes = listar_insumos_pendientes(borrador_id=datos.get("id"))
    if pendientes:
        console.print("\n[bold yellow]Insumos pendientes:[/bold yellow]")
        for p in pendientes:
            console.print(
                f"  - {escape(str(p.get('id_temporal') or ''))} ({escape(str(p.get('tipo') or ''))}, "
                f"{escape(str(p.get('unidad') or ''))}): {escape(str(p.get('descripcion') or ''))}"
            )


def render_borradores_lista(borradores: list[dict]) -> Panel:
    if not borradores:
        return Panel("No hay borradores.", title="Borradores", border_style="yellow")
    tabla = Table(show_header=True, header_style="bold blue")
    tabla.add_column("Código", width=14)
    tabla.add_column("Concepto", width=40)
    tabla.add_column("Clave", width=14)
    tabla.add_column("Estado", width=14)
    tabla.add_column("Confianza", width=10, justify="right")
    tabla.add_column("Creado", width=20)
    for b in borradores[:20]:
        tabla.add_row(
            b.get("borrador_codigo", ""),
            str(b.get("concepto", ""))[:38],
            str(b.get("clave_concepto") or ""),
            b.get("estado", ""),
            f"{b.get('confianza_global', 0):.2f}",
            str(b.get("creado_en", ""))[:19],
        )
    return Panel(tabla, title="Borradores en laboratorio_apu.db", border_style="blue")


# ---------------------------------------------------------------------------
# Parseo de comandos slash
# ---------------------------------------------------------------------------


def parsear_comando(texto: str) -> tuple[str, str]:
    """Devuelve (comando, argumento)."""
    texto = texto.strip()
    if texto.startswith("/"):
        partes = texto.split(" ", 1)
        comando = partes[0].lower()
        argumento = partes[1].strip() if len(partes) > 1 else ""
        return comando, argumento
    return "texto", texto


def _asegurar_builder(sesion: SesionCLI) -> ApuBuilder:
    """Crea el ApuBuilder de la sesión si todavía no existe."""
    if sesion.builder is None:
        sesion.builder = ApuBuilder(
            modelo=sesion.config["modelo"],
            base_url=sesion.config["base_url"],
            api_key=sesion.config["api_key"],
            sesion_id=sesion.sesion_id,
        )
    return sesion.builder


# ---------------------------------------------------------------------------
# Bucle principal
# ---------------------------------------------------------------------------


def banner_inicio(config: dict) -> None:
    console.print()
    console.print(Panel.fit(
        "[bold cyan]PONTEM — Laboratorio de APU[/bold cyan]\n"
        "[bold]Agente Apu[/bold] · Especialista en Análisis de Precios Unitarios\n"
        f"Modelo: [magenta]{config['modelo']}[/magenta]\n"
        "Escribe [green]/apu <tu concepto>[/green] para empezar.\n"
        "Ejemplo: [green]/apu muro de tablaroca de 1/2\"[/green]\n"
        "Escribe [green]/salir[/green] para salir · [green]/ayuda[/green] para ver comandos.",
        border_style="cyan",
    ))
    console.print()


def main() -> None:
    config = cargar_config()
    if not config["api_key"]:
        console.print("[bold red]ERROR:[/bold red] Falta PONTEM_API_KEY en .secrets/.env.")
        console.print(r"Crea C:\Pontem_dev\PU_LAB\.secrets\.env con PONTEM_API_KEY=tu_clave")
        return

    sesion = SesionCLI(config)
    banner_inicio(config)

    if HAS_PROMPT_TOOLKIT:
        try:
            prompt_session = PromptSession(history=FileHistory(str(LAB_DIR / "data" / ".historial_cli")))
        except Exception:
            prompt_session = None
    else:
        prompt_session = None

    ultimo_snapshot = None
    while True:
        try:
            # 4.25: reimprimir layout solo cuando cambia el estado de la sesión
            snapshot = (
                sesion.sesion_id,
                sesion.borrador_actual_codigo,
                sesion.borrador_actual_payload.get("confianza_global")
                if sesion.borrador_actual_payload else None,
                len(sesion.stream_lineas),
                sesion.stream_lineas[-1] if sesion.stream_lineas else "",
                sesion.modo_tako_activo,
                sesion.builder is not None,
            )
            if snapshot != ultimo_snapshot:
                layout = Layout()
                layout.split_column(
                    Layout(render_estado(sesion), size=5),
                    Layout(render_stream(sesion), size=14),
                    Layout(render_matriz(sesion), size=12),
                )
                console.print(layout)
                ultimo_snapshot = snapshot

            if prompt_session:
                user_input = prompt_session.prompt("apu> ").strip()
            else:
                user_input = input("apu> ").strip()

            if not user_input:
                continue

            comando, argumento = parsear_comando(user_input)

            # --- Comandos del sistema ---
            if comando == "/salir":
                console.print("[yellow]Saliendo del laboratorio APU...[/yellow]")
                break

            elif comando == "/nuevo":
                sesion.borrador_actual_codigo = None
                sesion.borrador_actual_payload = None
                sesion.limpiar_stream()
                sesion.sesion_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
                sesion.builder = None
                console.print("[green]✓ Sesión nueva. Borrador activo limpiado.[/green]")
                continue

            elif comando == "/cancelar":
                if not sesion.borrador_actual_codigo:
                    console.print("[yellow]No hay borrador activo.[/yellow]")
                    continue
                codigo = sesion.borrador_actual_codigo
                sesion.borrador_actual_codigo = None
                sesion.borrador_actual_payload = None
                sesion.limpiar_stream()
                console.print(f"[yellow]Borrador {codigo} desactivado (sin cambiar estado en BD).[/yellow]")
                continue

            elif comando == "/rechazar":
                if not sesion.borrador_actual_codigo:
                    console.print("[red]No hay borrador activo. Usa /apu o /ver primero.[/red]")
                    continue
                codigo = sesion.borrador_actual_codigo
                datos = obtener_borrador_por_codigo(codigo)
                if not datos:
                    console.print(f"[red]Borrador no encontrado: {codigo}[/red]")
                    continue
                motivo = argumento or input("Motivo del rechazo (opcional): ").strip()
                actualizar_estado_borrador(codigo, "rechazado")
                try:
                    registrar_evento(
                        evento="rechazo",
                        actor="ingeniero",
                        borrador_id=datos.get("id"),
                        borrador_codigo=codigo,
                        sesion_id=sesion.sesion_id,
                        detalle={"motivo": motivo},
                    )
                except Exception:
                    pass
                sesion.borrador_actual_codigo = None
                sesion.borrador_actual_payload = None
                sesion.limpiar_stream()
                console.print(f"[yellow]✗ Borrador RECHAZADO: {codigo}[/yellow]")
                continue

            elif comando == "/estado":
                codigo = argumento or sesion.borrador_actual_codigo
                if not codigo:
                    console.print("[red]Uso: /estado <código_borrador>[/red]")
                    continue
                datos = obtener_borrador_por_codigo(codigo)
                if not datos:
                    console.print(f"[red]Borrador no encontrado: {codigo}[/red]")
                    continue
                tabla = Table(title=f"Estado de {codigo}", show_header=False)
                tabla.add_column("Campo", style="cyan")
                tabla.add_column("Valor")
                for campo in [
                    "borrador_codigo", "concepto", "unidad", "alcance", "estado",
                    "clave_concepto", "confianza_global", "sesion_id", "proveedor_llm",
                    "modelo_llm", "revisado_por", "aprobado_por", "creado_en",
                    "aprobado_en", "promovido_en",
                ]:
                    if campo in datos:
                        valor = datos.get(campo)
                        tabla.add_row(campo, str(valor if valor is not None else "—"))
                console.print(tabla)
                eventos = listar_eventos_borrador(datos["id"])
                if eventos:
                    t2 = Table(title="Eventos", show_header=True)
                    t2.add_column("Fecha", width=20)
                    t2.add_column("Evento", width=14)
                    t2.add_column("Actor", width=16)
                    t2.add_column("Detalle")
                    for e in eventos:
                        t2.add_row(
                            str(e.get("creado_en", ""))[:19],
                            str(e.get("evento", "")),
                            str(e.get("actor") or ""),
                            str(e.get("detalle_json") or "")[:60],
                        )
                    console.print(t2)
                continue

            elif comando == "/validar":
                codigo = argumento or sesion.borrador_actual_codigo
                if not codigo:
                    console.print("[red]Uso: /validar [código_borrador][/red]")
                    continue
                try:
                    builder = _asegurar_builder(sesion)
                    res = builder.validar_borrador_existente(codigo)
                    color = "green" if res["valido"] else "red"
                    console.print(
                        f"[{color}]Validación {codigo}: "
                        f"{'VÁLIDO' if res['valido'] else 'CON BLOQUEOS'}[/{color}]"
                    )
                    for adv in res["advertencias"]:
                        console.print(f"  [yellow]⚠ {adv}[/yellow]")
                    for blo in res["bloqueos"]:
                        console.print(f"  [red]✗ {blo}[/red]")
                except Exception as e:
                    console.print(f"[red]✗ Error validando: {e}[/red]")
                continue

            elif comando == "/review":
                if not sesion.borrador_actual_codigo:
                    console.print("[red]No hay borrador activo. Usa /apu o /ver primero.[/red]")
                    continue
                partes = argumento.split(" ", 2)
                if len(partes) < 2:
                    console.print("[red]Uso: /review <tipo_delta> <campo_o_componente> [comentario][/red]")
                    continue
                tipo_delta, campo = partes[0], partes[1]
                comentario = partes[2] if len(partes) > 2 else None
                datos = obtener_borrador_por_codigo(sesion.borrador_actual_codigo)
                if not datos:
                    console.print("[red]Borrador no encontrado.[/red]")
                    continue
                try:
                    from src.apu_hooks import HooksApu
                    hooks = HooksApu(sesion_id=sesion.sesion_id, borrador_id=datos["id"])
                    hooks.review(
                        borrador_id=datos["id"],
                        campo_o_componente=campo,
                        tipo_delta=tipo_delta,
                        comentario=comentario,
                        revisado_por="ingeniero",
                    )
                    console.print(f"[green]✓ Revisión registrada: {campo} ({tipo_delta})[/green]")
                except Exception as e:
                    console.print(f"[red]✗ Error registrando revisión: {e}[/red]")
                continue

            elif comando == "/pendientes":
                codigo = argumento or sesion.borrador_actual_codigo
                datos = obtener_borrador_por_codigo(codigo) if codigo else None
                pendientes = listar_insumos_pendientes(
                    borrador_id=datos["id"] if datos else None
                )
                if not pendientes:
                    console.print("[green]No hay insumos pendientes.[/green]")
                    continue
                t_pend = Table(
                    title=f"Insumos pendientes{f' — {codigo}' if codigo else ''}",
                    show_header=True,
                    header_style="bold yellow",
                )
                t_pend.add_column("id_temporal", width=30)
                t_pend.add_column("Tipo", width=12)
                t_pend.add_column("Unidad", width=8)
                t_pend.add_column("Descripción")
                for p in pendientes:
                    t_pend.add_row(
                        str(p.get("id_temporal") or ""),
                        str(p.get("tipo") or ""),
                        str(p.get("unidad") or ""),
                        str(p.get("descripcion") or "")[:80],
                    )
                console.print(t_pend)
                console.print(
                    "[dim]Resuelve con: /resolver <id_temporal> <clave_oficial>[/dim]"
                )
                continue

            elif comando == "/resolver":
                partes = argumento.split()
                if len(partes) != 2:
                    console.print("[red]Uso: /resolver <id_temporal> <clave_oficial>[/red]")
                    continue
                id_temporal, clave_oficial = partes[0], partes[1]
                try:
                    res = resolver_insumo_pendiente(id_temporal, clave_oficial)
                    console.print(
                        f"[green]✓ Insumo {id_temporal} → {clave_oficial} "
                        f"({res['estado']})[/green]"
                    )
                    if sesion.borrador_actual_codigo:
                        datos = obtener_borrador_por_codigo(sesion.borrador_actual_codigo)
                        if datos:
                            sesion.borrador_actual_payload = json.loads(datos["payload_json"])
                            try:
                                registrar_evento(
                                    evento="revision",
                                    actor="ingeniero",
                                    borrador_id=datos.get("id"),
                                    borrador_codigo=sesion.borrador_actual_codigo,
                                    sesion_id=sesion.sesion_id,
                                    detalle={
                                        "id_temporal": id_temporal,
                                        "clave_oficial": clave_oficial,
                                    },
                                )
                            except Exception:
                                pass
                except Exception as e:
                    console.print(f"[red]✗ Error resolviendo insumo: {e}[/red]")
                continue

            elif comando == "/lista":
                borradores = listar_borradores()
                console.print(render_borradores_lista(borradores))
                console.input("Presiona Enter para continuar...")
                continue

            elif comando == "/ver":
                if not argumento:
                    console.print("[red]Uso: /ver <código_borrador>[/red]")
                    continue
                datos = obtener_borrador_por_codigo(argumento)
                if not datos:
                    console.print(f"[red]Borrador no encontrado: {argumento}[/red]")
                    continue
                sesion.borrador_actual_codigo = argumento
                sesion.borrador_actual_payload = json.loads(datos["payload_json"])
                sesion.agregar_stream(f"Cargado borrador {argumento} (estado: {datos['estado']})")
                continue

            elif comando == "/revisar":
                codigo = argumento.strip() or sesion.borrador_actual_codigo
                if not codigo:
                    console.print("[red]Uso: /revisar [código_borrador][/red]")
                    continue
                datos = obtener_borrador_por_codigo(codigo)
                if not datos:
                    console.print(f"[red]Borrador no encontrado: {codigo}[/red]")
                    continue
                sesion.borrador_actual_codigo = codigo
                sesion.borrador_actual_payload = json.loads(datos["payload_json"])
                imprimir_revision(datos)
                continue

            elif comando == "/ayuda" or comando == "/help":
                consola_ayuda = Table(title="Comandos disponibles", show_header=True, header_style="bold green")
                consola_ayuda.add_column("Comando", style="cyan")
                consola_ayuda.add_column("Descripción")
                filas = [
                    ("/apu <texto>", "Generar borrador de APU para un concepto"),
                    ("/tako <instrucción>", "Modo Tako: cuantificación de takeoffs"),
                    ("/buscar <texto>", "Buscar insumo/cuadrilla/equipo en catálogo"),
                    ("/ref <tabla> <consulta>", "Consultar referencia técnica (rendimiento/consumo)"),
                    ("/matriz", "Mostrar matriz de componentes del borrador activo"),
                    ("/revisar [código]", "Revisión legible con descripciones completas, notas y alertas"),
                    ("/diff", "Ver diferencias IA vs revisión humana"),
                    ("/exportar [archivo.xlsx]", "Exportar borrador activo a Excel"),
                    ("/importar <archivo.xlsx>", "Importar Excel revisado y registrar deltas"),
                    ("/review <tipo_delta> <campo> [comentario]", "Registrar corrección humana sobre el borrador activo"),
                    ("/pendientes [código]", "Listar insumos pendientes de asignar clave oficial"),
                    ("/resolver <id_temporal> <clave>", "Asignar clave oficial a un insumo pendiente del borrador"),
                    ("/validar [código]", "Ejecutar validación/guardrails sobre un borrador"),
                    ("/estado [código]", "Ver estado detallado y eventos de un borrador"),
                    ("/aprobar", "Aprobar borrador activo (requiere revisado_por y aprobado_por)"),
                    ("/rechazar [motivo]", "Rechazar el borrador activo"),
                    ("/cancelar", "Desactivar el borrador activo sin tocar la BD"),
                    ("/nuevo", "Limpiar borrador activo y empezar sesión nueva"),
                    ("/promover", "Promover borrador aprobado a SQL canónica"),
                    ("/lista", "Listar borradores en laboratorio_apu.db"),
                    ("/ver <código>", "Cargar un borrador existente como activo"),
                    ("/salir", "Salir del CLI"),
                ]
                for c, d in filas:
                    consola_ayuda.add_row(c, d)
                console.print(consola_ayuda)
                continue

            # --- Generar borrador con Apu ---
            elif comando == "/apu":
                if not argumento:
                    console.print("[red]Dime qué concepto necesitas. Ejemplo:[/red]")
                    console.print("  /apu muro de tablaroca de 1/2\" de doble cara")
                    continue

                concepto = argumento.strip()
                unidad = "m2"          # por defecto; Apu la ajustará si es necesario
                alcance = "ambiguo"    # siempre ambos: suministro + instalación
                clave_concepto = None

                # Detectar si el primer token es una clave tipo PRE-XXXX
                primer_token = argumento.split()[0] if argumento.split() else ""
                if re.match(r"^[A-Z]{2,}-\d{2,}$", primer_token):
                    clave_concepto = primer_token
                    concepto = " ".join(argumento.split()[1:]).strip() or argumento

                # Si el último token suena a unidad suelta, la separa
                # (4.24: solo si quedan al menos 2 palabras de concepto, para no romper "muro m2")
                unidades_sueltas = {"m2","m3","ml","kg","pza","pzs","un","und","unds","ton","lt","hr","jor","dia","día"}
                partes = argumento.split()
                if len(partes) > 2 and partes[-1].lower().strip('".,') in unidades_sueltas:
                    unidad = partes[-1].lower().strip('".,')
                    concepto = " ".join(partes[:-1]).strip()

                sesion.limpiar_stream()
                sesion.agregar_stream(f"> /apu '{concepto}' (unidad: {unidad}, alcance: suministro + instalación)")
                sesion.builder = ApuBuilder(
                    modelo=config["modelo"],
                    base_url=config["base_url"],
                    api_key=config["api_key"],
                    sesion_id=sesion.sesion_id,
                )
                try:
                    resultado = sesion.builder.generar_borrador(
                        concepto=concepto,
                        unidad=unidad,
                        alcance=alcance,
                        clave_concepto=clave_concepto,
                    )
                    sesion.borrador_actual_codigo = resultado["borrador_codigo"]
                    sesion.borrador_actual_payload = resultado["payload"]
                    sesion.agregar_stream(f"✓ Borrador generado: {resultado['borrador_codigo']}")
                    sesion.agregar_stream(f"  Componentes: {resultado['componentes']} | Alertas: {len(resultado['alertas'])}")
                    for a in resultado["alertas"]:
                        sesion.agregar_stream(f"  ⚠ {a}")
                    console.print(render_matriz(sesion))
                except Exception as e:
                    sesion.agregar_stream(f"✗ Error: {e}")
                continue

            # --- Modo Tako ---
            elif comando == "/tako":
                if not argumento:
                    console.print("[red]Uso: /tako <instrucción de cuantificación>[/red]")
                    continue
                sesion.modo_tako_activo = True
                sesion.limpiar_stream()
                sesion.agregar_stream(f"> /tako '{argumento}'")
                if not sesion.builder:
                    sesion.builder = ApuBuilder(
                        modelo=config["modelo"],
                        base_url=config["base_url"],
                        api_key=config["api_key"],
                        sesion_id=sesion.sesion_id,
                    )
                try:
                    resultado = sesion.builder.modo_tako(instruccion=argumento)
                    sesion.agregar_stream("✓ Tako ha cuantificado:")
                    console.print(json.dumps(resultado["resultado"], ensure_ascii=False, indent=2))
                except Exception as e:
                    sesion.agregar_stream(f"✗ Error Tako: {e}")
                continue

            # --- Buscar en catálogo ---
            elif comando == "/buscar":
                if not argumento:
                    console.print("[red]Uso: /buscar <texto>[/red]")
                    continue
                sesion.limpiar_stream()
                sesion.agregar_stream(f"> /buscar '{argumento}'")
                resultados = buscar_clave_por_descripcion(argumento)
                if resultados:
                    tabla = Table(title=f"Resultados para '{argumento}'", show_header=True, header_style="bold green")
                    tabla.add_column("Clave", width=14)
                    tabla.add_column("Descripción", width=40)
                    tabla.add_column("Tipo", width=12)
                    tabla.add_column("Unidad", width=10)
                    for r in resultados:
                        tabla.add_row(r["clave"], r["descripcion"][:38], r["tipo"], r["unidad"])
                    console.print(tabla)
                    sesion.agregar_stream(f"  Encontrados: {len(resultados)}")
                else:
                    console.print("[yellow]No se encontraron coincidencias en el catálogo.[/yellow]")
                    sesion.agregar_stream("  No se encontraron coincidencias.")
                continue

            # --- Consultar referencia técnica ---
            elif comando == "/ref":
                partes = argumento.split(" ", 1)
                if len(partes) < 2:
                    console.print("[red]Uso: /ref <tabla> <consulta>[/red]")
                    console.print("Tablas: rendimiento_referencia, consumo_perfil_acero")
                    continue
                tabla_nombre = partes[0]
                consulta = partes[1]
                tablas_ref = (
                    "v_concepto_rendimientos_ref",
                    "v_receta_componentes",
                    "rendimientos_referencia",
                    "v_elementos_pesos_insumos",
                )
                if tabla_nombre not in tablas_ref:
                    console.print(f"[red]Tabla no reconocida: {tabla_nombre}[/red]")
                    console.print("Tablas: " + ", ".join(tablas_ref))
                    continue
                sesion.limpiar_stream()
                sesion.agregar_stream(f"> /ref {tabla_nombre} '{consulta}'")
                try:
                    from src.apu_tools import HerramientasApu
                    from src.apu_models import ConsultarReferenciaTecnicaArgs
                    h = HerramientasApu(sesion_id=sesion.sesion_id)
                    res = h.consultar_referencia_tecnica(
                        ConsultarReferenciaTecnicaArgs(tabla=tabla_nombre, consulta=consulta)
                    )
                    filas_ref = res.get("resultados", [])
                    if not filas_ref:
                        console.print(
                            f"[yellow]Sin resultados en {tabla_nombre}. "
                            "(La tabla puede no estar poblada en canonico_lab.db)[/yellow]"
                        )
                    else:
                        for fila_ref in filas_ref:
                            console.print(json.dumps(fila_ref, ensure_ascii=False))
                except Exception as e:
                    console.print(f"[red]✗ Error consultando referencia técnica: {e}[/red]")
                continue

            # --- Mostrar matriz ---
            elif comando == "/matriz":
                console.print(render_matriz(sesion))
                console.input("Presiona Enter para continuar...")
                continue

            # --- Ver diffs reales (apu_correccion) ---
            elif comando == "/diff":
                if not sesion.borrador_actual_codigo:
                    console.print("[red]No hay borrador activo. Usa /ver o /apu primero.[/red]")
                    continue
                datos = obtener_borrador_por_codigo(sesion.borrador_actual_codigo)
                if not datos:
                    console.print("[red]Borrador no encontrado.[/red]")
                    continue
                correcciones = listar_correcciones(datos["id"])
                if not correcciones:
                    console.print("[yellow]Sin correcciones humanas registradas para este borrador.[/yellow]")
                    continue
                tabla = Table(
                    title=f"Diferencias IA vs humano — {sesion.borrador_actual_codigo}",
                    show_header=True, header_style="bold yellow",
                )
                tabla.add_column("Campo/Componente", width=26)
                tabla.add_column("Tipo delta", width=16)
                tabla.add_column("Valor IA", width=26)
                tabla.add_column("Valor humano", width=26)
                tabla.add_column("Comentario", width=24)
                for c in correcciones:
                    tabla.add_row(
                        str(c.get("campo_o_componente") or ""),
                        str(c.get("tipo_delta") or ""),
                        str(c.get("valor_ia_json") or "—")[:26],
                        str(c.get("valor_humano_json") or "—")[:26],
                        str(c.get("comentario") or "")[:24],
                    )
                console.print(tabla)
                console.input("Presiona Enter para continuar...")
                continue

            # --- Exportar a Excel ---
            elif comando == "/exportar":
                if not sesion.borrador_actual_codigo:
                    console.print("[red]No hay borrador activo. Usa /apu o /ver primero.[/red]")
                    continue
                partes = argumento.split()
                salida = partes[0] if partes else f"export_{sesion.borrador_actual_codigo}.xlsx"
                try:
                    ruta = exportar_borrador_a_excel(sesion.borrador_actual_codigo, salida)
                    console.print(f"[green]✓ Exportado: {ruta}[/green]")
                    sesion.agregar_stream(f"✓ Exportado a {ruta}")
                except Exception as e:
                    console.print(f"[red]✗ Error exportando: {e}[/red]")
                continue

            # --- Importar Excel revisado ---
            elif comando == "/importar":
                if not argumento:
                    console.print("[red]Uso: /importar <archivo.xlsx> [revisado_por][/red]")
                    continue
                partes = argumento.split()
                archivo = partes[0]
                revisado_por = partes[1] if len(partes) > 1 else "ingeniero"
                if not sesion.borrador_actual_codigo:
                    console.print("[red]No hay borrador activo. Usa /apu o /ver primero.[/red]")
                    continue
                try:
                    resultado = importar_excel_revisado(
                        borrador_codigo=sesion.borrador_actual_codigo,
                        entrada_xlsx=archivo,
                        revisado_por=revisado_por,
                    )
                    console.print(f"[green]✓ Importado. Deltas registrados: {resultado['deltas_registrados']}[/green]")
                    for d in resultado["deltas"][:10]:
                        console.print(f"  • {d['campo_o_componente']}: {d['valor_ia']} → {d['valor_humano']}")
                except Exception as e:
                    console.print(f"[red]✗ Error importando: {e}[/red]")
                continue

            # --- Aprobar borrador ---
            elif comando == "/aprobar":
                if not sesion.borrador_actual_codigo:
                    console.print("[red]No hay borrador activo. Usa /apu o /ver primero.[/red]")
                    continue
                revisado_por = input("Revisado por (nombre): ").strip() or "ingeniero"
                aprobado_por = input("Aprobado por (nombre): ").strip() or "ingeniero"
                try:
                    builder = _asegurar_builder(sesion)
                    resultado = builder.aprobar_borrador(
                        borrador_codigo=sesion.borrador_actual_codigo,
                        revisado_por=revisado_por,
                        aprobado_por=aprobado_por,
                    )
                    console.print(f"[green]✓ Borrador APROBADO: {resultado['borrador_codigo']}[/green]")
                    sesion.agregar_stream(f"✓ Aprobado por {aprobado_por}")
                except Exception as e:
                    console.print(f"[red]✗ Error aprobando: {e}[/red]")
                continue

            # --- Promover a SQL canónica ---
            elif comando == "/promover":
                if not sesion.borrador_actual_codigo:
                    console.print("[red]No hay borrador activo. Usa /apu o /ver primero.[/red]")
                    continue
                from scripts.promocionar_apu import promover as _promover
                aprobado_por = input("Aprobado por (nombre): ").strip() or "ingeniero"
                confirmar = input(f"¿Promover {sesion.borrador_actual_codigo} a costos_canonico.db? (s/N): ").strip().lower()
                if confirmar != "s":
                    console.print("[yellow]Promoción cancelada.[/yellow]")
                    continue
                try:
                    resultado = _promover(
                        borrador_codigo=sesion.borrador_actual_codigo,
                        aprobado_por=aprobado_por,
                    )
                    console.print(f"[green]✓ APU promovido a producción[/green]")
                    console.print(f"  Concepto ID: {resultado['concepto_id_produccion']}")
                    console.print(f"  APU ID:      {resultado['apu_id_produccion']}")
                    console.print(f"  Componentes: {resultado['componentes_insertados']}")
                    console.print(f"  Region:      {resultado['region']}")
                    for adv in resultado.get("advertencias", []):
                        console.print(f"  [yellow]Advertencia: {adv}[/yellow]")
                except Exception as e:
                    console.print(f"[red]✗ Error promoviendo: {e}[/red]")
                continue

            # --- Texto libre: conversación directa ---
            elif comando == "texto":
                sesion.limpiar_stream()
                sesion.agregar_stream(f"> {argumento}")
                if not sesion.builder:
                    sesion.builder = ApuBuilder(
                        modelo=config["modelo"],
                        base_url=config["base_url"],
                        api_key=config["api_key"],
                        sesion_id=sesion.sesion_id,
                    )
                try:
                    resultado = sesion.builder.generar_borrador(
                        concepto=argumento,
                        unidad="m2",
                        alcance="ambiguo",
                    )
                    sesion.borrador_actual_codigo = resultado["borrador_codigo"]
                    sesion.borrador_actual_payload = resultado["payload"]
                    sesion.agregar_stream(f"✓ Borrador generado: {resultado['borrador_codigo']}")
                    sesion.agregar_stream(f"  Componentes: {resultado['componentes']} | Alertas: {len(resultado['alertas'])}")
                    for a in resultado["alertas"]:
                        sesion.agregar_stream(f"  ⚠ {a}")
                    console.print(render_matriz(sesion))
                except Exception as e:
                    sesion.agregar_stream(f"✗ Error: {e}")
                continue

            else:
                console.print(f"[red]Comando desconocido: {comando}[/red]")
                console.print("Escribe /ayuda para ver comandos disponibles.")

        except KeyboardInterrupt:
            console.print("\n[yellow]Interrumpido. Escribe /salir para salir limpiamente.[/yellow]")
            continue
        except EOFError:
            break

    console.print("[bold]Sesión finalizada.[/bold]")


if __name__ == "__main__":
    import re  # usado en /apu para detectar claves
    main()
