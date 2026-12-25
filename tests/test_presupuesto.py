"""Pruebas de presupuesto contra real con datos inventados. No usan la base real ni tocan exports/ o mi_presupuesto/."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook

from engines.budget import DESFAVORABLE, EN_LINEA, FAVORABLE, LINEAS, comparar, motor, propio
from export import presupuesto


def lineas(ventas, margen=.5):
    return motor.estado({"ingresos_de_actividades_ordinarias": ventas, "ganancia_perdida_bruta": ventas * margen, "gastos_de_administracion": -ventas * .1, "ganancia_perdida_operativa": ventas * .3,
                         "ganancia_perdida_antes_de_impuestos": ventas * .25, "ganancia_perdida_neta_del_ejercicio": ventas * .2}, "GENERAL")


def historia(crecimiento=1.1, desde=2018, hasta=2022):
    return {(a, t): {a: lineas(100 * t * crecimiento ** (a - desde))} for a in range(desde, hasta + 1) for t in (1, 2, 3, 4)}


class Comparar(unittest.TestCase):
    def test_estados(self):
        self.assertEqual(comparar(100, 120, .05)[2], FAVORABLE)
        self.assertEqual(comparar(100, 80, .05)[2], DESFAVORABLE)
        self.assertEqual(comparar(100, 104, .05)[2], EN_LINEA)
        self.assertEqual(comparar(-100, -120, .05)[2], DESFAVORABLE)            # costo con signo: gastó más
        self.assertEqual(comparar(100, 120, .05, gasto=True)[2], DESFAVORABLE)
        self.assertEqual(comparar(None, 5, .05), (None, None, None))

    def test_sin_porcentaje_si_se_presupuesto_perdida_o_cero(self):
        self.assertEqual(comparar(-10, 5, .05, utilidad=True), (15, None, FAVORABLE))
        self.assertEqual(comparar(0, 5, .05), (5, None, FAVORABLE))


class Referencia(unittest.TestCase):
    def test_estado_suma(self):
        x = lineas(1000)
        self.assertAlmostEqual(x["ventas"] + x["costo"], x["utilidad_bruta"])
        self.assertAlmostEqual(sum(x[c] for c in ("utilidad_bruta", "gastos_ventas", "gastos_administracion", "otros_operativos")), x["utilidad_operativa"])
        self.assertAlmostEqual(sum(x[c] for c in ("utilidad_operativa", "financieros_otros", "impuestos_otros")), x["utilidad_neta"])
        self.assertIsNone(motor.estado({"ingresos_de_actividades_ordinarias": 5}, "GENERAL"))

    def test_ebitda(self):
        cuentas = {"ingresos_de_actividades_ordinarias": 100, "ganancia_perdida_bruta": 50, "ganancia_perdida_operativa": 30, "ganancia_perdida_antes_de_impuestos": 25, "ganancia_perdida_neta_del_ejercicio": 20}
        self.assertEqual(motor.estado(cuentas, "GENERAL", 12)["ebitda"], 42)
        self.assertIsNone(motor.estado(cuentas, "GENERAL")["ebitda"])
        p = {k: {i: {**x, "depreciacion": x["ventas"] * .1, "ebitda": x["ventas"] * .4} for i, x in v.items()} for k, v in historia().items()}
        r, _ = motor.referencia(p, 2022, 3)
        self.assertAlmostEqual(r[1]["ebitda"], r[1]["utilidad_operativa"] + r[1]["depreciacion"])
        p[2020, 1][2020]["depreciacion"] = p[2020, 1][2020]["ebitda"] = None
        r, _ = motor.referencia(p, 2022, 3)
        self.assertIsNone(r[1]["ebitda"])
        self.assertIsNotNone(r[1]["utilidad_neta"])

    def test_depreciacion_acumulada_pasa_a_trimestral(self):
        class Con:
            def execute(self, *_):
                return [("2025T1", "2025T1", 10.), ("2025T2", "2025T2", 25.), ("2025T4", "2025T4", 60.), ("2025T1", "2026T1", 11.)]
        e = dict(plan_cuentas="GENERAL", id_empresa="X", base_principal="B", moneda_eeff="PEN")
        self.assertEqual(motor._depreciacion(Con(), e), {(2025, 1, 2025): 10, (2025, 2, 2025): 15, (2025, 1, 2026): 11})
        self.assertEqual(motor._depreciacion(Con(), {**e, "plan_cuentas": "FINANCIERO"}), {})

    def test_crecimiento_y_margen(self):
        r, motivo = motor.referencia(historia(), 2022, 3)
        self.assertIsNone(motivo)
        self.assertAlmostEqual(r[2]["ventas"], 200 * 1.1 ** 4)
        self.assertAlmostEqual(r[2]["utilidad_neta"], r[2]["ventas"] * .2)
        self.assertAlmostEqual(r[2]["ventas"] + r[2]["costo"], r[2]["utilidad_bruta"])

    def test_no_ve_el_futuro(self):
        p = historia()
        antes = motor.referencia(p, 2022, 3)
        p[2022, 1] = {2022: lineas(1e9)}
        p[2021, 1][2022] = lineas(1e9)              # corrección publicada durante el año evaluado
        self.assertEqual(motor.referencia(p, 2022, 3), antes)
        p[2020, 1][2021] = lineas(1e9)              # esta sí se conocía
        self.assertNotEqual(motor.referencia(p, 2022, 3), antes)

    def test_si_falta_un_trimestre_no_inventa(self):
        p = historia()
        del p[2020, 3]
        r, motivo = motor.referencia(p, 2022, 3)
        self.assertIsNone(r)
        self.assertIn("2020T3", motivo)

    def test_reclasificacion(self):
        p = historia()
        self.assertFalse(motor.reclasificado(p, 2022))
        p[2021, 2][2022] = lineas(p[2021, 2][2021]["ventas"], .6)
        self.assertTrue(motor.reclasificado(p, 2022))


class Propio(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = Path(d.name)
        self.ruta = propio.crear_plantilla(self.d)

    def llenar(self, **celdas):
        w = load_workbook(self.ruta)
        for c, v in {"B2": "Bodega", "B3": 2026, "B9": 1000, "B10": 600, "B13": 100, "F9": 900, "F10": 580, "F13": 90, **celdas}.items():
            w["Datos"][c] = v
        w.save(self.ruta)

    def test_plantilla_vacia_y_nunca_reemplazada(self):
        self.assertEqual(propio.cargar(None, self.d), ([], []))
        self.llenar()
        propio.crear_plantilla(self.d)
        self.assertEqual(load_workbook(self.ruta)["Datos"]["B2"].value, "Bodega")

    def test_lee_signos_y_totales(self):
        self.llenar()
        (x,), avisos = propio.cargar(None, self.d)
        q = x["datos"][2026]
        self.assertEqual(avisos, [])
        self.assertEqual((q[1]["presupuesto"]["costo"], q[1]["presupuesto"]["utilidad_neta"], q[1]["real"]["utilidad_neta"]), (-600, 300, 230))
        self.assertIsNone(q[2]["presupuesto"]["ventas"])
        self.assertIsNone(q[1]["presupuesto"]["ebitda"])
        self.llenar(B20=50)
        self.assertEqual(propio.cargar(None, self.d)[0][0]["datos"][2026][1]["presupuesto"]["ebitda"], 350)

    def test_filas_de_la_plantilla_coinciden_con_las_lineas(self):
        h = load_workbook(self.ruta)["Datos"]
        self.assertEqual([h.cell(propio.FILAS[x], 1).value for x in LINEAS], list(LINEAS.values()))
        self.assertEqual(h["B11"].value, '=IF(B9="","",B9-B10)')

    def test_errores_se_avisan_con_la_celda(self):
        for celdas, texto in (({"B10": "mucho"}, "B10"), ({"B10": -5}, "B10"), ({"C10": 5}, "C9"), ({"B3": "dos mil"}, "B3"), ({"B2": None}, "B2")):
            self.llenar(**{"C10": None, **celdas})
            entidades, avisos = propio.cargar(None, self.d)
            self.assertEqual(entidades, [])
            self.assertIn(texto, avisos[0])

    def test_excel_y_tablero(self):
        self.llenar()
        (x,), _ = propio.cargar(None, self.d)
        x["nombre"] = "</script><b>"
        w = load_workbook(presupuesto.libro([x], self.d / "r" / "x.xlsx", True))
        f = {r[4]: r for r in w["Resumen"].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(f["Ventas"][7:12], (1000, 900, -100, -.1, DESFAVORABLE))
        self.assertEqual(f["Ventas"][3], "T1")
        w.close()
        html = presupuesto.tablero([x], self.d / "r" / "t.html", True).read_text(encoding="utf-8")
        self.assertEqual(html.count("</script>"), 1)
        self.assertEqual(json.loads(re.search(r"const D=(\{.*?\}),\$=", html)[1])["empresas"][0]["n"], "</script><b>")


class Libro(unittest.TestCase):
    def test_solo_compara_trimestres_con_dato_real(self):
        vacio, p = dict.fromkeys(LINEAS), lineas(100)
        q = lambda real: dict(presupuesto=p, real=lineas(110) if real else vacio, anterior=vacio)
        x = dict(nombre="A", sector="S", moneda="USD", unidad="miles", plan="GENERAL", notas={}, datos={2026: {1: q(1), 2: q(1), 3: q(0), 4: q(0)}}, tc={2026: {1: 3., 2: 4., 3: None, 4: None}})
        resumen, anual, trimestral = presupuesto.filas([x], .05)
        self.assertEqual(resumen[0][3], "T1-T2")
        self.assertAlmostEqual(resumen[0][7], 200)
        self.assertAlmostEqual(resumen[0][12], 10 * 3 + 10 * 4)
        self.assertEqual({f[11] for f in trimestral if f[3] == "T3"}, {"SIN DATO REAL"})


if __name__ == "__main__":
    unittest.main()
