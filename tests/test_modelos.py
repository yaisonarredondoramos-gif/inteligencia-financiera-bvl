"""Pruebas de modelos y proyecciones con series inventadas de resultado conocido. No usan la base real."""
import unittest

import numpy as np
import pandas as pd

from config import modelos, series_bcrp, universo
from forecasting import escenarios, relaciones, torneo, volatilidad
from forecasting.pruebas import benjamini_hochberg, integracion


def caminata(n, semilla, escala=1.0):
    return np.random.default_rng(semilla).normal(0, escala, n).cumsum()


class Pruebas(unittest.TestCase):
    def test_orden_de_integracion(self):
        i = pd.date_range("2010-01-31", periods=400, freq="ME")
        self.assertEqual(integracion(pd.Series(np.random.default_rng(1).normal(size=400), i))[0], 0)
        self.assertEqual(integracion(pd.Series(caminata(400, 2), i))[0], 1)

    def test_benjamini_hochberg(self):
        np.testing.assert_allclose(benjamini_hochberg([.01, .04, .03, .5]), [.04, .16 / 3, .16 / 3, .5])


class Torneo(unittest.TestCase):
    def test_nunca_ve_el_futuro(self):
        y, vistos = np.arange(60.0), []

        def espia(h_, h, omitir):
            vistos.append(len(h_))
            self.assertEqual(h_[-1], len(h_) - 1)
            return np.full(h, h_[-1])
        torneo.competir(y, {"A": espia}, 3, 10, .8)
        self.assertEqual(vistos, [*range(50, 60), 60])

    def test_metodo_mejor_reemplaza_a_la_referencia(self):
        r = torneo.competir(np.arange(100.0), torneo.MENSUALES, 6, 30, .8)
        self.assertTrue(r["supera_referencia"])
        np.testing.assert_allclose(r["valor"], np.arange(100, 106), atol=.1)

    def test_si_no_mejora_en_la_prueba_queda_la_referencia(self):
        # El candidato acierta en los primeros orígenes y falla en los últimos.
        y = np.r_[np.arange(80.0), np.full(20, 79.0)]
        r = torneo.competir(y, {"ULTIMO_VALOR": torneo.ultimo, "SUBE": lambda h_, h, o: h_[-1] + np.arange(1, h + 1)}, 2, 40, .8)
        self.assertEqual((r["candidato"], r["modelo"], r["supera_referencia"]), ("SUBE", "ULTIMO_VALOR", False))

    def test_suma_anual_e_intervalo(self):
        y = np.tile([1.0, 2, 3, 4], 12)
        r = torneo.competir(y, torneo.TRIMESTRALES, 4, 12, .8, sumas=[[0, 1, 2, 3]])
        self.assertAlmostEqual(r["sumas"][0][0], 10)
        self.assertTrue((r["inferior"] <= r["valor"]).all() and (r["valor"] <= r["superior"]).all())

    def test_autorregresivo_omite_periodos_marcados(self):
        y = np.zeros(120)
        for t in range(1, 120):
            y[t] = 1 + .5 * y[t - 1]
        y += np.random.default_rng(4).normal(0, .01, 120)
        omitir = np.zeros(120, bool)
        y[50:55], omitir[50:55] = 1000, True
        np.testing.assert_allclose(torneo.autorregresivo()(y, 3, omitir), 2, atol=.05)


class Volatilidad(unittest.TestCase):
    CFG = dict(modelos()["garch"], evaluacion=42)

    def test_pocos_datos(self):
        self.assertIn("se requieren", volatilidad.estimar(np.zeros(10), self.CFG, 252, .05)[1])

    def test_sin_agrupamiento_no_se_ejecuta(self):
        r, motivo = volatilidad.estimar(np.random.default_rng(5).normal(0, .01, 1200), self.CFG, 252, .05)
        self.assertIsNone(r)
        self.assertIn("ARCH", motivo)

    def test_recupera_garch_simulado(self):
        g, s, r = np.random.default_rng(6), 1.0, []
        for _ in range(3000):
            r.append(np.sqrt(s) * g.standard_t(8) * np.sqrt(6 / 8))
            s = .05 + .10 * r[-1] ** 2 + .85 * s
        x, motivo = volatilidad.estimar(np.array(r) / 100, self.CFG, 252, .01)
        self.assertIsNone(motivo)
        self.assertAlmostEqual(x["persistencia"], .95, delta=.04)
        self.assertAlmostEqual(x["volatilidad_largo_plazo"], .01 * 252 ** .5, delta=.03)


class Relaciones(unittest.TestCase):
    def setUp(self):
        self.i = pd.date_range("2000-01-07", periods=300, freq="W-FRI")
        self.g = np.random.default_rng(8)

    def test_granger_detecta_la_direccion(self):
        x = pd.Series(self.g.normal(size=300), self.i)
        y = .8 * x.shift(1).fillna(0) + self.g.normal(size=300)
        self.assertLess(relaciones.granger(y, x, 4, 100, .05)[0]["p_valor"], .001)
        self.assertGreater(relaciones.granger(x, y, 4, 100, .001)[0]["p_valor"], .01)

    def test_granger_rechaza_series_no_estacionarias(self):
        r, motivo = relaciones.granger(pd.Series(caminata(300, 9), self.i), pd.Series(self.g.normal(size=300), self.i), 4, 100, .05)
        self.assertIsNone(r)
        self.assertIn("no estacionaria", motivo)

    def test_vecm_solo_con_cointegracion(self):
        i = pd.date_range("1990-01-31", periods=400, freq="ME")
        a = caminata(400, 10)
        cfg = modelos()["relaciones"]
        juntas = pd.DataFrame({"a": a, "b": a + self.g.normal(0, .5, 400)}, i)
        self.assertEqual(relaciones.cointegracion(juntas, cfg, .01)[0]["rango"], 1)
        separadas = pd.DataFrame({"a": a, "b": caminata(400, 12)}, i)
        self.assertIn("no están cointegradas", relaciones.cointegracion(separadas, cfg, .01)[1])


class Panel(unittest.TestCase):
    def test_recupera_el_efecto_comun(self):
        g, p = np.random.default_rng(13), pd.period_range("2010Q1", periods=60, freq="Q")
        x = g.normal(size=60)
        d = pd.concat([pd.DataFrame({"empresa": e, "periodo": p, "x": x, "y": n + .7 * x + g.normal(0, .1, 60)}) for e, n in (("A", 1), ("B", -2))])
        r, motivo = escenarios.panel(d, ["x"], modelos()["panel"] | {"recorte": 0.0}, .05)
        self.assertIsNone(motivo)
        self.assertAlmostEqual(r["coeficientes"][0]["coeficiente"], .7, delta=.05)

    def test_sin_relacion_no_se_usa(self):
        g, p = np.random.default_rng(14), pd.period_range("2010Q1", periods=60, freq="Q")
        d = pd.DataFrame({"empresa": "A", "periodo": p, "x": g.normal(size=60), "y": g.normal(size=60)})
        self.assertIn("no explican", escenarios.panel(d, ["x"], modelos()["panel"], .01)[1])


class Configuracion(unittest.TestCase):
    def test_nombres_validos(self):
        cfg, series = modelos(), {s["corto"] for s in series_bcrp()}
        r = cfg["relaciones"]
        usados = {o["serie"] for o in cfg["macro"]["objetivos"]} | {*r["variables"], *r["cointegracion"], *r["granger_origen"], *r["granger_destino"]}
        usados |= {v for g in cfg["panel"]["grupos"].values() for v in g["variables"]}
        self.assertLessEqual(usados, series)
        grupos = [e for g in cfg["panel"]["grupos"].values() for e in g["empresas"]]
        self.assertEqual(sorted(grupos), sorted(e["id"] for e in universo()["empresa"]))
        self.assertLessEqual({v for g in cfg["panel"]["grupos"].values() for v in g["variables"]}, set(cfg["panel"]["tension"]))


if __name__ == "__main__":
    unittest.main()
