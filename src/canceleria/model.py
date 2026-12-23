"""
src/canceleria/model.py
=======================
Modelo de datos, motor paramétrico WLS y auditoría de cancelería.

Fuente única: canonico_lab.db -> tabla canceleria_items (102 partidas, 9 folios).
También permite exportar/cargar respaldo CSV/JSON.
"""

from __future__ import annotations

import csv
import json
import math
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np

LAB_DIR = Path(__file__).resolve().parent.parent.parent
CANONICO_LAB = LAB_DIR / "canonico_lab.db"

# Subtotales de los PDFs de origen por folio (para validación ±$0.05 MXN).
SUBTOTALES_PDF_ESPERADOS: dict[str, float] = {
    "GCH-261120-129": 139593.30,
    "GCH-261120-673": 301702.26,
    "GCH-261124-155": 94222.21,
    "GCH-261120-641": 112040.12,
    "GCH-261120-592": 166935.36,
    "GCH-261124-416": 65893.38,
    "GCH-261119-996": 143162.85,
    "GCH-261119-449": 223569.28,
    "GCH-2611-001-V1": 79134.25,
}
TOLERANCIA_SUBTOTAL = 0.05

MODELO_ECUACION = (
    "PU_sin_IVA = C_tipo + 2*(ancho+alto)*C_perfil_ml + "
    "(ancho*alto)*(C_perfil_m2 + C_vidrio_m2)"
)


def _conectar_ro(db_path: Optional[Path | str] = None) -> sqlite3.Connection:
    ruta = Path(db_path) if db_path else CANONICO_LAB
    con = sqlite3.connect(f"file:{ruta.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _norm_texto(texto: Any) -> str:
    base = unicodedata.normalize("NFKD", str(texto or ""))
    base = base.encode("ascii", "ignore").decode("ascii").upper()
    return re.sub(r"\s+", " ", base).strip()


def familia_canceleria(descripcion: Any) -> str:
    """Familia técnica de cancelería a partir de la descripción.

    Agrupa por tipo constructivo (VENTANA FIJA, VENTANA CORREDIZA,
    PUERTA-VENTANA CORREDIZA, DOMO) preservando calificadores que cambian
    la geometría o el tipo (OXXO, 2 HOJAS, ESCUADRA, IRREGULAR, 4 FIJOS).
    """
    d = _norm_texto(descripcion)
    if "DOMO" in d:
        return "DOMO"
    qualifiers: list[str] = []
    for token in ("OXXO", "2 HOJAS", "ESCUADRA", "IRREGULAR", "4 FIJOS"):
        if token in d:
            qualifiers.append(token)
    base = d
    base = re.sub(r"\([^)]*\)", " ", base)
    for token in (
        "COLOR", "NEGRO EUROPA", "SERIE 400", "SERIE 80", "TIPO", "OXXO",
        "2 HOJAS", "EN ESCUADRA", "ESCUADRA", "IRREGULAR", "4 FIJOS",
        "VIDRIO ESMERILADO",
    ):
        base = base.replace(token, " ")
    base = re.sub(r"\s+", " ", base).strip()
    base = base.replace("PUERTA VENTANA", "PUERTA-VENTANA")
    base = base.strip(" -")
    if qualifiers:
        return f"{base} {' '.join(qualifiers)}".strip()
    return base or "SIN_FAMILIA"


def clave_grupo(perfil: str, cristal: str, acristalamiento: str, familia: str) -> tuple[str, str, str, str]:
    """Regla estricta: similares con similares; nunca mezclar técnicas distintas."""
    return (
        str(perfil or "").strip(),
        str(cristal or "").strip(),
        str(acristalamiento or "").strip().upper(),
        str(familia or "").strip().upper(),
    )


def clave_grupo_texto(perfil: str, cristal: str, acristalamiento: str, familia: str) -> str:
    p, c, a, f = clave_grupo(perfil, cristal, acristalamiento, familia)
    return f"{p} | {c} | {a} | {f}"


def cargar_partidas(db_path: Optional[Path | str] = None) -> list[dict[str, Any]]:
    """Lee las 102 partidas de canceleria_items y calcula campos derivados."""
    con = _conectar_ro(db_path)
    try:
        filas = [dict(r) for r in con.execute("SELECT * FROM canceleria_items ORDER BY archivo_pdf, folio, no")]
    finally:
        con.close()
    if not filas and Path(db_path or CANONICO_LAB).exists():
        # Puede existir la BD sin tabla; devolver vacío de forma explícita
        pass
    salida: list[dict[str, Any]] = []
    for r in filas:
        ancho = float(r.get("ancho_m") or 0.0)
        alto = float(r.get("alto_m") or 0.0)
        cant = float(r.get("cant") or 0.0)
        pu = float(r.get("p_unitario") or 0.0)
        area_u = round(ancho * alto, 4)
        area_t = round(area_u * cant, 4)
        perim_t = round(2.0 * (ancho + alto) * cant, 2)
        r["familia"] = familia_canceleria(r.get("descripcion"))
        r["area_u_m2_db"] = r.get("area_u_m2")
        r["area_t_m2_db"] = r.get("area_t_m2")
        r["perim_t_ml_db"] = r.get("perim_t_ml")
        r["area_u_m2"] = area_u
        r["area_t_m2"] = area_t
        r["perim_t_ml"] = perim_t
        r["precio_m2"] = round(pu / area_u, 2) if area_u > 0 else None
        r["ancho_m"] = ancho
        r["alto_m"] = alto
        r["cant"] = cant
        r["p_unitario"] = pu
        r["importe"] = float(r.get("importe") or 0.0)
        r["banderas"] = []
        r["observaciones"] = []
        salida.append(r)
    return salida


# ---------------------------------------------------------------------------
# Auditoría
# ---------------------------------------------------------------------------
def validar_subtotales(
    partidas: list[dict[str, Any]],
    subtotales_pdf: Optional[dict[str, float]] = None,
    tolerancia: float = TOLERANCIA_SUBTOTAL,
) -> list[dict[str, Any]]:
    """Compara sum(importe) por folio contra el subtotal del PDF (±$0.05)."""
    esperados = subtotales_pdf if subtotales_pdf is not None else SUBTOTALES_PDF_ESPERADOS
    por_folio: dict[str, dict[str, Any]] = {}
    for p in partidas:
        folio = str(p.get("folio") or "")
        reg = por_folio.setdefault(
            folio,
            {
                "folio": folio,
                "archivo_pdf": p.get("archivo_pdf"),
                "lineas": 0,
                "piezas": 0.0,
                "importe_calculado": 0.0,
            },
        )
        reg["lineas"] += 1
        reg["piezas"] += float(p.get("cant") or 0.0)
        reg["importe_calculado"] += float(p.get("importe") or 0.0)
    resultado: list[dict[str, Any]] = []
    for folio in sorted(por_folio):
        reg = por_folio[folio]
        esperado = esperados.get(folio)
        calc = round(reg["importe_calculado"], 2)
        dif = round(calc - esperado, 2) if esperado is not None else None
        ok = dif is not None and abs(dif) <= tolerancia + 1e-9
        resultado.append(
            {
                "folio": folio,
                "archivo_pdf": reg["archivo_pdf"],
                "lineas": reg["lineas"],
                "piezas": reg["piezas"],
                "subtotal_pdf": esperado,
                "subtotal_calculado": calc,
                "diferencia": dif,
                "cuadra": ok,
            }
        )
    return resultado


def _proyecto_version(archivo_pdf: str) -> tuple[str, Optional[str]]:
    nombre = Path(str(archivo_pdf or "")).stem.upper().strip()
    m = re.search(r"\bV(\d+(?:\.\d+)?)\b", nombre)
    version = m.group(0) if m else None
    base = re.sub(r"\s+V\d+(?:\.\d+)?\b.*$", "", nombre).strip()
    base = base.replace("OSACAR", "OSCAR")
    base = _norm_texto(base)
    return base, version


def auditar_partidas(partidas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agrega banderas de auditoría visibles a las partidas (sin ocultar nada)."""
    auditadas = [dict(p) for p in partidas]
    for p in auditadas:
        p["banderas"] = []
        p["observaciones"] = []

    def _flag(p: dict[str, Any], codigo: str, obs: str) -> None:
        if codigo not in p["banderas"]:
            p["banderas"].append(codigo)
        if obs not in p["observaciones"]:
            p["observaciones"].append(obs)

    # 1. Consistencia de importe por línea y derivados geométricos
    for p in auditadas:
        cant = float(p.get("cant") or 0.0)
        pu = float(p.get("p_unitario") or 0.0)
        imp = float(p.get("importe") or 0.0)
        if abs(cant * pu - imp) > TOLERANCIA_SUBTOTAL:
            _flag(
                p,
                "SUBTOTAL_LINEA_NO_CUADRA",
                f"importe {imp:.2f} != cant*p_unitario {cant * pu:.2f}",
            )
        dif_area = abs(float(p.get("area_u_m2_db") or 0.0) - float(p.get("area_u_m2") or 0.0))
        dif_area_t = abs(float(p.get("area_t_m2_db") or 0.0) - float(p.get("area_t_m2") or 0.0))
        dif_perim = abs(float(p.get("perim_t_ml_db") or 0.0) - float(p.get("perim_t_ml") or 0.0))
        if dif_area > 0.005 or dif_area_t > 0.005 or dif_perim > 0.02:
            _flag(
                p,
                "MEDIDAS_INCONSISTENTES",
                f"derivados DB no coinciden: area_u Δ{dif_area:.4f}, area_t Δ{dif_area_t:.4f}, perim Δ{dif_perim:.2f}",
            )

    # 2. Duplicados técnicos dentro del mismo folio
    for p in auditadas:
        firma = (
            str(p.get("folio") or ""),
            _norm_texto(p.get("referencia")),
            _norm_texto(p.get("descripcion")),
            str(p.get("perfil")),
            str(p.get("cristal")),
            str(p.get("acristalamiento")),
            round(float(p.get("ancho_m") or 0.0), 4),
            round(float(p.get("alto_m") or 0.0), 4),
            round(float(p.get("p_unitario") or 0.0), 2),
        )
        p["_firma_dup"] = firma
    conteo_firmas = Counter(p["_firma_dup"] for p in auditadas)
    for p in auditadas:
        if conteo_firmas[p["_firma_dup"]] > 1:
            _flag(
                p,
                "POSIBLE_DUPLICADO",
                f"misma firma técnica aparece {conteo_firmas[p['_firma_dup']]} veces en el folio; verificar si son piezas repetidas",
            )

    # 3. DOBLE dentro de archivos V3.1
    for p in auditadas:
        archivo = str(p.get("archivo_pdf") or "").upper()
        if "V3.1" in archivo and str(p.get("acristalamiento") or "").upper() == "DOBLE":
            _flag(
                p,
                "DOBLE_EN_V3_1",
                "acristalamiento DOBLE dentro de versión V3.1 (el resto de la versión suele ser SENCILLO); revisar",
            )

    # 4. Descripción vs perfil
    for p in auditadas:
        desc = _norm_texto(p.get("descripcion"))
        perfil = _norm_texto(p.get("perfil"))
        if "SERIE 400" in desc and perfil != "SERIE 400":
            _flag(
                p,
                "DESCRIPCION_PERFIL_INCONSISTENTE",
                f"descripción menciona SERIE 400 pero perfil='{p.get('perfil')}'",
            )
        if "SERIE 80" in desc and perfil != "SERIE 80":
            _flag(
                p,
                "DESCRIPCION_PERFIL_INCONSISTENTE",
                f"descripción menciona SERIE 80 pero perfil='{p.get('perfil')}'",
            )

    # 5. Cambios de medidas/escuadra/acristalamiento entre versiones del proyecto
    por_proyecto: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in auditadas:
        proyecto, version = _proyecto_version(p.get("archivo_pdf"))
        p["_proyecto"] = proyecto
        p["_version"] = version
        por_proyecto[proyecto].append(p)
    for proyecto, items in por_proyecto.items():
        if len({x.get("_version") for x in items if x.get("_version")}) < 2:
            continue
        por_no: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for x in items:
            por_no[int(x.get("no") or 0)].append(x)
        for fila_no, versiones in por_no.items():
            if len(versiones) < 2:
                continue
            dims = {(round(float(x.get("ancho_m") or 0), 4), round(float(x.get("alto_m") or 0), 4)) for x in versiones}
            escuadras = {("ESCUADRA" in _norm_texto(x.get("descripcion"))) for x in versiones}
            if len(dims) > 1:
                ref_dims = ", ".join(
                    f"{x.get('_version')}:{x.get('ancho_m')}x{x.get('alto_m')}"
                    for x in sorted(versiones, key=lambda z: str(z.get("_version")))
                )
                # marcar las filas cuya medida difiere de la moda/mayoría (y todas si empate)
                counts = Counter((round(float(x.get("ancho_m") or 0), 4), round(float(x.get("alto_m") or 0), 4)) for x in versiones)
                moda = counts.most_common(1)[0][0]
                for x in versiones:
                    dim = (round(float(x.get("ancho_m") or 0), 4), round(float(x.get("alto_m") or 0), 4))
                    if dim != moda or len(set(counts.values())) == 1:
                        _flag(
                            x,
                            "CAMBIO_MEDIDAS_ENTRE_VERSIONES",
                            f"medida {x.get('ancho_m')}x{x.get('alto_m')} difiere entre versiones ({ref_dims})",
                        )
                for x in versiones:
                    if "CAMBIO_MEDIDAS_ENTRE_VERSIONES" not in x["banderas"]:
                        _flag(
                            x,
                            "VERSION_CON_MEDIDAS_DISTINTAS",
                            f"la fila no {fila_no} tiene medidas distintas en otras versiones ({ref_dims})",
                        )
            if len(escuadras) > 1:
                for x in versiones:
                    if "ESCUADRA" in _norm_texto(x.get("descripcion")):
                        _flag(
                            x,
                            "CAMBIO_ESCUADRA_ENTRE_VERSIONES",
                            f"descripción con ESCUADRA en {x.get('_version')} y sin ESCUADRA en otra versión",
                        )
            # El cambio de acristalamiento entre versiones se refleja en la
            # bandera DOBLE_EN_V3_1 cuando aplica; evitar ruido masivo aquí.

    for p in auditadas:
        p.pop("_firma_dup", None)
        p.pop("_proyecto", None)
        p.pop("_version", None)
    return auditadas


# ---------------------------------------------------------------------------
# Modelo paramétrico WLS
# ---------------------------------------------------------------------------
@dataclass
class CoeficientesGrupo:
    perfil: str
    cristal: str
    acristalamiento: str
    familia: str
    c_tipo: float
    c_perfil_ml: float
    c_perfil_m2: float
    c_vidrio_m2: float
    n: int
    error_medio_pct: float
    metodo: str
    folios: list[str] = field(default_factory=list)

    @property
    def clave(self) -> tuple[str, str, str, str]:
        return clave_grupo(self.perfil, self.cristal, self.acristalamiento, self.familia)

    @property
    def c_area_total(self) -> float:
        return self.c_perfil_m2 + self.c_vidrio_m2

    def como_dict(self) -> dict[str, Any]:
        return {
            "perfil": self.perfil,
            "cristal": self.cristal,
            "acristalamiento": self.acristalamiento,
            "familia": self.familia,
            "n": self.n,
            "C_tipo": round(self.c_tipo, 2),
            "C_perfil_ml": round(self.c_perfil_ml, 2),
            "C_perfil_m2": round(self.c_perfil_m2, 2),
            "C_vidrio_m2": round(self.c_vidrio_m2, 2),
            "C_area_total": round(self.c_area_total, 2),
            "error_medio_pct": round(self.error_medio_pct, 2),
            "metodo": self.metodo,
            "folios": ", ".join(sorted(set(self.folios))),
        }


@dataclass
class ModeloParametrico:
    grupos: dict[tuple[str, str, str, str], CoeficientesGrupo]

    def coeficientes(self, perfil: str, cristal: str, acristalamiento: str, familia: str) -> Optional[CoeficientesGrupo]:
        return self.grupos.get(clave_grupo(perfil, cristal, acristalamiento, familia))

    def predecir(
        self,
        perfil: str,
        cristal: str,
        acristalamiento: str,
        familia: str,
        ancho_m: float,
        alto_m: float,
        cantidad: float = 1.0,
    ) -> Optional[dict[str, Any]]:
        """Precio paramétrico sin IVA por pieza (unidad) y por cantidad."""
        coef = self.coeficientes(perfil, cristal, acristalamiento, familia)
        if coef is None:
            return None
        ancho = float(ancho_m or 0.0)
        alto = float(alto_m or 0.0)
        cant = float(cantidad or 0.0)
        perim_u = 2.0 * (ancho + alto)
        area_u = ancho * alto
        pu_sin_iva = (
            coef.c_tipo
            + perim_u * coef.c_perfil_ml
            + area_u * (coef.c_perfil_m2 + coef.c_vidrio_m2)
        )
        pu_sin_iva = max(round(pu_sin_iva, 2), 0.0)
        rango_min = round(pu_sin_iva * 0.90, 2)
        rango_max = round(pu_sin_iva * 1.10, 2)
        return {
            "perfil": coef.perfil,
            "cristal": coef.cristal,
            "acristalamiento": coef.acristalamiento,
            "familia": coef.familia,
            "ancho_m": ancho,
            "alto_m": alto,
            "cantidad": cant,
            "area_u_m2": round(area_u, 4),
            "area_t_m2": round(area_u * cant, 4),
            "perim_t_ml": round(perim_u * cant, 2),
            "precio_unitario_sin_iva": pu_sin_iva,
            "precio_total_sin_iva": round(pu_sin_iva * cant, 2),
            "rango_min": rango_min,
            "rango_max": rango_max,
            "error_medio_pct": round(coef.error_medio_pct, 2),
            "metodo": coef.metodo,
            "n_cotizaciones": coef.n,
        }

    def listar_grupos(self) -> list[dict[str, Any]]:
        return [c.como_dict() for c in sorted(self.grupos.values(), key=lambda x: (-x.n, x.familia, x.perfil))]

    def error_medio_global_pct(self, partidas: Optional[list[dict[str, Any]]] = None) -> float:
        if not partidas:
            return 0.0
        errores: list[float] = []
        for p in partidas:
            pred = self.predecir(
                p.get("perfil"), p.get("cristal"), p.get("acristalamiento"),
                p.get("familia"), p.get("ancho_m"), p.get("alto_m"), p.get("cant") or 1.0,
            )
            if pred and float(p.get("p_unitario") or 0) > 0:
                errores.append(
                    abs(pred["precio_unitario_sin_iva"] - float(p["p_unitario"]))
                    / float(p["p_unitario"])
                    * 100.0
                )
        return round(float(np.mean(errores)), 3) if errores else 0.0


def _wls_lstsq(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float, int]:
    pesos = 1.0 / np.maximum(y, 1e-9)
    Xw = X * pesos[:, None]
    yw = y * pesos
    coef, _, rank, _ = np.linalg.lstsq(Xw, yw, rcond=None)
    pred = X @ coef
    err = float(np.mean(np.abs(pred - y) / np.maximum(y, 1e-9) * 100.0))
    return coef, err, int(rank)


def _ajustar_grupo(items: list[dict[str, Any]]) -> CoeficientesGrupo:
    perfil, cristal, acristalamiento, familia = clave_grupo(
        items[0].get("perfil"), items[0].get("cristal"),
        items[0].get("acristalamiento"), items[0].get("familia"),
    )
    y = np.array([float(p.get("p_unitario") or 0.0) for p in items], dtype=float)
    W = np.array([float(p.get("ancho_m") or 0.0) for p in items], dtype=float)
    H = np.array([float(p.get("alto_m") or 0.0) for p in items], dtype=float)
    perim = 2.0 * (W + H)
    area = W * H

    c_tipo = c_perfil_ml = c_area = 0.0
    metodo = "directo_area"
    error_medio = 0.0

    if len(items) >= 4:
        X3 = np.column_stack([np.ones(len(items)), perim, area])
        coef3, err3, rank3 = _wls_lstsq(X3, y)
        cond = float(np.linalg.cond(X3 * (1.0 / np.maximum(y, 1e-9))[:, None])) if rank3 else math.inf
        if (
            rank3 == 3
            and np.all(np.isfinite(coef3))
            and np.all(coef3 >= -1e-6)
            and cond < 1e5
        ):
            c_tipo, c_perfil_ml, c_area = [float(x) for x in np.maximum(coef3, 0.0)]
            metodo = "wls_3"
            error_medio = err3

    if metodo == "directo_area" and len(items) >= 2:
        X2 = np.column_stack([np.ones(len(items)), area])
        coef2, err2, rank2 = _wls_lstsq(X2, y)
        if rank2 == 2 and np.all(np.isfinite(coef2)) and np.all(coef2 >= -1e-6):
            c_tipo, c_area = [float(x) for x in np.maximum(coef2, 0.0)]
            c_perfil_ml = 0.0
            metodo = "wls_2"
            error_medio = err2

    if metodo == "directo_area":
        # Un solo punto o grupo degenerado: precio/m2 directo del grupo
        area_media = float(np.mean(area)) if len(area) else 0.0
        if area_media > 0:
            c_area = float(np.mean(y / np.maximum(area, 1e-9)))
            c_tipo = 0.0
            c_perfil_ml = 0.0
            metodo = "directo_area"
            pred = c_area * area
            error_medio = float(np.mean(np.abs(pred - y) / np.maximum(y, 1e-9) * 100.0))
        else:
            c_tipo = float(np.mean(y))
            error_medio = 0.0

    # La ecuación agrupa C_perfil_m2 + C_vidrio_m2 sobre el área. Con los datos
    # actuales ambas columnas son colineales; se reparte en partes iguales para
    # exponer ambos coeficientes sin alterar la predicción.
    c_perfil_m2 = c_area / 2.0
    c_vidrio_m2 = c_area - c_perfil_m2
    return CoeficientesGrupo(
        perfil=perfil,
        cristal=cristal,
        acristalamiento=acristalamiento,
        familia=familia,
        c_tipo=round(c_tipo, 4),
        c_perfil_ml=round(c_perfil_ml, 4),
        c_perfil_m2=round(c_perfil_m2, 4),
        c_vidrio_m2=round(c_vidrio_m2, 4),
        n=len(items),
        error_medio_pct=round(error_medio, 4),
        metodo=metodo,
        folios=sorted({str(p.get("folio") or "") for p in items}),
    )


def calibrar_modelo(
    partidas: Optional[list[dict[str, Any]]] = None,
    db_path: Optional[Path | str] = None,
) -> ModeloParametrico:
    """Recalibra coeficientes por regresión WLS (peso = 1/PU por grupo exacto)."""
    if partidas is None:
        partidas = cargar_partidas(db_path)
    grupos: dict[tuple[str, str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for p in partidas:
        fam = p.get("familia") or familia_canceleria(p.get("descripcion"))
        key = clave_grupo(p.get("perfil"), p.get("cristal"), p.get("acristalamiento"), fam)
        grupos[key].append(p)
    calibrados: dict[tuple[str, str, str, str], CoeficientesGrupo] = {}
    for key, items in grupos.items():
        calibrados[key] = _ajustar_grupo(items)
    return ModeloParametrico(grupos=calibrados)


# ---------------------------------------------------------------------------
# Respaldo CSV / JSON
# ---------------------------------------------------------------------------
_COLUMNAS_RESPALDO = (
    "clave_concepto", "archivo_pdf", "folio", "no", "referencia", "descripcion",
    "perfil", "cristal", "acristalamiento", "ancho_m", "alto_m", "area_u_m2",
    "area_t_m2", "perim_t_ml", "cant", "uni", "p_unitario", "importe", "region",
    "notas", "familia", "precio_m2",
)


def exportar_respaldo_csv(partidas: list[dict[str, Any]], ruta: Path | str) -> str:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(_COLUMNAS_RESPALDO))
        w.writeheader()
        for p in partidas:
            w.writerow({k: p.get(k) for k in _COLUMNAS_RESPALDO})
    return str(ruta)


def exportar_respaldo_json(partidas: list[dict[str, Any]], ruta: Path | str) -> str:
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    datos = [{k: p.get(k) for k in _COLUMNAS_RESPALDO} for p in partidas]
    ruta.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(ruta)


def _normalizar_respaldo(filas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    salida: list[dict[str, Any]] = []
    for raw in filas:
        r = dict(raw)
        for campo in ("no",):
            if r.get(campo) not in (None, ""):
                r[campo] = int(float(r[campo]))
        for campo in ("ancho_m", "alto_m", "cant", "p_unitario", "importe", "precio_m2"):
            if r.get(campo) not in (None, ""):
                r[campo] = float(r[campo])
        ancho = float(r.get("ancho_m") or 0.0)
        alto = float(r.get("alto_m") or 0.0)
        cant = float(r.get("cant") or 0.0)
        area_u = round(ancho * alto, 4)
        r["familia"] = r.get("familia") or familia_canceleria(r.get("descripcion"))
        r["area_u_m2_db"] = r.get("area_u_m2")
        r["area_t_m2_db"] = r.get("area_t_m2")
        r["perim_t_ml_db"] = r.get("perim_t_ml")
        r["area_u_m2"] = area_u
        r["area_t_m2"] = round(area_u * cant, 4)
        r["perim_t_ml"] = round(2.0 * (ancho + alto) * cant, 2)
        r["precio_m2"] = round(float(r.get("p_unitario") or 0.0) / area_u, 2) if area_u > 0 else None
        r["banderas"] = []
        r["observaciones"] = []
        salida.append(r)
    return salida


def cargar_respaldo_csv(ruta: Path | str) -> list[dict[str, Any]]:
    with open(ruta, "r", encoding="utf-8-sig", newline="") as f:
        filas = list(csv.DictReader(f))
    return _normalizar_respaldo(filas)


def cargar_respaldo_json(ruta: Path | str) -> list[dict[str, Any]]:
    filas = json.loads(Path(ruta).read_text(encoding="utf-8"))
    return _normalizar_respaldo(filas)
