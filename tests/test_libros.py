"""Pruebas de los libros macroeconómico y de empresas. No usan la base real ni tocan exports/."""
import json
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import pandas as pd
from openpyxl import load_workbook

from config import series_bcrp
from export import empresas, excel, macro


class Macro(unittest.TestCase):
    def test_grupos_y_nombres_cortos_validos(self):
        series = series_bcrp()
        self.assertLessEqual({s["grupo"] for s in series}, {g for _, g in macro.HOJAS})
        self.assertEqual(len({s["corto"] for s in series}), len(series))

    def test_comparar(self):
        self.assertAlmostEqual(macro.comparar(110, 100, False)[0], .1)
        self.assertEqual(macro.comparar(5.0, 4.5, True), (None, .5))
        self.assertEqual(macro.comparar(5.0, None, True), (None, None))

    def test_mes_en_curso_o_serie_cortada_queda_incompleto(self):
        s = pd.Series(1.0, index=pd.bdate_range("2026-10-01", "2026-12-22"))
        self.assertEqual([m[4] for m in macro.mensual(s, "D", date(2026, 12, 24))], [True, True, False])
        cortada = pd.Series(1.0, index=pd.bdate_range("2026-08-01", "2026-09-03"))
        self.assertEqual([m[4] for m in macro.mensual(cortada, "D", date(2026, 12, 24))], [True, False])

    def test_un_anio_atras_con_bisiesto(self):
        self.assertEqual(macro._hace_un_anio(date(2024, 2, 29)), date(2023, 2, 28))
        self.assertEqual(macro._hace_un_anio(date(2025, 2, 28)), date(2024, 2, 29))

    def test_libro_completo(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        for t in ("fact_macro", "fact_tasas", "fact_tipo_cambio"):
            con.execute(f"CREATE TABLE {t} (id_serie, fecha, valor)")
        con.execute("CREATE TABLE fact_modelos (id_modelo, version, fecha_corte, tipo, objetivo, frecuencia, rezagos, transformaciones, periodo_desde, periodo_hasta, observaciones, estado, motivo, resultados_json)")
        con.execute("CREATE TABLE fact_forecast (id_modelo, version, fecha_corte, objetivo, fecha_objetivo, valor, limite_inferior, limite_superior)")
        con.executemany("INSERT INTO fact_macro VALUES ('PN38705PM',?,?)", [("2024-01-31", 100.0), ("2025-01-31", 103.0)])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(excel, "CARPETA", Path(d)):
            libro = load_workbook(macro.exportar(con, date(2025, 2, 10)))
            filas = list(libro["Inflacion"].iter_rows(values_only=True))
            self.assertEqual(len(filas), 3)
            self.assertAlmostEqual(filas[2][6], .03)
            estados = {f[1]: f[11] for f in libro["Series"].iter_rows(min_row=2, values_only=True)}
            self.assertEqual((estados["ipc"], estados["oro"]), ("AL DIA", "SIN DATOS"))
            libro.close()

    def test_sin_datos_no_genera_libro(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        for t in ("fact_macro", "fact_tasas", "fact_tipo_cambio"):
            con.execute(f"CREATE TABLE {t} (id_serie, fecha, valor)")
        with self.assertRaises(RuntimeError):
            macro.exportar(con)


class Empresas(unittest.TestCase):
    def test_todos_los_criterios_tienen_definicion(self):
        self.assertEqual(set(empresas.universo()["reglas"]), set(empresas.CRITERIOS))

    def test_posiciones_bursatiles(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        con.executescript("""CREATE TABLE fact_riesgo (id_activo, fecha, metrica, ventana, valor, motivo_nulo);
            CREATE TABLE dim_activo_financiero (id_activo, id_empresa, ticker); CREATE TABLE dim_muestra_empresas (id_activo, en_muestra);""")
        for i in (1, 2, 3):
            con.execute("INSERT INTO dim_activo_financiero VALUES (?,?,?)", (i, f"E{i}", f"T{i}"))
            con.execute("INSERT INTO dim_muestra_empresas VALUES (?,1)", (i,))
        for metrica, valores in (("sharpe", (1.0, 2.0, None)), ("volatilidad", (.1, .2, .3)), ("beta", (1.0, .5, None))):
            con.executemany("INSERT INTO fact_riesgo VALUES (?,'2026-12-22',?,'x',?,NULL)", [(i, metrica, v) for i, v in enumerate(valores, 1)])
        puestos = {(f[1], f[3]): f[9] for f in empresas._bursatiles(con)}
        self.assertEqual([puestos[f"T{i}", "sharpe"] for i in (1, 2, 3)], [2, 1, None])
        self.assertEqual([puestos[f"T{i}", "volatilidad"] for i in (1, 2, 3)], [1, 2, 3])
        self.assertIsNone(puestos["T1", "beta"])

    def test_seleccion_lee_el_detalle(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE historial_seleccion_empresas (id, fecha, ticker, empresa, accion, motivo, detalle_json)")
        d = {"sector_bvl": "Mineras", "cotiz_desde": "", "cotiz_hasta": "", "dias_con_negociacion": "10", "pct_dias_12m": "95.5", "pct_dias_desde_2015_o_listado": "", "mediana_monto_diario_miles_PEN": "",
             "smv_anual_consol_EF/XBRL(de 11)": "11/11", "smv_anual_indiv_EF/XBRL(de 11)": "0/11", "smv_trim_consol_EF/XBRL(de 47)": "", "smv_trim_indiv_EF/XBRL(de 47)": "16/47"}
        con.execute("INSERT INTO historial_seleccion_empresas VALUES (1,'2026-12-23','T','E ','SELECCIONADA','',?)", (json.dumps(d),))
        f = next(empresas._seleccion(con))
        self.assertEqual((f[2], f[5], f[9], f[10]), ("E", None, 95.5, None))
        self.assertEqual(f[-4:], (11, 0, None, 16))


if __name__ == "__main__":
    unittest.main()
