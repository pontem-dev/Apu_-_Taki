"""
generar_borrador_con_ia.py
==========================

Genera un borrador de APU (estado borrador_ia) para un concepto sin APU,
usando un LLM servido por API key (endpoint OpenAI-compatible) en lugar de
modelo local.

El LLM recibe como contexto:
  * El concepto (clave, descripcion, unidad, paquete, nivel_1...nivel_4).
  * Insumos, cuadrillas y equipos relevantes de canonico_lab.db.
  * APUs similares de mismo rubro desde data/exports/apus_similares.csv.

El modelo devuelve el borrador en JSON (formato de Apu, docs/prompt_apu.md)
y se guarda en data/borradores/BR-<clave>.json listo para revisión humana.

Requisitos de entorno:
  export PONTEM_API_KEY="tu_api_key"
  export PONTEM_BASE_URL="https://api.tuproveedor.com/v1"  # opcional, default OpenAI
  export PONTEM_MODEL="tu-modelo"                          # opcional

Uso:
    python scripts\generar_borrador_con_ia.py PRE-0023
    python scripts\generar_borrador_con_ia.py PRE-0023 --api-key xxx --base-url https://... --model qwen-32b
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

# ---------------------------------------------------------------------------
# Rutas del laboratorio
# ---------------------------------------------------------------------------
LAB_DIR = Path(__file__).resolve().parent.parent
DB_PATH = LAB_DIR / "canonico_lab.db"
BORRADORES_DIR = LAB_DIR / "data" / "borradores"
EXPORTS_DIR = LAB_DIR / "data" / "exports"
APUS_SIMILARES_CSV = EXPORTS_DIR / "apus_similares.csv"
CONCEPTOS_SIN_APU_CSV = EXPORTS_DIR / "conceptos_sin_apu.csv"
PROMPT_APU_PATH = LAB_DIR / "docs" / "prompt_apu.md"

# ---------------------------------------------------------------------------
# Configuración por variables de entorno (API key, no local)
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
    env = _leer_env_simple()
    secrets_dir = Path(".secrets")
    if secrets_dir.exists() and secrets_dir.is_dir():
        for archivo in secrets_dir.iterdir():
            if archivo.is_file() and not archivo.name.startswith("."):
                try:
                    valor = archivo.read_text(encoding="utf-8", errors="ignore").splitlines()
                    valor = next((l.strip() for l in valor if l.strip() and not l.startswith("#")), "")
                    if valor:
                        env[archivo.name] = valor.strip().strip('"').strip("'")
                except Exception:
                    pass

    return {
        "api_key": (
            os.environ.get("PONTEM_API_KEY")
            or env.get("PONTEM_API_KEY")
            or os.environ.get("API_KEY")
            or env.get("API_KEY")
            or ""
        ),
        "base_url": (
            os.environ.get("PONTEM_BASE_URL")
            or env.get("PONTEM_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/"),
        "model": (
            os.environ.get("PONTEM_MODEL")
            or env.get("PONTEM_MODEL")
            or "gpt-4o-mini"
        ),
        "temperature": float(
            os.environ.get("PONTEM_TEMPERATURE")
            or env.get("PONTEM_TEMPERATURE")
            or 0
        ),
        "max_tokens": int(
            os.environ.get("PONTEM_MAX_TOKENS")
            or env.get("PONTEM_MAX_TOKENS")
            or 2048
        ),
    }


# ---------------------------------------------------------------------------
# Lectura de datos del laboratorio
# ---------------------------------------------------------------------------


def obtener_concepto(clave: str) -> Optional[dict]:
    """Busca un concepto en conceptos_sin_apu.csv."""
    if not CONCEPTOS_SIN_APU_CSV.exists():
        print(f"[ERROR] No existe {CONCEPTOS_SIN_APU_CSV}")
        return None
    with open(CONCEPTOS_SIN_APU_CSV, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("concepto_clave") == clave:
                return dict(row)
    return None


def obtener_contexto_catalogo(clave_concepto: str, descripcion: str, nivel_1: str,
                              limite_insumos: int = 15) -> dict:
    """Consulta canonico_lab.db para traer insumos, cuadrillas y equipos
    relacionados al concepto (búsqueda por texto en descripción y nivel_1)."""
    contexto = {
        "insumos": [],
        "cuadrillas": [],
        "equipos": [],
    }
    if not DB_PATH.exists():
        print(f"[WARN] No existe {DB_PATH}; contexto de catálogo vacío.")
        return contexto

    con = sqlite3.connect(str(DB_PATH))
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    # Palabras clave simples de la descripción para buscar insumos
    tokens = re.findall(r"[a-záéíóúñ0-9]+", (descripcion or "").lower())
    stop = {"de","del","la","las","los","el","en","y","a","o","con","por","para","sin",
            "cm","mm","m2","m3","ml","pza","kg","lt","mts","mt","incluye","incluido"}
    tokens = [t for t in tokens if len(t) > 2 and t not in stop]
    like = "%" + "%".join(tokens[:4]) + "%" if tokens else "%"

    try:
        # Insumos materiales y servicios que coincidan por descripción o familia
        cur.execute("""
            SELECT i.clave, i.descripcion, i.tipo, i.unidad, i.familia, i.subfamilia,
                   p.precio, p.fecha_vigencia_desde
            FROM insumos i
            LEFT JOIN v_insumo_precio_actual p ON p.insumo_id = i.id
            WHERE i.activo = 1
              AND (i.descripcion LIKE ? OR i.familia LIKE ? OR i.subfamilia LIKE ?)
              AND i.tipo IN ('material','servicio','equipo','mano_obra','auxiliar','herramienta')
            ORDER BY i.familia, i.descripcion
            LIMIT ?
        """, (like, like, like, limite_insumos))
        for r in cur.fetchall():
            contexto["insumos"].append(dict(r))

        # Cuadrillas (mano de obra)
        cur.execute("""
            SELECT c.clave AS cuadrilla_clave, c.nombre AS cuadrilla_nombre,
                   c.pct_herramienta_menor, c.horas_jornada
            FROM cuadrillas c
            WHERE c.activo = 1
            LIMIT 10
        """)
        for r in cur.fetchall():
            contexto["cuadrillas"].append(dict(r))

        # Equipos
        cur.execute("""
            SELECT e.clave AS equipo_clave, e.nombre AS equipo_nombre, e.marca, e.modelo
            FROM equipos e
            WHERE e.activo = 1
            LIMIT 10
        """)
        for r in cur.fetchall():
            contexto["equipos"].append(dict(r))
    except Exception as e:
        print(f"[WARN] Error consultando catálogo: {e}")
    finally:
        con.close()

    return contexto


def obtener_apus_similares(nivel_1: str, descripcion: str, limite: int = 6) -> list:
    """Lee apus_similares.csv y devuelve los APUs más parecidos del mismo nivel_1."""
    similares = []
    if not APUS_SIMILARES_CSV.exists():
        print(f"[WARN] No existe {APUS_SIMILARES_CSV}")
        return similares

    import re as _re
    stop = {"con","para","por","del","de","la","las","los","el","en","y","a","o","sin",
            "cm","mm","m2","m3","ml","pza","kg","lt","mts","mt","incluye","incluido"}
    def toks(t):
        t = (t or "").lower()
        t = _re.sub(r"[^a-z0-9\s]", " ", t)
        return [x for x in t.split() if len(x) > 2 and x not in stop]

    objetivo = set(toks(descripcion))
    filas = []
    with open(APUS_SIMILARES_CSV, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("nivel_1") == nivel_1:
                filas.append(dict(row))

    # Puntúa por intersección de tokens y ordena
    puntuados = []
    for row in filas:
        cand = set(toks(row.get("concepto_descripcion", "")))
        inter = len(objetivo & cand)
        puntuados.append((inter, row))
    puntuados.sort(key=lambda x: x[0], reverse=True)

    for inter, row in puntuados[:limite]:
        similares.append({
            "apu_codigo": row.get("apu_codigo"),
            "apu_nombre": row.get("apu_nombre"),
            "concepto_descripcion": row.get("concepto_descripcion"),
            "concepto_unidad": row.get("concepto_unidad"),
            "costo_directo": row.get("costo_directo"),
            "apu_precio_unitario": row.get("apu_precio_unitario"),
            "materiales": row.get("materiales"),
            "mano_obra": row.get("mano_obra"),
            "equipos": row.get("equipos"),
            "score_similitud": inter,
        })
    return similares


# ---------------------------------------------------------------------------
# Prompt del sistema (Apu) y constructor de user prompt
# ---------------------------------------------------------------------------


def cargar_system_prompt_apu() -> str:
    if PROMPT_APU_PATH.exists():
        return PROMPT_APU_PATH.read_text(encoding="utf-8").strip()
    # Fallback embebido si falta el archivo
    return (
        "Eres Apu, especialista en Análisis de Precios Unitarios (APU) y costos de construcción en México. "
        "Tu trabajo es armar la estructura completa del precio unitario a partir del concepto, unidad y referencias. "
        "Nunca inventes claves ni precios definitivos. Si falta algo, marca es_estimado: true y requiere_revision: true. "
        "Responde ÚNICAMENTE con JSON válido."
    )


def construir_user_prompt(concepto: dict, catalogo: dict, similares: list) -> str:
    contexto = {
        "concepto": {
            "clave": concepto.get("concepto_clave"),
            "descripcion": concepto.get("concepto_descripcion"),
            "unidad": concepto.get("concepto_unidad"),
            "paquete": concepto.get("paquete"),
            "nivel_1": concepto.get("nivel_1"),
            "nivel_2": concepto.get("nivel_2"),
            "nivel_3": concepto.get("nivel_3"),
            "nivel_4": concepto.get("nivel_4"),
            "aplicacion": concepto.get("aplicacion"),
            "procedencia": concepto.get("procedencia"),
        },
        "referencias_catalogo": {
            "insumos": catalogo.get("insumos", []),
            "cuadrillas": catalogo.get("cuadrillas", []),
            "equipos": catalogo.get("equipos", []),
        },
        "apus_similars": similares,
    }
    return json.dumps(contexto, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# Llamada al LLM por API key
# ---------------------------------------------------------------------------


def llamar_llm(cfg: dict, system_prompt: str, user_prompt: str) -> Optional[dict]:
    if requests is None:
        print("[ERROR] Falta la librería 'requests' (pip install requests).")
        return None

    api_key = cfg.get("api_key", "")
    if not api_key:
        print("[ERROR] No se encontró PONTEM_API_KEY (variable de entorno, .env o .secrets/).")
        return None

    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": cfg.get("model", "gpt-4o-mini"),
        "temperature": cfg.get("temperature", 0),
        "max_tokens": cfg.get("max_tokens", 2048),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }

    ultimo_exc = None
    for intento in range(3):
        try:
            r = requests.post(url, headers=headers, json=payload, timeout=120)
            break
        except Exception as e:
            ultimo_exc = e
            if intento < 2:
                import time
                time.sleep(2 + 2 * intento)
    else:
        print(f"[ERROR] Sin conexión con {cfg['base_url']} (3 intentos): {tipo(ultimo_exc).__name__}: {ultimo_exc}")
        return None

    if r.status_code != 200:
        cuerpo = (r.text or "")[:300]
        print(f"[ERROR] HTTP {r.status_code}: {cuerpo}")
        return None

    try:
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        content = re.sub(r"^```(?:json)?", "", content.strip(), flags=re.IGNORECASE).strip()
        content = re.sub(r"```$", "", content).strip()
        return json.loads(content)
    except Exception as e:
        cuerpo = (r.text or "")[:200]
        print(f"[ERROR] Respuesta no parseable: {type(e).__name__}: {e} | cuerpo: {cuerpo}")
        return None


# ---------------------------------------------------------------------------
# Guardado del borrador
# ---------------------------------------------------------------------------


def guardar_borrador(clave: str, datos_llm: dict, concepto: dict) -> Path:
    BORRADORES_DIR.mkdir(parents=True, exist_ok=True)
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    borrador = {
        "borrador_id": f"BR-{clave}-{ahora[:10].replace('-', '')}",
        "concepto": {
            "clave": concepto.get("concepto_clave"),
            "descripcion": concepto.get("concepto_descripcion"),
            "unidad": concepto.get("concepto_unidad"),
            "paquete": concepto.get("paquete"),
            "nivel_1": concepto.get("nivel_1"),
            "nivel_2": concepto.get("nivel_2"),
            "nivel_3": concepto.get("nivel_3"),
            "nivel_4": concepto.get("nivel_4"),
            "aplicacion": concepto.get("aplicacion"),
            "procedencia": concepto.get("procedencia"),
        },
        "origen": "concepto_sin_apu",
        "estado": "borrador_ia",
        "creado_en": ahora,
        "modelo_usado": datos_llm.get("_modelo_usado", ""),
        "referencias_usadas": datos_llm.get("referencias_usadas", []),
        "desglose_propuesto": datos_llm.get("componentes", []),
        "supuestos": datos_llm.get("supuestos", []),
        "alertas": datos_llm.get("alertas", []),
        "totales_estimados": {
            "materiales": 0,
            "mano_obra": 0,
            "equipos": 0,
            "auxiliares": 0,
            "servicios": 0,
            "costo_directo": 0,
            "pu_estimado": None,
        },
        "feedback": None,
    }

    ruta = BORRADORES_DIR / f"BR-{clave}.json"
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(borrador, f, ensure_ascii=False, indent=2)
    return ruta


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    parser = argparse.ArgumentParser(
        description="Genera un borrador de APU (borrador_ia) usando un LLM por API key."
    )
    parser.add_argument("clave_concepto", help="Clave del concepto (ej. PRE-0023)")
    parser.add_argument("--api-key", help="API key (sobreescribe PONTEM_API_KEY)")
    parser.add_argument("--base-url", help="Base URL del endpoint OpenAI-compatible")
    parser.add_argument("--model", help="Nombre del modelo a usar")
    args = parser.parse_args()

    cfg = cargar_config()
    if args.api_key:
        cfg["api_key"] = args.api_key
    if args.base_url:
        cfg["base_url"] = args.base_url.rstrip("/")
    if args.model:
        cfg["model"] = args.model

    print(f"[INFO] Proveedor: {cfg['base_url']} | Modelo: {cfg['model']}")

    concepto = obtener_concepto(args.clave_concepto)
    if not concepto:
        print(f"[ERROR] Concepto no encontrado en conceptos_sin_apu.csv: {args.clave_concepto}")
        sys.exit(1)

    print(f"[INFO] Concepto: {concepto['concepto_clave']} - {concepto['concepto_descripcion'][:60]}...")

    catalogo = obtener_contexto_catalogo(
        args.clave_concepto,
        concepto.get("concepto_descripcion", ""),
        concepto.get("nivel_1", ""),
    )
    print(f"[INFO] Catálogo: {len(catalogo['insumos'])} insumos, "
          f"{len(catalogo['cuadrillas'])} cuadrillas, {len(catalogo['equipos'])} equipos")

    similares = obtener_apus_similares(
        concepto.get("nivel_1", ""),
        concepto.get("concepto_descripcion", ""),
    )
    print(f"[INFO] APUs similares encontrados: {len(similares)}")

    system_prompt = cargar_system_prompt_apu()
    user_prompt = construir_user_prompt(concepto, catalogo, similares)

    datos_llm = llamar_llm(cfg, system_prompt, user_prompt)
    if datos_llm is None:
        print("[ERROR] No se obtuvo respuesta válida del LLM.")
        sys.exit(1)

    datos_llm["_modelo_usado"] = cfg["model"]

    ruta = guardar_borrador(args.clave_concepto, datos_llm, concepto)
    print(f"[OK] Borrador guardado: {ruta}")
    print(f"     estado = borrador_ia | asistente = {datos_llm.get('especialista', 'Apu')}")
    print(f"     componentes = {len(datos_llm.get('componentes', []))} | alertas = {len(datos_llm.get('alertas', []))}")


if __name__ == "__main__":
    main()
