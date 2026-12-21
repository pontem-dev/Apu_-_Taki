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
    - PONTEM_API_KEY (variable de entorno, .env o .secrets/)
    - PONTEM_BASE_URL (opcional, default https://api.openai.com/v1)
    - PONTEM_MODEL (opcional, default gpt-4o-mini)
"""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

# Permitir ejecutar como `python src\apu_cli.py` sin fallar al importar src.*
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.layout import Layout
from rich.live import Live
from rich.text import Text
from rich.columns import Columns

# Intentar importar prompt_toolkit para mejor entrada; si no, input simple
try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory
    HAS_PROMPT_TOOLKIT = True
except ImportError:
    HAS_PROMPT_TOOLKIT = False

from src.apu_builder import ApuBuilder
from src.apu_models import ComandoSLASH
from src.apu_repository import (
    conectar_laboratorio,
    listar_borradores,
    obtener_borrador_por_codigo,
    ahora_iso,
    LAB_DIR,
)
from src.apu_excel import exportar_borrador_a_excel, importar_excel_revisado
from src.llm_3 import (
    buscar_clave_por_descripcion,
    buscar_cuadrilla_por_nombre,
    buscar_equipo_por_nombre,
    validar_clave_existe,
)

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
        "Escribe [green]/salir[/green] para salir.",
        border_style="cyan",
    ))
    console.print()


def main() -> None:
    config = cargar_config()
    if not config["api_key"]:
        console.print("[bold red]ERROR:[/bold red] Falta PONTEM_API_KEY. Configúrala en .env, .secrets/ o variable de entorno.")
        console.print("Ejemplo: setx PONTEM_API_KEY \"tu_clave_aqui\"")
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

    while True:
        try:
            # Renderizar layout actual
            layout = Layout()
            layout.split_column(
                Layout(render_estado(sesion), size=5),
                Layout(render_stream(sesion), size=14),
                Layout(render_matriz(sesion), size=12),
            )
            console.print(layout)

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
                    ("/diff", "Ver diferencias IA vs revisión humana"),
                    ("/exportar [archivo.xlsx]", "Exportar borrador activo a Excel"),
                    ("/importar <archivo.xlsx>", "Importar Excel revisado y registrar deltas"),
                    ("/aprobar", "Aprobar borrador activo (requiere revisado_por y aprobado_por)"),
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
                if re.match(r"^[A-Z]{2,}-?\d{3,}$", primer_token):
                    clave_concepto = primer_token
                    concepto = " ".join(argumento.split()[1:]).strip() or argumento

                # Si el último token suena a unidad suelta, la separa
                unidades_sueltas = {"m2","m3","ml","kg","pza","pzs","un","und","unds","ton","lt","hr","jor","dia","día"}
                partes = argumento.split()
                if len(partes) > 1 and partes[-1].lower().strip('".,') in unidades_sueltas:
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
                sesion.limpiar_stream()
                sesion.agregar_stream(f"> /ref {tabla_nombre} '{consulta}'")
                if tabla_nombre == "rendimiento_referencia":
                    res = buscar_clave_por_descripcion(consulta)  # reutiliza búsqueda simple
                    console.print(f"[yellow]Nota: consulta técnica en {tabla_nombre} requiere laboratorio_apu.db poblado.[/yellow]")
                elif tabla_nombre == "consumo_perfil_acero":
                    res = buscar_equipo_por_nombre(consulta)  # placeholder visual
                    console.print(f"[yellow]Nota: consulta técnica en {tabla_nombre} requiere laboratorio_apu.db poblado.[/yellow]")
                else:
                    console.print(f"[red]Tabla no reconocida: {tabla_nombre}[/red]")
                continue

            # --- Mostrar matriz ---
            elif comando == "/matriz":
                console.print(render_matriz(sesion))
                console.input("Presiona Enter para continuar...")
                continue

            # --- Ver diffs (placeholder hasta que se implemente revisión humana) ---
            elif comando == "/diff":
                if not sesion.borrador_actual_payload:
                    console.print("[red]No hay borrador activo. Usa /ver o /apu primero.[/red]")
                    continue
                payload = sesion.borrador_actual_payload
                tabla = Table(title=f"Diferencias — {sesion.borrador_actual_codigo}", show_header=True, header_style="bold yellow")
                tabla.add_column("Campo", width=20)
                tabla.add_column("Valor IA", width=30)
                tabla.add_column("Valor Humano", width=30)
                tabla.add_column("Δ", width=8)
                # Mostrar componentes como diff base (sin humana todavía)
                for c in payload.get("componentes", []):
                    clave = c.get("clave") or c.get("id_temporal") or "—"
                    tabla.add_row(
                        f"{c.get('tipo')} / {clave}",
                        str(c.get("cantidad") or c.get("rendimiento") or "—"),
                        "—",
                        "pendiente",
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
                    resultado = sesion.builder.aprobar_borrador(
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
                aprobado_por = input("Aprobado por (nombre): ").strip() or "ingeniero"
                confirmar = input(f"¿Promover {sesion.borrador_actual_codigo} a costos_canonico.db? (s/N): ").strip().lower()
                if confirmar != "s":
                    console.print("[yellow]Promoción cancelada.[/yellow]")
                    continue
                # Aquí se ejecutaría sql/promocion_apu.sql; por ahora marcamos como promovido en laboratorio
                try:
                    from src.apu_hooks import HooksApu
                    hooks = HooksApu(sesion_id=sesion.sesion_id)
                    # Necesitamos el borrador_id
                    datos = obtener_borrador_por_codigo(sesion.borrador_actual_codigo)
                    if datos:
                        resultado = hooks.ejecutar_promocion(
                            borrador_codigo=sesion.borrador_actual_codigo,
                            aprobado_por=aprobado_por,
                        )
                        console.print(f"[green]✓ Marcado como promovido en laboratorio_apu.db[/green]")
                        console.print("[yellow]Nota: La escritura real en costos_canonico.db requiere ejecutar sql/promocion_apu.sql o scripts/promocionar_apu.py.[/yellow]")
                    else:
                        console.print("[red]Borrador no encontrado en BD de laboratorio.[/red]")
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
