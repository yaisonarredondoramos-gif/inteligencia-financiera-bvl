"""Pruebas del motor 2 con series inventadas de resultado conocido. No usan la base real."""
import unittest

import numpy as np
import pandas as pd

from config import riesgo
from engines.market import estadistica as est
from engines.market import portafolios as pf
from engines.market.precios import ajustar, diarios, factores, periodicos, sin_puntos_errados

DIAS = pd.bdate_range("2024-01-01", periods=6)
TC = pd.Series(4.0, index=pd.bdate_range("2023-12-01", periods=60))


class PreciosAjustados(unittest.TestCase):
    def rendimiento(self, precios, evento, moneda="PEN", **kw):
        p = pd.Series(precios, index=DIAS[: len(precios)], dtype=float)
        f = factores(p, DIAS, [evento], [], moneda, TC, **kw)
        a = p * ajustar(p, f)
        self.assertEqual(a.iloc[-1], p.iloc[-1])
        return a.iloc[2] / a.iloc[1] - 1

    def test_dividendo_neutro(self):
        self.assertAlmostEqual(self.rendimiento([10, 10, 9, 9], ("DE", 1.0, "PEN", "2024-01-02")), 0)

    def test_dividendo_en_otra_moneda(self):
        self.assertAlmostEqual(self.rendimiento([10, 10, 9, 9], ("DE", 0.25, "USD", "2024-01-02")), 0)

    def test_acciones_liberadas_son_porcentaje(self):
        self.assertAlmostEqual(self.rendimiento([11, 11, 10, 10], ("AL", 10.0, "PEN", "2024-01-02")), 0)

    def test_reduccion_de_capital(self):
        # De 100 acciones a 2 se cancelan 20 y se devuelven 20: las 80 restantes valen 180 / 80.
        self.assertAlmostEqual(self.rendimiento([2, 2, 2.25, 2.25], ("DE", 0.2, "PEN", "2024-01-02"), reducciones={"2024-01-02": 0.2}), 0)

    def test_dividendo_mayor_que_el_precio_es_error(self):
        with self.assertRaises(ValueError):
            self.rendimiento([1, 1, 1], ("DE", 5.0, "PEN", "2024-01-02"))

    def test_punto_errado_del_indice(self):
        s = pd.Series([100, 101, 75, 101, 102.0], index=DIAS[:5])
        limpia, malos = sin_puntos_errados(s)
        self.assertEqual((len(limpia), malos), (4, ["2024-01-03"]))
        caida_real = pd.Series([100, 101, 75, 74, 76.0], index=DIAS[:5])
        self.assertEqual(sin_puntos_errados(caida_real)[1], [])

    def test_dias_sin_cierre_se_cuentan(self):
        t = pd.DataFrame({"pen": [10, 11.0]}, index=DIAS[[0, 3]])
        self.assertEqual(diarios(t, DIAS).ruedas.tolist(), [3])

    def test_semana_sin_cierre_queda_vacia(self):
        s = pd.Series([1.0, np.nan, 2.0], index=pd.to_datetime(["2024-01-05", "2024-01-12", "2024-01-19"]))
        self.assertTrue(periodicos(s, "W-FRI").isna().all())


class Estadistica(unittest.TestCase):
    def setUp(self):
        self.g = np.random.default_rng(7)

    def test_beta_conocida(self):
        m = self.g.normal(0, .02, 200)
        b, a, r2, _ = est.beta(0.001 + 1.5 * m, m)
        self.assertAlmostEqual(b, 1.5)
        self.assertAlmostEqual(a, 0.001)
        self.assertAlmostEqual(r2, 1)

    def test_volatilidad_no_depende_de_los_huecos(self):
        r = self.g.normal(0, .01, 20000)
        todos = est.volatilidad_diaria(np.expm1(r), np.ones(len(r)), 252)
        pares = est.volatilidad_diaria(np.expm1(r.reshape(-1, 2).sum(1)), np.full(len(r) // 2, 2), 252)
        self.assertAlmostEqual(todos, .01 * 252 ** .5, delta=.003)
        self.assertAlmostEqual(pares, todos, delta=.004)

    def test_var_y_cvar(self):
        var, cvar = est.var_cvar(np.arange(-50, 51) / 1000, .95)
        self.assertAlmostEqual(var, .045)
        self.assertGreaterEqual(cvar, var)

    def test_caida_maxima(self):
        self.assertAlmostEqual(est.caida_maxima([100, 120, 60, 130]), -.5)

    def test_kupiec(self):
        self.assertGreater(est.kupiec(50, 1000, .05), .9)
        self.assertLess(est.kupiec(100, 1000, .05), .001)

    def test_regresion_recupera_coeficientes(self):
        x = self.g.normal(size=(500, 2))
        r = est.mco_newey_west(1 + 2 * x[:, 0] - 3 * x[:, 1] + self.g.normal(0, .01, 500), x, ["a", "b"])
        self.assertEqual([round(c["coeficiente"], 2) for c in r["coeficientes"]], [1, 2, -3])


class Portafolios(unittest.TestCase):
    def test_minima_varianza_sin_correlacion(self):
        w = pf.pesos("MINIMA_VARIANZA", np.zeros(2), np.diag([.04, .01]), 0, 1.0)
        np.testing.assert_allclose(w, [.2, .8], atol=1e-4)

    def test_respeta_peso_maximo(self):
        w = pf.pesos("MAXIMO_SHARPE", np.array([.5, .1, .1, .1, .1]), np.eye(5) * .04, .02, .25)
        self.assertAlmostEqual(w.sum(), 1)
        self.assertLessEqual(w.max(), .25 + 1e-6)

    def test_simulacion_usa_los_pesos_en_la_semana_siguiente_y_cobra_costos(self):
        semanas = pd.date_range("2024-01-05", periods=3, freq="W-FRI")
        r = pd.DataFrame({"A": [.9, .10, .0], "B": [.9, .0, .0]}, index=semanas)
        s = pf.simular(r, {semanas[0]: pd.Series({"A": .5, "B": .5})}, .01)
        self.assertEqual(len(s), 2)                         # la semana de la decisión no se gana
        self.assertAlmostEqual(s.r.iloc[0], .99 * 1.05 - 1)
        self.assertAlmostEqual(s.r.iloc[1], 0)

    def test_casa_grande_sigue_excluida(self):
        self.assertIn("CASAGRC1", [x["ticker"] for x in riesgo()["excluir"]])


if __name__ == "__main__":
    unittest.main()
