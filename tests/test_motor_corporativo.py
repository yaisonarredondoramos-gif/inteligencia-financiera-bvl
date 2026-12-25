"""Pruebas del motor 1 y su Excel, con dos informes reales de la SMV en una base temporal."""
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import openpyxl

import orchestrator
from connectors.base import Documento
from connectors.smv import SMV
from database import db, universo
from engines.corporate import motor
from engines.corporate.indicadores import INDICADORES, SinDato, crecimiento, div
from export import corporativo

MUESTRAS = Path(__file__).parent / "muestras"
logging.disable(logging.CRITICAL)


class MotorCorporativo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        raiz = Path(cls.tmp.name)
        cls.parches = [mock.patch("extraction.http.RAIZ", raiz), mock.patch("export.excel.CARPETA", raiz / "exports")]
        for p in cls.parches:
            p.start()
        cls.con = db.conectar(raiz / "prueba.db")
        db.crear_esquema(cls.con)
        universo.sincronizar(cls.con)
        cls.con.execute("INSERT INTO fact_tipo_cambio (id_serie,fecha,valor) VALUES ('PD04638PD','2024-12-31',3.7)")
        for emp, ticker, frec, archivo in (("EMP011", "ALICORC1", "ANUAL", "smv_empresa_anual.html"), ("EMP007", "BBVAC1", "TRIMESTRAL", "smv_banco_trimestral.html")):
            p = dict(id_empresa=emp, ticker=ticker, base="CONSOLIDADA", frecuencia=frec, expediente=emp, fecha_publicacion="2026-01-01T00:00:00")
            orchestrator._publicar(cls.con, None, SMV(), ticker, Documento("eeff", ticker, "u", (MUESTRAS / archivo).read_bytes(), "html", p))
        motor.calcular(cls.con)

    @classmethod
    def tearDownClass(cls):
        cls.con.close()
        for p in cls.parches:
            p.stop()
        cls.tmp.cleanup()

    def ratio(self, empresa, indicador):
        return self.con.execute("SELECT valor, motivo_nulo FROM fact_ratios_financieros WHERE id_empresa=? AND id_indicador=?", (empresa, indicador)).fetchone()

    def test_ratios_calculados_a_mano(self):
        # Importes leídos en el informe anual 2025 de Alicorp.
        self.assertAlmostEqual(self.ratio("EMP011", "margen_neto")[0], 459239 / 11763822)
        self.assertAlmostEqual(self.ratio("EMP011", "margen_operativo")[0], 1034649 / 11763822)
        self.assertAlmostEqual(self.ratio("EMP011", "cobertura_intereses")[0], 1034649 / 466392)

    def test_dato_ausente_queda_vacio_con_motivo(self):
        self.assertEqual(tuple(self.ratio("EMP011", "margen_ebitda")), (None, "La SMV no informa: depreciacion"))

    def test_sin_cuatro_trimestres_no_se_inventa(self):
        valor, motivo = self.ratio("EMP007", "fin_roe")
        self.assertIsNone(valor)
        self.assertIn("Falta el informe 2024T4", motivo)

    def test_banco_y_empresa_no_comparten_indicadores(self):
        self.assertIsNone(self.ratio("EMP007", "razon_corriente"))
        self.assertIsNone(self.ratio("EMP011", "fin_roe"))

    def test_cartera_del_banco_suma_corriente_y_no_corriente(self):
        plan = motor.plan_cuentas()["FINANCIERO"]
        informe = motor.Informe(self.con, self.con.execute("SELECT * FROM v_presentacion_vigente WHERE id_empresa='EMP007'").fetchone(), plan)
        partes = [x[0] for x in self.con.execute("SELECT valor FROM fact_balance WHERE id_empresa='EMP007' AND es_comparativo=0 AND cuenta_norm='cartera_de_creditos_neto'")]
        self.assertEqual(len(partes), 2)
        self.assertEqual(informe.valor("cartera_neta"), sum(partes))

    def test_recalcular_da_lo_mismo(self):
        leer = lambda: [tuple(x) for x in self.con.execute("SELECT * FROM fact_ratios_financieros ORDER BY 1,2,3,4")]
        antes = leer()
        motor.calcular(self.con)
        self.assertEqual(antes, leer())

    def test_denominador_no_positivo(self):
        with self.assertRaises(SinDato):
            div(1, 0, "x")
        with self.assertRaises(SinDato):
            crecimiento(10, -5, "La utilidad")

    def test_catalogo_sin_repetidos(self):
        self.assertEqual(len({i.id for i in INDICADORES}), len(INDICADORES))

    def test_excel_con_tablas(self):
        libro = openpyxl.load_workbook(corporativo.exportar(self.con))
        self.assertEqual(libro.sheetnames, ["Empresas", "Periodos", "Indicadores", "Ratios", "Comparacion_Sectorial", "Cuentas_Clave", "Balance", "Resultados", "Flujos", "Proyecciones", "Escenarios", "Sensibilidad_Macro", "Modelos"])
        for hoja in libro:
            self.assertEqual(list(hoja.tables), [f"t_{hoja.title}"])
        n = self.con.execute("SELECT count(*) FROM fact_ratios_financieros").fetchone()[0]
        self.assertEqual(libro["Ratios"].max_row, n + 1)

    def test_excel_abierto_no_se_dana(self):
        with mock.patch("pathlib.Path.replace", side_effect=PermissionError), self.assertRaisesRegex(RuntimeError, "ciérrelo"):
            corporativo.exportar(self.con)


if __name__ == "__main__":
    unittest.main()
