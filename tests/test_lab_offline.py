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
                    "SELECT id, clave, descripcion, unidad FROM conceptos "
                    "WHERE activo=1 ORDER BY id LIMIT 1"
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
            self.assertEqual(ins["clave"], "APU:03-2060")
            self.assertEqual(ins["tipo"], "auxiliar")
            self.assertEqual(ins["unidad"], "M3")

            linea = con.execute(
                "SELECT l.insumo_id, i.clave, i.tipo FROM apu_lineas l "
                "JOIN insumos i ON i.id = l.insumo_id "
                "WHERE l.apu_id=? AND l.orden=1",
                (r["apu_id_produccion"],),
            ).fetchone()
            self.assertEqual(linea["clave"], "APU:03-2060")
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

        # 10304-203: Demolición de firme de concreto 8 cm (concepto con precio manual PU2026)
        res = repo.buscar_auxiliares_catalogo("demolicion firme concreto 8", limite=10)
        claves = [x["clave"] for x in res]
        self.assertIn("AUX:10304-203", claves)
        res_con = repo.buscar_auxiliares_catalogo("concreto fc 250 tma 19", limite=10)
        self.assertIn("AUX:10401-294", [x["clave"] for x in res_con])
        res_exc = repo.buscar_auxiliares_catalogo("excavacion medios manuales terreno tipo I zona B", limite=10)
        self.assertIn("AUX:020237", [x["clave"] for x in res_exc])
        for item in res:
            self.assertEqual(item["tipo"], "auxiliar")
            self.assertNotIn("precio", item)
            self.assertNotIn("costo", item)
            self.assertNotIn("precio_unitario_manual", item)

        h = HerramientasApu(sesion_id="test-aux-cat")
        r = h.buscar_insumo(
            BuscarInsumoArgs(texto="demolicion firme concreto 8", tipo_opcional="auxiliar")
        )
        claves_tool = [x["clave"] for x in r["resultados"]]
        self.assertIn("AUX:10304-203", claves_tool)
        self.assertIn("AUX:10304-203", h.claves_autorizadas)
        for item in r["resultados"]:
            self.assertNotIn("precio_unitario_manual", item)

        comp_aux = {
            "tipo": "auxiliar",
            "clave": "AUX:10304-203",
            "descripcion": "Demolición de firme de concreto de 8 cm a mano",
            "unidad": "m2",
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
                "SELECT id, tipo, unidad FROM insumos WHERE clave='AUX:10304-203'"
            ).fetchone()
            self.assertIsNotNone(ins)
            self.assertEqual(ins["tipo"], "auxiliar")
            self.assertEqual(ins["unidad"], "m2")
            precio = con.execute(
                "SELECT precio, unidad, fuente FROM insumo_precios WHERE insumo_id=?",
                (ins["id"],),
            ).fetchone()
            self.assertIsNotNone(precio)
            self.assertEqual(precio["precio"], 93.48)
            linea = con.execute(
                "SELECT l.insumo_id FROM apu_lineas l WHERE l.apu_id=? AND l.orden=1",
                (promo["apu_id_produccion"],),
            ).fetchone()
            self.assertEqual(linea["insumo_id"], ins["id"])
            sub = con.execute(
                "SELECT auxiliares, costo_directo FROM v_apu_subtotales WHERE apu_id=?",
                (promo["apu_id_produccion"],),
            ).fetchone()
            self.assertIsNotNone(sub)
            self.assertAlmostEqual(sub["auxiliares"], round(0.25 * 93.48, 6), places=4)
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


if __name__ == "__main__":
    unittest.main()
