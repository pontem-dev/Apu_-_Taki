"""Pruebas offline del laboratorio APU (sin LLM).

Cubren:
- Promoción transaccional: versión autoincremental, promovido_apu_id, rollback,
  concepto nuevo PRE-XXXX, componente porcentual, advertencia de precio publicado.
- Insumos pendientes: asociación al borrador, /resolver (con reasignación) y bloqueo.
- Excel: round-trip sin deltas espurios y actualización del payload.
- apu_correccion append-only (A-06).

Ejecutar desde la raíz del laboratorio:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from src import apu_repository as repo
from src.apu_excel import exportar_borrador_a_excel, importar_excel_revisado
from src.apu_hooks import HooksApu
from src.apu_models import ApuBorradorDB
from scripts.promocionar_apu import promover

LAB_DIR = Path(__file__).resolve().parent.parent
SCHEMA_LAB = LAB_DIR / "sql" / "esquema_laboratorio_apu.sql"
CANONICO = LAB_DIR / "canonico_lab.db"


def _crear_lab(path: Path) -> None:
    con = sqlite3.connect(str(path))
    try:
        con.executescript(SCHEMA_LAB.read_text(encoding="utf-8"))
        con.commit()
    finally:
        con.close()


class LabTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="apu_test_"))
        self._lab_original = repo.LABORATORIO_DB
        self.lab_path = self.tmp / "lab_test.db"
        _crear_lab(self.lab_path)
        repo.LABORATORIO_DB = self.lab_path
        repo._tablas_aseguradas = True

        # Copia de canonico_lab.db como producción de prueba
        self.prod_path = self.tmp / "prod_test.db"
        src = sqlite3.connect(str(CANONICO))
        dst = sqlite3.connect(str(self.prod_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        con = sqlite3.connect(f"file:{self.prod_path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            self.insumos = [
                dict(r)
                for r in con.execute(
                    "SELECT clave, descripcion, unidad FROM insumos "
                    "WHERE activo=1 AND tipo='material' ORDER BY id LIMIT 3"
                )
            ]
            self.herr = dict(
                con.execute(
                    "SELECT clave, descripcion, unidad FROM insumos "
                    "WHERE clave='HERR-MENOR'"
                ).fetchone()
            )
            self.concepto = dict(
                con.execute(
                    "SELECT c.id, c.clave, c.descripcion, c.unidad FROM conceptos c "
                    "WHERE c.activo=1 AND NOT EXISTS ("
                    "  SELECT 1 FROM apus a WHERE a.concepto_id=c.id AND a.es_vigente=1"
                    ") ORDER BY c.id LIMIT 1"
                ).fetchone()
            )
        finally:
            con.close()

    def tearDown(self) -> None:
        repo.LABORATORIO_DB = self._lab_original
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _comp_material(self, idx: int = 0, cantidad: float = 1.5) -> dict:
        ins = self.insumos[idx]
        return {
            "tipo": "material",
            "clave": ins["clave"],
            "descripcion": ins["descripcion"],
            "unidad": ins["unidad"],
            "modo_cantidad": "cantidad",
            "cantidad": cantidad,
            "factor_desperdicio": 0.0,
            "confianza": 0.8,
        }

    def _comp_herr_porcentual(self) -> dict:
        return {
            "tipo": "herramienta",
            "clave": self.herr["clave"],
            "descripcion": self.herr["descripcion"],
            "unidad": "%",
            "modo_cantidad": "cantidad",
            "cantidad": 0.03,
            "factor_desperdicio": 0.0,
            "es_porcentual": True,
            "confianza": 0.7,
        }

    def _crear_borrador(
        self,
        codigo: str,
        clave_concepto: str | None,
        componentes: list[dict],
        estado: str = "aprobado",
        sesion_id: str = "test",
    ) -> None:
        payload = {
            "especialista": "Apu",
            "rol": "APU",
            "borrador_codigo": codigo,
            "concepto": self.concepto["descripcion"],
            "clave_concepto": clave_concepto,
            "unidad": self.concepto["unidad"],
            "alcance": "suministro_colocacion",
            "componentes": componentes,
            "supuestos": ["prueba"],
            "alertas": [],
            "confianza_global": 0.8,
        }
        bd = ApuBorradorDB(
            borrador_codigo=codigo,
            clave_concepto=clave_concepto,
            sesion_id=sesion_id,
            proveedor_llm="deepseek",
            modelo_llm="deepseek-flash",
            concepto=self.concepto["descripcion"],
            unidad=self.concepto["unidad"],
            alcance="suministro_colocacion",
            confianza_global=0.8,
            estado="borrador_ia",
            payload_json=json.dumps(payload, ensure_ascii=False),
            creado_en=repo.ahora_iso(),
            actualizado_en=repo.ahora_iso(),
        )
        repo.crear_borrador_db(bd)
        if estado == "aprobado":
            repo.actualizar_estado_borrador(
                codigo, "aprobado", revisado_por="test", aprobado_por="test"
            )

    def _promover(self, codigo: str, prod: Path | None = None) -> dict:
        return promover(
            codigo,
            "Ing. Test",
            ruta_canonica=str(prod or self.prod_path),
            region="TEST",
            moneda="MXN",
        )

    # ------------------------------------------------------------------
    # Promoción
    # ------------------------------------------------------------------
    def test_promocion_versionado_y_atomicidad(self) -> None:
        clave = self.concepto["clave"]
        self._crear_borrador("BR-T1", clave, [self._comp_material(0)])
        r1 = self._promover("BR-T1")
        self.assertEqual(r1["version"], 1)

        self._crear_borrador("BR-T2", clave, [self._comp_material(1)])
        r2 = self._promover("BR-T2")
        self.assertEqual(r2["version"], 2)

        con = sqlite3.connect(str(self.prod_path))
        con.row_factory = sqlite3.Row
        try:
            apus = [
                dict(r)
                for r in con.execute(
                    "SELECT id, version, es_vigente FROM apus WHERE concepto_id=? ORDER BY version",
                    (r2["concepto_id_produccion"],),
                )
            ]
            self.assertEqual([(a["version"], a["es_vigente"]) for a in apus], [(1, 0), (2, 1)])
        finally:
            con.close()

        lab = repo.conectar_laboratorio()
        try:
            row = lab.execute(
                "SELECT estado, promovido_apu_id FROM apu_borrador WHERE borrador_codigo='BR-T1'"
            ).fetchone()
            self.assertEqual(row["estado"], "promovido")
            self.assertEqual(str(row["promovido_apu_id"]), str(r1["apu_id_produccion"]))
        finally:
            lab.close()

        # Rollback: sabotear apu_lineas en una copia nueva de producción
        prod_rb = self.tmp / "prod_rb.db"
        shutil.copyfile(self.prod_path, prod_rb)
        con = sqlite3.connect(str(prod_rb))
        try:
            con.execute("DROP TABLE apu_lineas")
            con.commit()
            n_con = con.execute("SELECT COUNT(*) FROM conceptos").fetchone()[0]
            n_apus = con.execute("SELECT COUNT(*) FROM apus").fetchone()[0]
        finally:
            con.close()
        self._crear_borrador("BR-T3", clave, [self._comp_material(0)])
        with self.assertRaises(Exception):
            self._promover("BR-T3", prod=prod_rb)
        con = sqlite3.connect(str(prod_rb))
        try:
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM conceptos").fetchone()[0], n_con
            )
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM apus").fetchone()[0], n_apus
            )
        finally:
            con.close()
        lab = repo.conectar_laboratorio()
        try:
            estado = lab.execute(
                "SELECT estado FROM apu_borrador WHERE borrador_codigo='BR-T3'"
            ).fetchone()["estado"]
            self.assertEqual(estado, "aprobado")
        finally:
            lab.close()

    def test_promocion_concepto_provisional_y_porcentual(self) -> None:
        clave_nueva = "PRE-9990"
        comps = [self._comp_material(0, 2.0), self._comp_herr_porcentual()]
        self._crear_borrador("BR-NEW", clave_nueva, comps)
        r = self._promover("BR-NEW")
        self.assertEqual(r["componentes_insertados"], 2)

        con = sqlite3.connect(str(self.prod_path))
        con.row_factory = sqlite3.Row
        try:
            cn = con.execute(
                "SELECT id, descripcion FROM conceptos WHERE clave=?", (clave_nueva,)
            ).fetchone()
            self.assertIsNotNone(cn)
            lineas = [
                dict(x)
                for x in con.execute(
                    "SELECT insumo_id, cantidad, notas FROM apu_lineas WHERE apu_id=? ORDER BY orden",
                    (r["apu_id_produccion"],),
                )
            ]
            self.assertEqual(len(lineas), 2)
            self.assertTrue(all(x["insumo_id"] is not None for x in lineas))
            self.assertEqual(lineas[1]["cantidad"], 0.03)
            self.assertIn("[PORCENTUAL]", lineas[1]["notas"])
        finally:
            con.close()

    def test_advertencia_precio_publicado(self) -> None:
        con = sqlite3.connect(str(self.prod_path))
        try:
            con.execute(
                "UPDATE conceptos SET precio_unitario_publicado = 123.45 WHERE id = ?",
                (self.concepto["id"],),
            )
            con.commit()
        finally:
            con.close()
        self._crear_borrador(
            "BR-PUB", self.concepto["clave"], [self._comp_material(0)]
        )
        r = self._promover("BR-PUB")
        self.assertEqual(len(r["advertencias"]), 1)
        self.assertIn("precio_unitario_publicado", r["advertencias"][0])

    # ------------------------------------------------------------------
    # Insumos pendientes
    # ------------------------------------------------------------------
    def test_pendientes_asociacion_resolver_y_promocion(self) -> None:
        tmp_id = "tmp-test-001"
        comp_tmp = {
            "tipo": "mano_obra",
            "id_temporal": tmp_id,
            "descripcion": "Cuadrilla de prueba",
            "unidad": "jor",
            "modo_cantidad": "rendimiento",
            "rendimiento": 8.0,
            "factor_desperdicio": 0.0,
            "confianza": 0.6,
        }
        self._crear_borrador(
            "BR-PEND",
            self.concepto["clave"],
            [self._comp_material(0), comp_tmp],
            estado="borrador_ia",
            sesion_id="ses-pend",
        )
        lab = repo.conectar_laboratorio()
        try:
            bid = lab.execute(
                "SELECT id FROM apu_borrador WHERE borrador_codigo='BR-PEND'"
            ).fetchone()["id"]
        finally:
            lab.close()

        # La tool propone antes de existir el borrador (borrador_id NULL)
        repo.registrar_insumo_pendiente(
            tmp_id, "ses-pend", None, "mano_obra", "Cuadrilla de prueba", "jor", "no existe"
        )
        n = repo.asociar_insumos_pendientes_sesion("ses-pend", bid)
        self.assertEqual(n, 1)
        self.assertEqual(len(repo.listar_insumos_pendientes(borrador_id=bid)), 1)

        repo.actualizar_estado_borrador(
            "BR-PEND", "aprobado", revisado_por="test", aprobado_por="test"
        )
        borr = repo.obtener_borrador_por_codigo("BR-PEND")
        pre = HooksApu("test").verificar_pre_promocion(
            borr, ruta_canonica=str(self.prod_path)
        )
        self.assertFalse(pre["puede_promover"])
        self.assertTrue(any("id_temporal" in e for e in pre["errores"]))

        res = repo.resolver_insumo_pendiente(tmp_id, self.insumos[0]["clave"])
        self.assertTrue(res["payload_actualizado"])
        borr = repo.obtener_borrador_por_codigo("BR-PEND")
        comps = json.loads(borr["payload_json"])["componentes"]
        self.assertEqual(comps[1]["clave"], self.insumos[0]["clave"])
        self.assertIsNone(comps[1]["id_temporal"])

        # Reasignación de clave ya resuelta
        res2 = repo.resolver_insumo_pendiente(tmp_id, self.insumos[1]["clave"])
        self.assertTrue(res2["payload_actualizado"])
        borr = repo.obtener_borrador_por_codigo("BR-PEND")
        comps = json.loads(borr["payload_json"])["componentes"]
        self.assertEqual(comps[1]["clave"], self.insumos[1]["clave"])

        pre = HooksApu("test").verificar_pre_promocion(
            borr, ruta_canonica=str(self.prod_path)
        )
        self.assertTrue(pre["puede_promover"], pre)
        r = self._promover("BR-PEND")
        self.assertEqual(r["componentes_insertados"], 2)

    # ------------------------------------------------------------------
    # APUs existentes como auxiliares
    # ------------------------------------------------------------------
    def test_buscar_apus_auxiliares_y_tool(self) -> None:
        from src.apu_models import BuscarInsumoArgs
        from src.apu_tools import HerramientasApu

        res = repo.buscar_apus_auxiliares("excavacion en cepas", limite=10)
        self.assertTrue(res, "Debe encontrar APUs de excavación")
        for item in res:
            self.assertEqual(item["tipo"], "auxiliar")
            self.assertTrue(item["clave"].startswith("APU:"))
            self.assertEqual(item["fuente"], "apu_existente")
            self.assertTrue(item["unidad"])

        h = HerramientasApu(sesion_id="test-aux")
        r = h.buscar_insumo(
            BuscarInsumoArgs(texto="excavacion en cepas", tipo_opcional="auxiliar")
        )
        self.assertTrue(r["ok"])
        claves = [x["clave"] for x in r["resultados"]]
        self.assertTrue(any(c.startswith("APU:") for c in claves), claves)
        self.assertTrue(any(c in h.claves_autorizadas for c in claves if c.startswith("APU:")))
        con_ro = sqlite3.connect(f"file:{self.prod_path.as_posix()}?mode=ro", uri=True)
        try:
            self.assertIsNone(
                repo.resolver_referencia_apu(con_ro, "APU:NO-EXISTE-9999")
            )
        finally:
            con_ro.close()

    def test_promocion_con_apu_como_auxiliar_y_propagacion(self) -> None:
        # APU 03-2060 = CONCRETO HECHO EN OBRA F'C=200 KG/CM2
        comp_aux = {
            "tipo": "auxiliar",
            "clave": "APU:03-2060",
            "descripcion": "CONCRETO HECHO EN OBRA F'C=200 KG/CM2",
            "unidad": "M3",
            "modo_cantidad": "cantidad",
            "cantidad": 0.5,
            "factor_desperdicio": 0.0,
            "confianza": 0.9,
        }
        self._crear_borrador(
            "BR-AUX",
            "PRE-9991",
            [comp_aux, self._comp_material(0)],
        )
        borr = repo.obtener_borrador_por_codigo("BR-AUX")
        pre = HooksApu("test").verificar_pre_promocion(
            borr, ruta_canonica=str(self.prod_path)
        )
        self.assertTrue(pre["puede_promover"], pre)
        r = self._promover("BR-AUX")

        con = sqlite3.connect(str(self.prod_path))
        con.row_factory = sqlite3.Row
        try:
            apu_aux = con.execute(
                "SELECT id, insumo_id FROM apus WHERE codigo='03-2060' AND es_vigente=1"
            ).fetchone()
            self.assertIsNotNone(apu_aux["insumo_id"])
            aux_id = apu_aux["insumo_id"]
            ins = con.execute(
                "SELECT clave, tipo, unidad FROM insumos WHERE id=?", (aux_id,)
            ).fetchone()
            self.assertEqual(ins["tipo"], "auxiliar")
            self.assertEqual(ins["unidad"].lower(), "m3")

            linea = con.execute(
                "SELECT l.insumo_id, i.clave, i.tipo FROM apu_lineas l "
                "JOIN insumos i ON i.id = l.insumo_id "
                "WHERE l.apu_id=? AND l.orden=1",
                (r["apu_id_produccion"],),
            ).fetchone()
            self.assertEqual(linea["insumo_id"], aux_id)
            self.assertEqual(linea["clave"], ins["clave"])
            self.assertEqual(linea["tipo"], "auxiliar")

            costo = con.execute(
                "SELECT costo_directo FROM v_apu_resumen WHERE apu_id=?",
                (r["apu_id_produccion"],),
            ).fetchone()
            self.assertIsNotNone(costo)
            self.assertIsNotNone(costo["costo_directo"])
        finally:
            con.close()

        # Nueva versión del APU usado como auxiliar: debe heredar insumo_id
        self._crear_borrador("BR-AUX-V2", "03-2060", [self._comp_material(1)])
        r2 = self._promover("BR-AUX-V2")
        con = sqlite3.connect(str(self.prod_path))
        con.row_factory = sqlite3.Row
        try:
            cid = con.execute(
                "SELECT id FROM conceptos WHERE clave='03-2060'"
            ).fetchone()["id"]
            aps = [
                dict(x)
                for x in con.execute(
                    "SELECT version, es_vigente, insumo_id FROM apus WHERE concepto_id=? ORDER BY version",
                    (cid,),
                )
            ]
            self.assertEqual(aps[-1]["version"], r2["version"])
            self.assertEqual(aps[-1]["insumo_id"], aux_id)
            self.assertEqual(aps[-1]["es_vigente"], 1)
        finally:
            con.close()

    def test_auxiliares_catalogo_pu2026_busqueda_y_promocion(self) -> None:
        from src.apu_models import BuscarInsumoArgs
        from src.apu_tools import HerramientasApu

        # APU existente (nuevo modelo unificado): 10304-203 ya es APU:10304-203
        h = HerramientasApu(sesion_id="test-aux-apu")
        r = h.buscar_insumo(
            BuscarInsumoArgs(texto="demolicion firme concreto 8", tipo_opcional="auxiliar")
        )
        claves_tool = [x["clave"] for x in r["resultados"]]
        self.assertIn("APU:10304-203", claves_tool)
        self.assertIn("APU:10304-203", h.claves_autorizadas)
        for item in r["resultados"]:
            self.assertNotIn("precio_unitario_manual", item)

        # AUX:<clave>: conceptos sin APU con precio y sin insumo equivalente
        res = repo.buscar_auxiliares_catalogo("concreto", limite=50)
        if not res:
            res = repo.buscar_auxiliares_catalogo("", limite=50)
        self.assertTrue(res)
        for item in res:
            self.assertEqual(item["tipo"], "auxiliar")
            self.assertTrue(item["clave"].startswith("AUX:"))
            self.assertNotIn("precio", item)
            self.assertNotIn("costo", item)
            self.assertNotIn("precio_unitario_manual", item)

        # Buscar un candidato AUX real con precio manual en producción temporal
        con = sqlite3.connect(str(self.prod_path))
        con.row_factory = sqlite3.Row
        try:
            cand = con.execute(
                """
                SELECT c.clave, c.descripcion, c.unidad, c.precio_unitario_manual
                FROM conceptos c
                LEFT JOIN apus a ON a.concepto_id = c.id AND a.es_vigente = 1
                WHERE c.activo = 1 AND a.id IS NULL
                  AND c.precio_unitario_manual IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM insumos i WHERE i.clave = c.clave AND i.activo = 1
                  )
                ORDER BY c.id LIMIT 1
                """
            ).fetchone()
        finally:
            con.close()
        self.assertIsNotNone(cand, "La canónica debe tener al menos un candidato AUX:<clave>")
        clave_aux = f"AUX:{cand['clave']}"
        comp_aux = {
            "tipo": "auxiliar",
            "clave": clave_aux,
            "descripcion": cand["descripcion"],
            "unidad": cand["unidad"],
            "modo_cantidad": "cantidad",
            "cantidad": 0.25,
            "factor_desperdicio": 0.0,
            "confianza": 0.9,
        }
        self._crear_borrador("BR-AUXCAT", "PRE-9992", [comp_aux, self._comp_material(0)])
        borr = repo.obtener_borrador_por_codigo("BR-AUXCAT")
        pre = HooksApu("test").verificar_pre_promocion(
            borr, ruta_canonica=str(self.prod_path)
        )
        self.assertTrue(pre["puede_promover"], pre)
        promo = self._promover("BR-AUXCAT")

        con = sqlite3.connect(str(self.prod_path))
        con.row_factory = sqlite3.Row
        try:
            ins = con.execute(
                "SELECT id, tipo, unidad FROM insumos WHERE clave=?", (clave_aux,)
            ).fetchone()
            self.assertIsNotNone(ins)
            self.assertEqual(ins["tipo"], "auxiliar")
            precio = con.execute(
                "SELECT precio, unidad, fuente FROM insumo_precios WHERE insumo_id=?",
                (ins["id"],),
            ).fetchone()
            self.assertIsNotNone(precio)
            self.assertAlmostEqual(precio["precio"], float(cand["precio_unitario_manual"]), places=2)
            linea = con.execute(
                "SELECT l.insumo_id FROM apu_lineas l WHERE l.apu_id=? AND l.orden=1",
                (promo["apu_id_produccion"],),
            ).fetchone()
            self.assertEqual(linea["insumo_id"], ins["id"])
            sub = con.execute(
                "SELECT auxiliares FROM v_apu_subtotales WHERE apu_id=?",
                (promo["apu_id_produccion"],),
            ).fetchone()
            self.assertIsNotNone(sub)
            self.assertAlmostEqual(
                sub["auxiliares"], round(0.25 * float(cand["precio_unitario_manual"]), 6), places=3
            )
        finally:
            con.close()

        # Clave AUX inexistente/sin precio se rechaza en validación
        comp_mala = dict(comp_aux)
        comp_mala["clave"] = "AUX:NO-EXISTE-9999"
        self._crear_borrador("BR-AUXCAT-MALA", "PRE-9993", [comp_mala])
        borr_mala = repo.obtener_borrador_por_codigo("BR-AUXCAT-MALA")
        pre_mala = HooksApu("test").verificar_pre_promocion(
            borr_mala, ruta_canonica=str(self.prod_path)
        )
        self.assertFalse(pre_mala["puede_promover"])

    # ------------------------------------------------------------------
    # Parte 1: nuevas vistas técnicas, oráculo silencioso y exportaciones
    # ------------------------------------------------------------------
    def test_consultar_referencia_tecnica_nuevas_vistas(self) -> None:
        from src.apu_models import ConsultarReferenciaTecnicaArgs
        from src.apu_tools import HerramientasApu

        casos = [
            ("v_concepto_rendimientos_ref", "transporte de material para afirmado"),
            ("v_receta_componentes", "transporte de material para afirmado"),
            ("rendimientos_referencia", "ladrillo bambote"),
            ("v_elementos_pesos_insumos", "tubo recto cedula 40"),
        ]
        for tabla, consulta in casos:
            h = HerramientasApu(sesion_id=f"ref-{tabla}")
            res = h.consultar_referencia_tecnica(
                ConsultarReferenciaTecnicaArgs(tabla=tabla, consulta=consulta)
            )
            self.assertTrue(res["ok"], (tabla, res))
            self.assertEqual(res["tabla_consultada"], tabla)
            self.assertGreater(res["total"], 0, tabla)
            for fila in res["resultados"]:
                for col in fila:
                    for prohibido in ("precio", "costo", "importe", "salario"):
                        self.assertNotIn(prohibido, col.lower(), (tabla, col))

    def test_semaforo_silencioso_y_valuacion_oraculo(self) -> None:
        from scripts.generar_lote_grupo_c import asignar_semaforo, valuar_borrador

        self.assertEqual(
            asignar_semaforo(id_temporales=0, bloqueos=[], desviacion_pct=15.0, precio_manual_ref=100.0),
            "VERDE",
        )
        self.assertEqual(
            asignar_semaforo(id_temporales=0, bloqueos=[], desviacion_pct=-25.0, precio_manual_ref=100.0),
            "AMARILLO",
        )
        self.assertEqual(
            asignar_semaforo(id_temporales=0, bloqueos=[], desviacion_pct=None, precio_manual_ref=None),
            "AMARILLO",
        )
        self.assertEqual(
            asignar_semaforo(id_temporales=0, bloqueos=[], desviacion_pct=45.0, precio_manual_ref=100.0),
            "ROJO",
        )
        self.assertEqual(
            asignar_semaforo(id_temporales=1, bloqueos=[], desviacion_pct=0.0, precio_manual_ref=100.0),
            "ROJO",
        )
        self.assertEqual(
            asignar_semaforo(id_temporales=0, bloqueos=["x"], desviacion_pct=0.0, precio_manual_ref=100.0),
            "ROJO",
        )
        self.assertEqual(
            asignar_semaforo(id_temporales=0, bloqueos=[], desviacion_pct=0.0, precio_manual_ref=100.0, sin_costo=True),
            "ROJO",
        )

        con = sqlite3.connect("file:canonico_lab.db?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            ins = self.insumos[0]
            costo_u = con.execute(
                "SELECT costo_unitario FROM v_insumo_costo_base WHERE clave=?",
                (ins["clave"],),
            ).fetchone()["costo_unitario"]
            payload = {
                "componentes": [
                    {
                        "tipo": "material",
                        "clave": ins["clave"],
                        "descripcion": ins["descripcion"],
                        "unidad": ins["unidad"],
                        "modo_cantidad": "cantidad",
                        "cantidad": 2.0,
                        "factor_desperdicio": 0.0,
                        "confianza": 0.8,
                    }
                ]
            }
            val = valuar_borrador(payload, con)
            self.assertAlmostEqual(val["costo_calculado"], round(2.0 * float(costo_u), 2), places=2)
            self.assertEqual(val["sin_costo"], [])
            self.assertEqual(val["id_temporales"], [])

            payload_tmp = {
                "componentes": [
                    {
                        "tipo": "mano_obra",
                        "id_temporal": "tmp-oracle-001",
                        "descripcion": "pendiente",
                        "unidad": "jor",
                        "modo_cantidad": "rendimiento",
                        "rendimiento": 8.0,
                        "factor_desperdicio": 0.0,
                        "confianza": 0.5,
                    }
                ]
            }
            val_tmp = valuar_borrador(payload_tmp, con)
            self.assertEqual(val_tmp["id_temporales"], ["tmp-oracle-001"])

            payload_malo = {
                "componentes": [
                    {
                        "tipo": "material",
                        "clave": "NO-EXISTE-ORACLE",
                        "descripcion": "x",
                        "unidad": "pza",
                        "modo_cantidad": "cantidad",
                        "cantidad": 1.0,
                        "factor_desperdicio": 0.0,
                        "confianza": 0.5,
                    }
                ]
            }
            val_malo = valuar_borrador(payload_malo, con)
            self.assertTrue(val_malo["sin_costo"])
        finally:
            con.close()

    def test_exportaciones_sin_columnas_financieras(self) -> None:
        import csv

        exports = LAB_DIR / "data" / "exports"
        with open(exports / "apus_similares.csv", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            cols = reader.fieldnames or []
            rows = list(reader)
        self.assertEqual(len(rows), 22170)
        for prohibido in (
            "costo", "precio", "apu_precio_unitario", "materiales", "mano_obra",
            "equipos", "auxiliares", "servicios", "otros",
        ):
            self.assertFalse(any(prohibido in c.lower() for c in cols), cols)

        with open(exports / "conceptos_sin_apu.csv", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            cols_c = reader.fieldnames or []
            rows_c = list(reader)
        self.assertGreater(len(rows_c), 0)
        self.assertFalse(any("precio" in c.lower() or "costo" in c.lower() for c in cols_c))
        self.assertFalse(any((r["fuente"] or "") in ("OCR_SOLO_CONCEPTOS", "OCR_CATALAGO_2026") for r in rows_c))
        self.assertTrue(all(len((r["concepto_descripcion"] or "").strip()) >= 25 for r in rows_c))
        self.assertFalse(any(str(r["concepto_clave"]).startswith("CANC-") for r in rows_c))

        with open(exports / "cola_grupo_c.csv", encoding="utf-8-sig", newline="") as f:
            rows_g = list(csv.DictReader(f))
        self.assertEqual(len(rows_g), 862)
        self.assertEqual(sum(1 for r in rows_g if r["grupo_fuente"] == "CONSOLIDADO_2026"), 742)
        self.assertEqual(sum(1 for r in rows_g if r["grupo_fuente"] == "ACUEDUCTO_CUCHILLO_II_T3"), 120)
        self.assertEqual(rows_g[0]["prioridad"], "1")
        self.assertFalse(any("precio" in c.lower() or "costo" in c.lower() for c in rows_g[0].keys()))

    def test_captura_manual_normalizacion_y_borrador(self) -> None:
        from src import apu_manual

        parsed = apu_manual.parsear_linea_insumo("2.5 m3 concreto f'c=250")
        self.assertEqual(parsed["cantidad"], 2.5)
        self.assertEqual(parsed["unidad"], "m3")
        self.assertEqual(parsed["descripcion"], "concreto f'c=250")
        parsed_sin_unidad = apu_manual.parsear_linea_insumo("3 tornillo S1 para panel")
        self.assertEqual(parsed_sin_unidad["cantidad"], 3.0)
        self.assertEqual(parsed_sin_unidad["unidad"], "")
        self.assertIn("tornillo", parsed_sin_unidad["descripcion"].lower())

        cands = apu_manual.normalizar_insumo_manual("demolicion firme concreto 8 cm")
        self.assertTrue(cands)
        for c in cands:
            self.assertIn("clave", c)
            for prohibido in ("precio", "costo", "importe", "salario"):
                self.assertFalse(any(prohibido in k.lower() for k in c.keys()))
        chosen = cands[0]
        comp = {
            "tipo": chosen["tipo"],
            "clave": chosen["clave"],
            "descripcion": chosen["descripcion"],
            "unidad": chosen["unidad"],
            "modo_cantidad": "cantidad",
            "cantidad": 0.25,
            "factor_desperdicio": 0.0,
            "confianza": 0.85,
        }
        res = apu_manual.crear_borrador_manual(
            "Prueba captura manual",
            "m2",
            [comp],
            clave_concepto="PRE-9994",
            alcance="suministro_colocacion",
        )
        codigo = res["borrador_codigo"]
        mirror = LAB_DIR / "data" / "borradores" / f"{codigo}.json"
        try:
            self.assertTrue(res["ok"])
            self.assertEqual(res["componentes"], 1)
            draft = repo.obtener_borrador_por_codigo(codigo)
            self.assertEqual(draft["estado"], "borrador_ia")
            self.assertEqual(draft["modelo_llm"], "manual-humano")
            self.assertEqual(len(json.loads(draft["payload_json"])["componentes"]), 1)
            eventos = repo.listar_eventos_borrador(draft["id"])
            self.assertTrue(any(e["evento"] == "generacion" for e in eventos))

            res_add = apu_manual.agregar_componentes_manuales(
                codigo, [self._comp_material(1, 1.0)], actor="USUARIO"
            )
            self.assertEqual(res_add["agregados"], 1)
            self.assertEqual(res_add["total_componentes"], 2)
            draft2 = repo.obtener_borrador_por_codigo(codigo)
            self.assertEqual(draft2["estado"], "en_revision")
            self.assertEqual(len(json.loads(draft2["payload_json"])["componentes"]), 2)
            correcciones = repo.listar_correcciones(draft2["id"])
            self.assertTrue(any(c["tipo_delta"] == "nuevo_componente" for c in correcciones))

            # Edición manual de la matriz presentada por Apu
            payload_edit = json.loads(draft2["payload_json"])
            comps_edit = payload_edit["componentes"]
            comps_edit[0]["cantidad"] = 0.35
            comps_edit[0]["nota"] = "Cantidad ajustada por el ingeniero"
            res_edit = apu_manual.guardar_componentes_editados(codigo, comps_edit, actor="USUARIO")
            self.assertTrue(res_edit["ok"])
            draft3 = repo.obtener_borrador_por_codigo(codigo)
            self.assertEqual(json.loads(draft3["payload_json"])["componentes"][0]["cantidad"], 0.35)
            diffs = repo.listar_correcciones(draft3["id"])
            self.assertTrue(any("cantidad" in str(d["campo_o_componente"]) for d in diffs))

            # Si no existe insumo: crear pendiente y asignarlo al componente
            nuevo = apu_manual.crear_insumo_faltante(
                "Insumo inexistente de prueba",
                "pza",
                "material",
                borrador_id=draft3["id"],
                sesion_id=draft3["sesion_id"],
            )
            self.assertTrue(nuevo["id_temporal"].startswith("tmp-"))
            pendientes = repo.listar_insumos_pendientes(borrador_id=draft3["id"], estado=None)
            self.assertTrue(any(p["id_temporal"] == nuevo["id_temporal"] for p in pendientes))
            comps_nuevo = json.loads(draft3["payload_json"])["componentes"]
            comps_nuevo.append(
                {
                    "tipo": "material",
                    "clave": None,
                    "id_temporal": nuevo["id_temporal"],
                    "descripcion": "Insumo inexistente de prueba",
                    "unidad": "pza",
                    "modo_cantidad": "cantidad",
                    "cantidad": 1.0,
                    "factor_desperdicio": 0.0,
                    "confianza": 0.7,
                    "requiere_revision": True,
                    "es_estimado": True,
                }
            )
            apu_manual.guardar_componentes_editados(codigo, comps_nuevo, actor="USUARIO")
            draft4 = repo.obtener_borrador_por_codigo(codigo)
            ultimo = json.loads(draft4["payload_json"])["componentes"][-1]
            self.assertEqual(ultimo["id_temporal"], nuevo["id_temporal"])
            self.assertIsNone(ultimo["clave"])

            with self.assertRaises(ValueError):
                apu_manual.crear_borrador_manual(
                    "Sin clave",
                    "m2",
                    [{
                        "tipo": "material",
                        "descripcion": "sin clave",
                        "unidad": "pza",
                        "modo_cantidad": "cantidad",
                        "cantidad": 1.0,
                    }],
                )
        finally:
            if mirror.exists():
                mirror.unlink()
            try:
                repo.conectar_laboratorio().close()
            except Exception:
                pass

    def test_promover_staging_aprobado_idempotente_y_guardrails(self) -> None:
        import contextlib
        import hashlib
        import io
        import os
        import tempfile
        from unittest.mock import patch
        from src import apu_headless

        def run_cli(*args: str):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = apu_headless.main(list(args))
            raw = buf.getvalue()
            self.assertTrue(raw.lstrip().startswith("{"), raw[:200])
            self.assertTrue(raw.rstrip().endswith("}"), raw[-200:])
            return rc, json.loads(raw), raw

        tmp = Path(tempfile.mkdtemp(prefix="staging_test_"))
        staging = tmp / "costos_staging.db"
        try:
            self._crear_borrador("BR-STG-1", "PRE-STG-1", [self._comp_material(0)])
            rc, env, raw = run_cli(
                "promover-staging", "--borrador", "BR-STG-1",
                "--aprobado-por", "Ing. Test", "--staging-db", str(staging),
            )
            self.assertEqual(rc, 0, env)
            self.assertEqual(env["schema_version"], "1.0")
            self.assertEqual(env["comando"], "promover-staging")
            self.assertTrue(env["ok"])
            self.assertEqual(env["exit_code"], 0)
            self.assertEqual(env["errores"], [])
            data = env["data"]
            for key in (
                "borrador_codigo", "clave_concepto", "estado_costeo",
                "payload_hash", "duplicado", "db", "id",
            ):
                self.assertIn(key, data)
            self.assertEqual(data["borrador_codigo"], "BR-STG-1")
            self.assertEqual(data["clave_concepto"], "PRE-STG-1")
            self.assertEqual(data["estado_costeo"], "pendiente")
            self.assertFalse(data["duplicado"])
            self.assertEqual(len(data["payload_hash"]), 64)
            self.assertEqual(Path(data["db"]), staging.resolve())

            con = sqlite3.connect(str(staging))
            con.row_factory = sqlite3.Row
            try:
                row = dict(con.execute("SELECT * FROM propuesta_costeo").fetchone())
                self.assertEqual(con.execute("SELECT COUNT(*) FROM propuesta_costeo").fetchone()[0], 1)
                self.assertEqual(row["borrador_codigo"], "BR-STG-1")
                self.assertEqual(row["clave_concepto"], "PRE-STG-1")
                self.assertEqual(row["accion"], "alta_apu")
                self.assertEqual(row["estado_costeo"], "pendiente")
                self.assertEqual(row["aprobado_por_lab"], "Ing. Test")
                self.assertEqual(
                    hashlib.sha256(row["payload_json"].encode("utf-8")).hexdigest(),
                    row["payload_hash"],
                )
                payload = json.loads(row["payload_json"])
                self.assertEqual(payload["clave_concepto"], "PRE-STG-1")
                self.assertEqual(payload["descripcion"], self.concepto["descripcion"])
                self.assertEqual(payload["unidad"], self.concepto["unidad"])
                self.assertEqual(payload["alcance"], "suministro_colocacion")
                self.assertEqual(len(payload["componentes"]), 1)
                self.assertIn("insumos_faltantes", payload)
                self.assertIn("revision", payload)
                self.assertEqual(payload["revision"]["estado"], "aprobado")
                self.assertEqual(payload["revision"]["aprobado_por_lab"], "Ing. Test")
                self.assertFalse(
                    any(
                        prohibido in k.lower()
                        for prohibido in ("precio", "costo", "importe", "salario")
                        for k in payload.keys()
                    ),
                    "payload_json de staging no debe exponer precios/costos",
                )
            finally:
                con.close()

            # Segunda corrida: idempotente por (borrador_codigo, payload_hash)
            rc2, env2, _ = run_cli(
                "promover-staging", "--borrador", "BR-STG-1",
                "--aprobado-por", "Ing. Test", "--staging-db", str(staging),
            )
            self.assertEqual(rc2, 0, env2)
            self.assertTrue(env2["data"]["duplicado"])
            self.assertEqual(env2["data"]["id"], data["id"])
            self.assertEqual(env2["data"]["payload_hash"], data["payload_hash"])
            con = sqlite3.connect(str(staging))
            try:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM propuesta_costeo").fetchone()[0], 1)
            finally:
                con.close()

            # Soporte --request-file / --response-file y resolución por PONTEM_STAGING_DB
            self._crear_borrador("BR-STG-2", "PRE-STG-2", [self._comp_material(1)])
            req_file = tmp / "req.json"
            resp_file = tmp / "resp.json"
            req_file.write_text(
                json.dumps({
                    "borrador": "BR-STG-2",
                    "aprobado_por": "Ing. Request",
                    "staging_db": str(staging),
                    "notas": "desde request-file",
                }),
                encoding="utf-8",
            )
            rc3, env3, raw3 = run_cli(
                "promover-staging", "--request-file", str(req_file),
                "--response-file", str(resp_file),
            )
            self.assertEqual(rc3, 0, env3)
            self.assertTrue(env3["ok"])
            self.assertEqual(env3["data"]["borrador_codigo"], "BR-STG-2")
            self.assertEqual(json.loads(resp_file.read_text(encoding="utf-8")), env3)

            # Guardar y resolver staging desde variable de entorno (sin --staging-db)
            with patch.dict(os.environ, {"PONTEM_STAGING_DB": str(staging)}):
                rc4, env4, _ = run_cli(
                    "promover-staging", "--borrador", "BR-STG-2",
                    "--aprobado-por", "Ing. Request",
                )
            self.assertEqual(rc4, 0, env4)
            self.assertEqual(env4["data"]["id"], env3["data"]["id"])
            self.assertTrue(env4["data"]["duplicado"])

            # Borrador no aprobado: falla sin escribir
            self._crear_borrador(
                "BR-STG-IA", "PRE-STG-IA", [self._comp_material(0)], estado="borrador_ia"
            )
            con = sqlite3.connect(str(staging))
            antes = con.execute("SELECT COUNT(*) FROM propuesta_costeo").fetchone()[0]
            con.close()
            rc_ia, env_ia, _ = run_cli(
                "promover-staging", "--borrador", "BR-STG-IA",
                "--aprobado-por", "Ing. Test", "--staging-db", str(staging),
            )
            self.assertNotEqual(rc_ia, 0)
            self.assertFalse(env_ia["ok"])
            self.assertEqual(env_ia["errores"][0]["codigo"], "estado_invalido")
            con = sqlite3.connect(str(staging))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM propuesta_costeo").fetchone()[0], antes)
            con.close()

            # Guardrail absoluto: nombre costos_canonico.db prohibido y no debe crearse
            canon_nombre = tmp / "costos_canonico.db"
            rc_c, env_c, _ = run_cli(
                "promover-staging", "--borrador", "BR-STG-1",
                "--aprobado-por", "Ing. Test", "--staging-db", str(canon_nombre),
            )
            self.assertNotEqual(rc_c, 0)
            self.assertFalse(env_c["ok"])
            self.assertEqual(env_c["errores"][0]["codigo"], "staging_prohibido")
            self.assertFalse(canon_nombre.exists())

            # Guardrail: misma ruta que PONTEM_COSTOS_DB (archivo existente no se toca)
            canon_env = tmp / "mi_canonico.db"
            canon_env.write_bytes(b"SENTINEL-CANONICO")
            with patch.dict(os.environ, {"PONTEM_COSTOS_DB": str(canon_env)}):
                rc_env, env_env, _ = run_cli(
                    "promover-staging", "--borrador", "BR-STG-1",
                    "--aprobado-por", "Ing. Test", "--staging-db", str(canon_env),
                )
            self.assertNotEqual(rc_env, 0)
            self.assertFalse(env_env["ok"])
            self.assertEqual(env_env["errores"][0]["codigo"], "staging_prohibido")
            self.assertEqual(canon_env.read_bytes(), b"SENTINEL-CANONICO")

            # Sin --staging-db ni PONTEM_STAGING_DB
            with patch.dict(os.environ, {"PONTEM_STAGING_DB": ""}):
                rc_nc, env_nc, _ = run_cli(
                    "promover-staging", "--borrador", "BR-STG-1", "--aprobado-por", "Ing. Test"
                )
            self.assertNotEqual(rc_nc, 0)
            self.assertFalse(env_nc["ok"])
            self.assertEqual(env_nc["errores"][0]["codigo"], "staging_no_configurado")

            # Insumos pendientes sin resolver: se marca en advertencias y payload
            self._crear_borrador("BR-STG-PEND", "PRE-STG-PEND", [self._comp_material(0)])
            datos_p = repo.obtener_borrador_por_codigo("BR-STG-PEND")
            repo.registrar_insumo_pendiente(
                "tmp-stg-pend-001", datos_p["sesion_id"], datos_p["id"],
                "mano_obra", "Cuadrilla provisional", "jor", "pendiente de clave",
            )
            rc_p, env_p, _ = run_cli(
                "promover-staging", "--borrador", "BR-STG-PEND",
                "--aprobado-por", "Ing. Test", "--staging-db", str(staging),
            )
            self.assertEqual(rc_p, 0, env_p)
            self.assertTrue(env_p["ok"])
            self.assertTrue(env_p["advertencias"])
            con = sqlite3.connect(str(staging))
            con.row_factory = sqlite3.Row
            try:
                row_p = dict(con.execute(
                    "SELECT * FROM propuesta_costeo WHERE borrador_codigo='BR-STG-PEND'"
                ).fetchone())
                payload_p = json.loads(row_p["payload_json"])
                self.assertEqual(len(payload_p["insumos_faltantes"]), 1)
                self.assertEqual(payload_p["insumos_faltantes"][0]["estado"], "pendiente")
            finally:
                con.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_app_apu_envia_a_staging_sql(self) -> None:
        from streamlit.testing.v1 import AppTest

        self._crear_borrador("BR-STG-UI", "PRE-UI-1", [self._comp_material(0)])
        staging = self.tmp / "costos_staging_ui.db"
        app_path = LAB_DIR / "apps" / "laboratorio_app.py"
        at = AppTest.from_file(str(app_path), default_timeout=30)
        at.session_state["apu_codigo_activo"] = "BR-STG-UI"
        at.run()
        self.assertFalse(at.exception, at.exception)

        campo_ruta = next(
            t for t in at.text_input if t.label == "Ruta de costos_staging.db"
        )
        campo_ruta.set_value(str(staging))
        at.run()
        self.assertFalse(at.exception, at.exception)

        boton = next(b for b in at.button if b.label == "Enviar a staging SQL")
        boton.click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(
            any("Propuesta registrada en staging" in s.value for s in at.success),
            [s.value for s in at.success],
        )

        con = sqlite3.connect(str(staging))
        con.row_factory = sqlite3.Row
        try:
            filas = [dict(r) for r in con.execute("SELECT * FROM propuesta_costeo").fetchall()]
            self.assertEqual(len(filas), 1)
            self.assertEqual(filas[0]["borrador_codigo"], "BR-STG-UI")
            self.assertEqual(filas[0]["clave_concepto"], "PRE-UI-1")
            self.assertEqual(filas[0]["estado_costeo"], "pendiente")
            self.assertEqual(filas[0]["aprobado_por_lab"], "USUARIO")
            payload_ui = json.loads(filas[0]["payload_json"])
            self.assertEqual(payload_ui["clave_concepto"], "PRE-UI-1")
        finally:
            con.close()

        # Segunda corrida desde el front end: idempotente
        boton2 = next(b for b in at.button if b.label == "Enviar a staging SQL")
        boton2.click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(
            any("ya existía en staging" in i.value for i in at.info),
            [i.value for i in at.info],
        )
        con = sqlite3.connect(str(staging))
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM propuesta_costeo").fetchone()[0], 1)
        finally:
            con.close()

        # Guardrail visible en el front end: no permite apuntar a costos_canonico.db
        canon_ui = self.tmp / "costos_canonico.db"
        campo_ruta2 = next(
            t for t in at.text_input if t.label == "Ruta de costos_staging.db"
        )
        campo_ruta2.set_value(str(canon_ui))
        at.run()
        boton3 = next(b for b in at.button if b.label == "Enviar a staging SQL")
        boton3.click().run()
        self.assertFalse(at.exception, at.exception)
        self.assertTrue(
            any("staging_prohibido" in e.value for e in at.error),
            [e.value for e in at.error],
        )
        self.assertFalse(canon_ui.exists())

    def test_id_temporal_unico_en_misma_sesion(self) -> None:
        from src.apu_tools import HerramientasApu
        from src.apu_models import ProponerInsumoNuevoArgs

        args = ProponerInsumoNuevoArgs(
            descripcion="Insumo de prueba",
            unidad="jor",
            tipo="mano_obra",
            justificacion="prueba",
        )
        h1 = HerramientasApu(sesion_id="ses-unica")
        r1 = h1.proponer_insumo_nuevo(args)
        h2 = HerramientasApu(sesion_id="ses-unica")
        r2 = h2.proponer_insumo_nuevo(args)
        self.assertTrue(r1["ok"] and r2["ok"])
        self.assertNotEqual(r1["id_temporal"], r2["id_temporal"])
        pend = repo.listar_insumos_pendientes(estado=None)
        self.assertEqual(len(pend), 2)

    # ------------------------------------------------------------------
    # Excel
    # ------------------------------------------------------------------
    def test_excel_roundtrip_sin_deltas_espurios(self) -> None:
        comp_tmp = {
            "tipo": "mano_obra",
            "id_temporal": "tmp-test-xls",
            "descripcion": "Cuadrilla excel",
            "unidad": "jor",
            "modo_cantidad": "rendimiento",
            "rendimiento": 10.0,
            "factor_desperdicio": 0.0,
            "confianza": 0.6,
        }
        self._crear_borrador(
            "BR-XLS",
            self.concepto["clave"],
            [self._comp_material(0, 1.5), comp_tmp],
            estado="borrador_ia",
        )
        xlsx = str(self.tmp / "revisado.xlsx")
        exportar_borrador_a_excel("BR-XLS", xlsx)
        import openpyxl

        wb = openpyxl.load_workbook(xlsx)
        ws = wb["Componentes"]
        headers = [ws.cell(row=1, column=c).value for c in range(1, ws.max_column + 1)]
        col = {h: i + 1 for i, h in enumerate(headers)}
        ws.cell(row=2, column=col["cantidad"], value=2.5)
        ws.cell(row=3, column=col["id_temporal"]).value = None
        ws.cell(row=3, column=col["clave"], value=self.insumos[1]["clave"])
        wb.save(xlsx)

        res = importar_excel_revisado("BR-XLS", xlsx, "Ing. Excel")
        self.assertEqual(res["deltas_registrados"], 2, res["deltas"])
        tipos = {d["tipo_delta"] for d in res["deltas"]}
        self.assertEqual(tipos, {"cambio_cantidad", "cambio_clave"})

        borr = repo.obtener_borrador_por_codigo("BR-XLS")
        self.assertEqual(borr["estado"], "en_revision")
        comps = json.loads(borr["payload_json"])["componentes"]
        self.assertEqual(comps[0]["cantidad"], 2.5)
        self.assertEqual(comps[1]["clave"], self.insumos[1]["clave"])
        self.assertIsNone(comps[1]["id_temporal"])

    # ------------------------------------------------------------------
    # A-06: historial append-only de correcciones
    # ------------------------------------------------------------------
    def test_correcciones_append_only(self) -> None:
        self._crear_borrador("BR-CORR", self.concepto["clave"], [self._comp_material(0)])
        borr = repo.obtener_borrador_por_codigo("BR-CORR")
        for valor in (2.0, 3.0):
            repo.registrar_correccion(
                borrador_id=borr["id"],
                campo_o_componente=f"{self.insumos[0]['clave']}.cantidad",
                tipo_delta="cambio_cantidad",
                valor_ia_json="1.5",
                valor_humano_json=json.dumps(valor),
                revisado_por="Ing. Test",
            )
        correcciones = repo.listar_correcciones(borr["id"])
        self.assertEqual(len(correcciones), 2)
        self.assertEqual(
            [json.loads(c["valor_humano_json"]) for c in correcciones], [2.0, 3.0]
        )


class CanceleriaTestCase(unittest.TestCase):
    """Parte 2: modelo paramétrico WLS, auditoría, APU sin LLM y app Streamlit."""

    @classmethod
    def setUpClass(cls) -> None:
        from src.canceleria import apu, model
        cls.model = model
        cls.apu = apu
        cls.partidas = model.cargar_partidas()
        cls.auditadas = model.auditar_partidas(cls.partidas)
        cls.modelo = model.calibrar_modelo(cls.auditadas)

    def test_102_partidas_9_folios_y_subtotales_005(self) -> None:
        self.assertEqual(len(self.partidas), 102)
        folios = {p["folio"] for p in self.partidas}
        self.assertEqual(len(folios), 9)
        self.assertEqual(folios, set(self.model.SUBTOTALES_PDF_ESPERADOS.keys()))
        subtotales = self.model.validar_subtotales(self.partidas)
        self.assertEqual(len(subtotales), 9)
        for s in subtotales:
            self.assertTrue(s["cuadra"], s)
            self.assertLessEqual(abs(s["diferencia"]), 0.05, s)
        # Alterar un importe en $1 debe marcar el folio como no válido
        alteradas = [dict(p) for p in self.partidas]
        alteradas[0]["importe"] = float(alteradas[0]["importe"]) + 1.0
        subs_mal = self.model.validar_subtotales(alteradas)
        self.assertTrue(any(not s["cuadra"] and abs(s["diferencia"]) > 0.05 for s in subs_mal))

        for p in self.partidas[:5]:
            self.assertEqual(p["area_u_m2"], round(p["ancho_m"] * p["alto_m"], 4))
            self.assertEqual(p["area_t_m2"], round(p["area_u_m2"] * p["cant"], 4))
            self.assertEqual(p["perim_t_ml"], round(2 * (p["ancho_m"] + p["alto_m"]) * p["cant"], 2))
            self.assertIsNotNone(p["familia"])
            self.assertIsNotNone(p["precio_m2"])

    def test_auditoria_banderas_visibles(self) -> None:
        self.assertEqual(len(self.auditadas), 102)
        banderas = [b for p in self.auditadas for b in p["banderas"]]
        self.assertIn("DOBLE_EN_V3_1", banderas)
        self.assertIn("DESCRIPCION_PERFIL_INCONSISTENTE", banderas)
        self.assertIn("POSIBLE_DUPLICADO", banderas)
        self.assertIn("CAMBIO_MEDIDAS_ENTRE_VERSIONES", banderas)
        self.assertIn("CAMBIO_ESCUADRA_ENTRE_VERSIONES", banderas)
        self.assertEqual(sum(1 for b in banderas if b == "DOBLE_EN_V3_1"), 2)
        # Nada se oculta ni se fusiona: siguen las 102 partidas
        self.assertEqual(sum(1 for p in self.auditadas if "banderas" in p), 102)
        dobles = [
            p for p in self.auditadas
            if "V3.1" in str(p.get("archivo_pdf", "")).upper()
            and str(p.get("acristalamiento", "")).upper() == "DOBLE"
        ]
        self.assertTrue(all("DOBLE_EN_V3_1" in p["banderas"] for p in dobles))

    def test_modelo_wls_estricto_y_prediccion(self) -> None:
        from src.canceleria.model import clave_grupo, familia_canceleria

        self.assertGreaterEqual(len(self.modelo.grupos), 10)
        error_global = self.modelo.error_medio_global_pct(self.auditadas)
        self.assertLess(error_global, 8.26, f"Error medio global {error_global}%")

        for key, coef in self.modelo.grupos.items():
            esperados = [
                p for p in self.auditadas
                if clave_grupo(
                    p["perfil"], p["cristal"], p["acristalamiento"],
                    p["familia"] or familia_canceleria(p["descripcion"]),
                ) == key
            ]
            self.assertEqual(coef.n, len(esperados), key)
            self.assertTrue(all(v == v for v in (coef.c_tipo, coef.c_perfil_ml, coef.c_perfil_m2, coef.c_vidrio_m2)))
            self.assertGreaterEqual(coef.c_area_total, 0)
            self.assertIn(coef.metodo, ("wls_3", "wls_2", "directo_area"))
            self.assertLess(coef.error_medio_pct, 10.0, key)

        p0 = self.auditadas[0]
        pred = self.modelo.predecir(
            p0["perfil"], p0["cristal"], p0["acristalamiento"], p0["familia"],
            p0["ancho_m"], p0["alto_m"], p0["cant"],
        )
        self.assertIsNotNone(pred)
        coef = self.modelo.coeficientes(p0["perfil"], p0["cristal"], p0["acristalamiento"], p0["familia"])
        esperado = (
            coef.c_tipo
            + 2 * (p0["ancho_m"] + p0["alto_m"]) * coef.c_perfil_ml
            + (p0["ancho_m"] * p0["alto_m"]) * (coef.c_perfil_m2 + coef.c_vidrio_m2)
        )
        self.assertAlmostEqual(pred["precio_unitario_sin_iva"], round(esperado, 2), places=2)
        self.assertAlmostEqual(pred["rango_min"], round(pred["precio_unitario_sin_iva"] * 0.9, 2), places=2)
        self.assertAlmostEqual(pred["rango_max"], round(pred["precio_unitario_sin_iva"] * 1.1, 2), places=2)

        # No mezclar grupos: combinación técnica inexistente devuelve None
        self.assertIsNone(self.modelo.predecir(
            "Perfil inexistente", "Cristal inexistente", "TRIPLE", "FAMILIA X", 1.0, 1.0
        ))
        self.assertNotEqual(
            familia_canceleria("VENTANA FIJA (EN ESCUADRA)"),
            familia_canceleria("VENTANA FIJA"),
        )
        self.assertNotEqual(
            familia_canceleria("VENTANA CORREDIZA 2 HOJAS"),
            familia_canceleria("VENTANA CORREDIZA"),
        )

    def test_apu_canceleria_cantidades_independientes_salario(self) -> None:
        from src.canceleria.apu import ParametrosAPU, calcular_apu, calcular_cantidades, obtener_jornales_referencia

        p_base = ParametrosAPU(
            salario_jornada_aluminero=1000.0,
            salario_jornada_vidriero=800.0,
            herramienta_menor_pct=0.03,
            indirectos_pct=0.10,
            utilidad_pct=0.10,
            iva_pct=0.16,
            jor_m2_aluminero=0.167,
            jor_pieza_min_aluminero=0.25,
            jor_m2_vidriero=0.08,
            jor_pieza_min_vidriero=0.125,
            costo_perfil_ml=100.0,
            costo_vidrio_m2=300.0,
        )
        p_otro = ParametrosAPU(**{**p_base.como_dict(), "salario_jornada_aluminero": 5000.0, "salario_jornada_vidriero": 4000.0})
        c1 = calcular_cantidades(1.20, 1.50, 2.0, p_base)
        c2 = calcular_cantidades(1.20, 1.50, 2.0, p_otro)
        self.assertEqual(c1, c2)
        self.assertEqual(c1["area_m2"], round(1.2 * 1.5 * 2, 4))
        self.assertEqual(c1["perim_ml"], round(2 * (1.2 + 1.5) * 2, 2))
        self.assertAlmostEqual(c1["jornadas_aluminero"], round(max(2 * 0.25, 3.6 * 0.167), 4), places=4)
        self.assertAlmostEqual(c1["jornadas_vidriero"], round(max(2 * 0.125, 3.6 * 0.08), 4), places=4)

        # Piso por pieza chica vs piso por área en pieza grande
        c_chica = calcular_cantidades(0.20, 0.30, 1.0, p_base)
        self.assertEqual(c_chica["jornadas_aluminero"], 0.25)
        self.assertEqual(c_chica["jornadas_vidriero"], 0.125)
        c_grande = calcular_cantidades(3.0, 3.0, 1.0, p_base)
        self.assertAlmostEqual(c_grande["jornadas_aluminero"], round(9.0 * 0.167, 4), places=4)
        self.assertAlmostEqual(c_grande["jornadas_vidriero"], round(9.0 * 0.08, 4), places=4)

        r1 = calcular_apu(1.20, 1.50, 2.0, p_base)
        r2 = calcular_apu(1.20, 1.50, 2.0, p_otro)
        self.assertEqual(r1["cantidades"], r2["cantidades"])
        self.assertNotEqual(r1["costo_mano_obra"], r2["costo_mano_obra"])
        self.assertAlmostEqual(
            r1["precio_sin_iva"],
            round(r1["subtotal_directo"] + r1["indirectos"] + r1["utilidad"], 2),
            places=2,
        )
        self.assertAlmostEqual(r1["iva"], round(r1["precio_sin_iva"] * 0.16, 2), places=2)
        self.assertAlmostEqual(r1["precio_con_iva"], round(r1["precio_sin_iva"] + r1["iva"], 2), places=2)
        self.assertEqual(len(r1["lineas"]), 5)

        ref = obtener_jornales_referencia()
        self.assertIsNotNone(ref["aluminero"])
        self.assertIsNotNone(ref["vidriero"])
        self.assertGreater(float(ref["aluminero"]["costo_jornal"]), 0)

    def test_export_excel_4_hojas_y_respaldo(self) -> None:
        import tempfile
        import openpyxl

        from src.canceleria.export_excel import exportar_libro_canceleria

        tmp = Path(tempfile.mkdtemp(prefix="canc_test_"))
        try:
            ruta = tmp / "canceria.xlsx"
            exportar_libro_canceleria(self.auditadas, self.modelo, ruta)
            self.assertTrue(ruta.exists())
            wb = openpyxl.load_workbook(ruta, data_only=False)
            self.assertEqual(
                wb.sheetnames,
                ["Resumen", "Catálogo 102 Partidas", "Paramétrico por Grupo", "Calculadora APU"],
            )
            self.assertEqual(wb["Catálogo 102 Partidas"].max_row, 103)
            for nombre in wb.sheetnames:
                ws = wb[nombre]
                formulas = [
                    c.value for row in ws.iter_rows() for c in row
                    if isinstance(c.value, str) and c.value.startswith("=")
                ]
                self.assertTrue(formulas, f"La hoja {nombre} debe tener fórmulas dinámicas")
            self.assertTrue(str(wb["Calculadora APU"]["B45"].value).startswith("="))

            csv_path = tmp / "respaldo.csv"
            json_path = tmp / "respaldo.json"
            self.model.exportar_respaldo_csv(self.auditadas, csv_path)
            self.model.exportar_respaldo_json(self.auditadas, json_path)
            cargadas_csv = self.model.cargar_respaldo_csv(csv_path)
            cargadas_json = self.model.cargar_respaldo_json(json_path)
            self.assertEqual(len(cargadas_csv), 102)
            self.assertEqual(len(cargadas_json), 102)
            self.assertEqual(cargadas_csv[0]["folio"], self.auditadas[0]["folio"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_app_laboratorio_tres_asistentes(self) -> None:
        from streamlit.testing.v1 import AppTest

        app_path = LAB_DIR / "apps" / "laboratorio_app.py"
        at = AppTest.from_file(str(app_path), default_timeout=30)
        at.run()
        self.assertFalse(at.exception, at.exception)
        self.assertGreaterEqual(len(at.segmented_control), 1)
        self.assertEqual(list(at.segmented_control[0].options), ["Apu", "Tako", "Lain"])
        self.assertIn("Apu", at.header[0].value)
        self.assertEqual(len(at.tabs), 4)

        at.segmented_control[0].set_value("Tako").run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("Tako", at.header[0].value)

        at.segmented_control[0].set_value("Lain").run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("Lain", at.header[0].value)

        at.segmented_control[0].set_value("Apu").run()
        self.assertFalse(at.exception, at.exception)
        self.assertIn("Apu", at.header[0].value)

    def test_app_streamlit_carga_102_partidas(self) -> None:
        from streamlit.testing.v1 import AppTest

        app_path = LAB_DIR / "apps" / "canceleria_app.py"
        at = AppTest.from_file(str(app_path), default_timeout=30)
        at.run()
        self.assertFalse(at.exception, at.exception)
        self.assertEqual(len(at.tabs), 2)
        self.assertGreaterEqual(len(at.dataframe), 2)
        self.assertEqual(len(at.dataframe[0].value), 102)
        # La combinación inicial del simulador debe existir (sin warning de grupo inexistente)
        self.assertEqual(len(at.warning), 0, [w.value for w in at.warning])


class LainTestCase(unittest.TestCase):
    """Lain: esquemas DXF desde prompts (ezdxf), ejecución y verificación."""

    _CODE_TEST = '''
import random
import ezdxf

doc = ezdxf.new("R2010")
doc.units = ezdxf.units.MM
msp = doc.modelspace()
doc.layers.add(name="A-WALL-CONC", color=8)
doc.layers.add(name="G-ANNO-TEXT", color=7)
msp.add_lwpolyline([(0, 0), (60, 0), (60, 320), (0, 320)], close=True,
                   dxfattribs={"layer": "A-WALL-CONC"})
msp.add_circle((100, 100), 10, dxfattribs={"layer": "A-WALL-CONC"})
msp.add_text("DETALLE DE PRUEBA",
             dxfattribs={"layer": "G-ANNO-TEXT", "height": 6, "insert": (10, -20)})
out_file = "detalle_prueba.dxf"
doc.saveas(out_file)
print("ok")
'''

    def test_extraer_y_validar_codigo(self) -> None:
        from src.lain.executor import extraer_codigo_python, validar_codigo_python

        respuesta = "Aquí está el script:\n```python\nimport ezdxf\n" + self._CODE_TEST + "\n```\nListo."
        codigo = extraer_codigo_python(respuesta)
        self.assertIn("import ezdxf", codigo)
        self.assertNotIn("```", codigo)
        self.assertEqual(validar_codigo_python(codigo), [])
        self.assertEqual(validar_codigo_python(self._CODE_TEST), [])
        # Rechazos de seguridad
        self.assertTrue(validar_codigo_python("import os\ndoc.saveas('a.dxf')"))
        self.assertTrue(validar_codigo_python("import ezdxf\ndoc = ezdxf.new('R2010')\ndoc.saveas('a.dxf')\nopen('x','w')"))
        self.assertTrue(validar_codigo_python("import ezdxf\ndoc = ezdxf.new('R2010')\ndoc.saveas('..\\\\x.dxf')"))
        self.assertTrue(validar_codigo_python("import ezdxf\ndoc = ezdxf.new('R2010')"))
        with self.assertRaises(Exception):
            extraer_codigo_python("")

    def test_ejecutar_codigo_genera_dxf_y_svg(self) -> None:
        import shutil
        from src.lain.executor import ejecutar_codigo_dxf

        res = ejecutar_codigo_dxf(self._CODE_TEST, incluir_svg=True)
        try:
            self.assertTrue(res["ok"])
            meta = res["metadata"]
            self.assertEqual(meta["unidades"], "mm")
            self.assertEqual(meta["dxf_version"], "AC1024")
            self.assertIn("A-WALL-CONC", meta["capas"])
            self.assertIn("G-ANNO-TEXT", meta["capas"])
            self.assertEqual(meta["entidades_por_tipo"].get("LWPOLYLINE"), 1)
            self.assertEqual(meta["entidades_por_tipo"].get("CIRCLE"), 1)
            self.assertEqual(meta["total_entidades"], 3)
            self.assertIsNotNone(meta["bbox"])
            self.assertTrue((res.get("svg") or "").startswith("<svg"))
        finally:
            shutil.rmtree(res["temp_dir"], ignore_errors=True)

    def test_servicio_generar_esquema_con_llm_mock(self) -> None:
        import tempfile
        from unittest.mock import patch
        from src.lain.service import generar_esquema

        tmp = Path(tempfile.mkdtemp(prefix="lain_svc_"))
        try:
            salida = tmp / "detalle_mock.dxf"
            with patch("src.lain.service._llamar_llm", return_value="```python\n" + self._CODE_TEST + "\n```") as mock_llm:
                res = generar_esquema("detalle de prueba mock", salida=str(salida), incluir_svg=True)
            self.assertEqual(mock_llm.call_count, 1)
            self.assertTrue(res["ok"])
            self.assertTrue(Path(res["archivo_dxf"]).exists())
            self.assertTrue(Path(res["archivo_python"]).exists())
            self.assertIn("LWPOLYLINE", res["entidades_por_tipo"])
            self.assertIn("A-WALL-CONC", res["capas"])
            self.assertTrue((res.get("svg") or "").startswith("<svg"))
            self.assertEqual(res["unidades"], "mm")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_servicio_reintenta_si_codigo_falla(self) -> None:
        import tempfile
        from unittest.mock import patch
        from src.lain.service import generar_esquema

        malo = "```python\nimport os\ndoc.saveas('x.dxf')\n```"
        bueno = "```python\n" + self._CODE_TEST + "\n```"
        tmp = Path(tempfile.mkdtemp(prefix="lain_retry_"))
        try:
            with patch("src.lain.service._llamar_llm", side_effect=[malo, bueno]) as mock_llm:
                res = generar_esquema("detalle con reintento", salida=str(tmp / "ok.dxf"))
            self.assertEqual(mock_llm.call_count, 2)
            self.assertEqual(res["intentos"], 2)
            self.assertTrue(Path(res["archivo_dxf"]).exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_lain_headless_info_y_validar(self) -> None:
        import shutil
        import subprocess
        import sys
        import tempfile
        from src.lain.executor import ejecutar_codigo_dxf

        p_info = subprocess.run(
            [sys.executable, str(LAB_DIR / "src" / "lain_headless.py"), "info"],
            cwd=str(LAB_DIR), capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(p_info.returncode, 0, p_info.stderr)
        out = json.loads(p_info.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["comando"], "info")
        self.assertIn("directorio_dxf", out["data"])

        res = ejecutar_codigo_dxf(self._CODE_TEST)
        tmp = Path(tempfile.mkdtemp(prefix="lain_cli_"))
        try:
            dxf = tmp / "detalle.dxf"
            shutil.copy2(res["temp_dxf"], dxf)
            p_val = subprocess.run(
                [sys.executable, str(LAB_DIR / "src" / "lain_headless.py"), "validar", "--archivo", str(dxf)],
                cwd=str(LAB_DIR), capture_output=True, text=True, encoding="utf-8", timeout=60,
            )
            self.assertEqual(p_val.returncode, 0, p_val.stderr)
            out_val = json.loads(p_val.stdout)
            self.assertTrue(out_val["ok"])
            self.assertEqual(out_val["data"]["unidades"], "mm")
            self.assertEqual(out_val["data"]["total_entidades"], 3)
        finally:
            shutil.rmtree(res["temp_dir"], ignore_errors=True)
            shutil.rmtree(tmp, ignore_errors=True)


class HeadlessContratoTestCase(unittest.TestCase):
    """Contrato CLI local (docs/CONTRATO_CLI_APU.md) para otros repos."""

    def _run_cli(self, *args: str, timeout: int = 60):
        import subprocess
        import sys

        proc = subprocess.run(
            [sys.executable, str(LAB_DIR / "src" / "apu_headless.py"), *args],
            cwd=str(LAB_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
        )
        payload = json.loads(proc.stdout)
        return proc, payload

    def test_info_normalizar_y_error_en_stdout_json(self) -> None:
        proc, payload = self._run_cli("info")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(payload["schema_version"], "1.0")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["comando"], "info")
        self.assertNotIn("PONTEM_API_KEY", proc.stdout)
        self.assertIn("canonico_lab", payload["data"]["rutas"])

        proc, payload = self._run_cli(
            "normalizar", "--texto", "demolicion firme concreto 8 cm", "--limite", "3"
        )
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(payload["ok"])
        candidatos = payload["data"]["candidatos"]
        self.assertTrue(candidatos)
        for c in candidatos:
            for prohibido in ("precio", "costo", "importe", "salario"):
                self.assertFalse(any(prohibido in k.lower() for k in c.keys()))

        proc, payload = self._run_cli("normalizar-lineas", "--texto", "0.5 m3 concreto f'c=250\n2 jor cuadrilla albañil")
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["total"], 2)
        self.assertGreater(len(payload["data"]["lineas"][0]["candidatos"]), 0)

        proc, payload = self._run_cli("obtener", "--borrador", "NO-EXISTE-9999")
        self.assertEqual(proc.returncode, 5)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["exit_code"], 5)
        self.assertEqual(payload["errores"][0]["codigo"], "no_encontrado")
        self.assertIsNone(payload["data"])

    def test_promover_staging_stdout_json_v1_puro_en_subproceso(self) -> None:
        import tempfile

        tmp = Path(tempfile.mkdtemp(prefix="apu_stg_cli_"))
        try:
            staging = tmp / "costos_staging.db"
            proc, payload = self._run_cli(
                "promover-staging",
                "--borrador", "NO-EXISTE-STAGING",
                "--aprobado-por", "Ing. Test",
                "--staging-db", str(staging),
            )
            self.assertEqual(proc.returncode, 5)
            self.assertEqual(proc.stdout.lstrip()[:1], "{")
            self.assertEqual(proc.stdout.rstrip()[-1:], "}")
            self.assertEqual(payload["schema_version"], "1.0")
            self.assertEqual(payload["comando"], "promover-staging")
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["exit_code"], 5)
            self.assertIsNone(payload["data"])
            self.assertEqual(payload["errores"][0]["codigo"], "no_encontrado")
            self.assertFalse(staging.exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_response_file_identico_a_stdout(self) -> None:
        import tempfile
        import contextlib
        import io
        from src import apu_headless

        tmp = Path(tempfile.mkdtemp(prefix="apu_contract_"))
        try:
            ruta = tmp / "resp.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = apu_headless.main(["info", "--response-file", str(ruta)])
            self.assertEqual(rc, 0)
            stdout_json = json.loads(buf.getvalue())
            file_json = json.loads(ruta.read_text(encoding="utf-8"))
            self.assertEqual(stdout_json, file_json)
            self.assertEqual(file_json["comando"], "info")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# Pruebas de mutación del contrato CLI sobre la BD temporal del laboratorio
def _test_headless_mutaciones(self) -> None:
    import contextlib
    import io
    import sys
    from src import apu_headless

    tmp = Path(tempfile.mkdtemp(prefix="apu_contract_mut_"))
    try:
        comp = self._comp_material(0, 1.0)
        req = {
            "concepto": "Prueba contrato CLI",
            "unidad": "m2",
            "clave_concepto": "PRE-9100",
            "componentes": [comp],
        }

        def run(*args: str):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = apu_headless.main(list(args))
            return rc, json.loads(buf.getvalue())

        rc, out = run("crear-manual", "--request-json", json.dumps(req))
        self.assertEqual(rc, 0, out)
        self.assertTrue(out["ok"])
        codigo = out["data"]["borrador_codigo"]

        rc, out = run("obtener", "--borrador", codigo)
        self.assertEqual(rc, 0)
        self.assertEqual(out["data"]["borrador_codigo"], codigo)
        self.assertIn("payload", out["data"])

        rc, out = run("validar", "--borrador", codigo)
        self.assertEqual(rc, 0, out)
        self.assertIn("valido", out["data"])
        self.assertIn("pre_promocion", out["data"])

        # Crear insumo faltante y asignarlo por edición de componentes
        rc, out = run(
            "crear-insumo-faltante",
            "--request-json",
            json.dumps({
                "descripcion": "Insumo nuevo contrato CLI",
                "unidad": "pza",
                "tipo": "material",
                "borrador_codigo": codigo,
            }),
        )
        self.assertEqual(rc, 0, out)
        id_temp = out["data"]["id_temporal"]
        self.assertTrue(id_temp.startswith("tmp-"))
        comps = [dict(comp), {
            "tipo": "material",
            "clave": None,
            "id_temporal": id_temp,
            "descripcion": "Insumo nuevo contrato CLI",
            "unidad": "pza",
            "modo_cantidad": "cantidad",
            "cantidad": 1.0,
            "factor_desperdicio": 0.0,
            "confianza": 0.7,
        }]
        rc, out = run(
            "editar-componentes",
            "--request-json",
            json.dumps({"borrador_codigo": codigo, "componentes": comps}),
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["data"]["componentes"], 2)

        # Promover sin --confirmar debe rechazarse sin tocar producción
        rc, out = run("promover", "--borrador", codigo)
        self.assertEqual(rc, 2)
        self.assertFalse(out["ok"])
        self.assertEqual(out["errores"][0]["codigo"], "confirmacion_requerida")

        # Exportar Excel (archivo temporal) y rechazar
        salida = tmp / "borrador.xlsx"
        rc, out = run("exportar-excel", "--borrador", codigo, "--salida", str(salida))
        self.assertEqual(rc, 0, out)
        self.assertTrue(salida.exists())
        rc, out = run("rechazar", "--borrador", codigo, "--motivo", "prueba")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["data"]["estado"], "rechazado")
    finally:
        # limpiar draft temporal y espejo
        try:
            borradores = repo.listar_borradores()
            for b in borradores:
                if b.get("clave_concepto") == "PRE-9100":
                    row = repo.obtener_borrador_por_codigo(b["borrador_codigo"])
                    if row:
                        con = repo.conectar_laboratorio()
                        try:
                            for tabla in ("evento_bitacora", "apu_correccion", "insumo_pendiente", "llm_bitacora"):
                                con.execute(f"DELETE FROM {tabla} WHERE borrador_id=?", (row["id"],))
                            con.execute("DELETE FROM apu_borrador WHERE id=?", (row["id"],))
                            con.commit()
                        finally:
                            con.close()
                        espejo = LAB_DIR / "data" / "borradores" / f"{b['borrador_codigo']}.json"
                        espejo.unlink(missing_ok=True)
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)


LabTestCase.test_headless_contrato_mutaciones = _test_headless_mutaciones


if __name__ == "__main__":
    unittest.main()
