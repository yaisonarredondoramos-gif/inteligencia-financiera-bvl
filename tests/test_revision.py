"""Revisión de la muestra con fuentes simuladas: no usa internet ni la base real."""
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from config import RAIZ
from extraction.http import FuenteNoDisponible, IntervencionRequerida
from selection import criterios as c
from selection import revision

REGLAS = dict(frecuencia_12m_min=95.0, frecuencia_historica_min=75.0, anios_eeff_min=2, trimestres_eeff_min=4, maximo_por_sector=2, minimo_por_sector=1, tamano=3)
EXIGIBLES = (["2023A", "2024A"], ["2024T1", "2024T2", "2024T3", "2024T4", "2025T1"])


def m(ticker, sector, monto, en_muestra=0, estado=c.CUMPLE):
    return dict(ticker=ticker, sector=sector, mediana_miles_pen=monto, en_muestra=en_muestra, estado=estado, motivo=None)


class Reglas(unittest.TestCase):
    def test_nombres(self):
        op = [("1", "COMPAÑÍA MINERA ABC S.A.A. (ANTES XYZ S.A.)"), ("2", "ABC HOLDING S.A."), ("3", "DOBLE S.A."), ("4", "DOBLE S.A.A.")]
        self.assertEqual(c.buscar_codigo("COMPANIA MINERA ABC SOCIEDAD ANONIMA ABIERTA", op)[0], "1")
        self.assertIsNone(c.buscar_codigo("DOBLE", op)[0])                      # dos posibles: no se adivina
        self.assertIsNone(c.buscar_codigo("ABC HOLDINGS", op)[0])
        self.assertIn("[2]", c.buscar_codigo("ABC HOLDINGS", op)[1][0])

    def test_periodos(self):
        self.assertEqual(c.periodo_smv(["2025", "ABC", "Estados Financieros"], "ANUAL"), "2025A")
        self.assertEqual(c.periodo_smv(["2025", "IV", "ABC"], "TRIMESTRAL"), "2025T4")
        self.assertIsNone(c.periodo_smv(["", "IV"], "TRIMESTRAL"))

    def test_estados(self):
        cob = lambda a, t: {"ANUAL": set(a), "TRIMESTRAL": set(t)}
        completa = cob(*EXIGIBLES)
        self.assertEqual(c.estados({"CONSOLIDADA": cob([], []), "INDIVIDUAL": completa}, EXIGIBLES, REGLAS, 1)[::2], (c.CUMPLE, "INDIVIDUAL"))
        self.assertEqual(c.estados({"INDIVIDUAL": cob(EXIGIBLES[0], EXIGIBLES[1][:4])}, EXIGIBLES, REGLAS, 1)[0], c.CUMPLE)
        self.assertIn("último trimestre", c.estados({"INDIVIDUAL": cob(EXIGIBLES[0], EXIGIBLES[1][:4])}, EXIGIBLES, REGLAS, 0)[1])
        self.assertEqual(c.estados({"INDIVIDUAL": cob(["2024A"], EXIGIBLES[1])}, EXIGIBLES, REGLAS, 1)[0], c.NO_CUMPLE)

    def test_eleccion_por_sector_y_tope(self):
        self.assertEqual(c.elegir([m("A", "X", 9), m("B", "X", 8), m("C", "X", 7), m("D", "Y", 1)], REGLAS), ["A", "D", "B"])

    def test_propuesta(self):
        r = {x["ticker"]: x["propuesta"] for x in c.proponer([m("A", "X", 9, 1), m("B", "X", 8), m("C", "X", 7, 1), m("D", "Y", 1, 1), m("E", "Y", 5, 0, c.NO_CUMPLE)], REGLAS)}
        self.assertEqual(r, {"A": "MANTENER", "B": "INCORPORAR", "C": "RETIRAR", "D": "MANTENER", "E": "NO ELEGIBLE"})

    def test_sin_verificar_conserva_su_lugar(self):
        e = c.proponer([m("A", "X", 9), m("B", "X", 8), m("C", "X", 7, 1, c.SIN_VERIFICAR), m("D", "Y", 1, 1)], REGLAS)
        r = {x["ticker"]: x["propuesta"] for x in e}
        self.assertEqual(r["C"], "MANTENER")
        self.assertEqual(sum(v in ("MANTENER", "INCORPORAR") for v in r.values()), 3)


class BolsaFalsa:
    """Cuatro acciones con negociación diaria salvo RALA; NUEVA es la más líquida."""
    montos = {"VIEJA": 1e6, "NUEVA": 5e6, "RALA": 9e6, "OTRA": 1e5}

    def __init__(self, caidas=()):
        self.caidas = caidas

    def emisores(self):
        return [dict(stock=[t], index=["S&P Peru Select"], companyName=f"{t} S.A.A.", sectorDescription="X", companyCode=t) for t in self.montos]

    def negociacion(self, ticker, desde):
        if ticker in self.caidas:
            raise FuenteNoDisponible("caída")
        dias = [(date.today() - timedelta(days=i)).isoformat() for i in range(1, 300)]
        return {d: self.montos[ticker] for i, d in enumerate(dias) if ticker != "RALA" or i % 2}, len(dias)

    def valor(self, codigo, ticker):
        return dict(isin="PE" + ticker, capitalizacion=1.0, moneda_capitalizacion="S/")


class SmvFalsa:
    def __init__(self, error=None, vacio=None):
        self.error, self.vacio = error, vacio

    def opciones(self):
        return [(t, f"{t} S.A.") for t in BolsaFalsa.montos]

    def periodos(self, codigo, frecuencia, base):
        if self.error:
            raise self.error
        if frecuencia == self.vacio:
            return set()
        return set(EXIGIBLES[0] if frecuencia == "ANUAL" else EXIGIBLES[1])


class Proceso(unittest.TestCase):
    def setUp(self):
        self.con = sqlite3.connect(":memory:", isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.addCleanup(self.con.close)
        self.con.executescript((RAIZ / "database" / "schema.sql").read_text(encoding="utf-8"))
        cfg = dict(version="prueba", reglas=REGLAS | {"tamano": 1}, revision=dict(trimestres_atraso_max=1, dias_sin_negociar=30, fallos_max=.3, filiales={}, sectores_excluidos=["Etfs"]),
                   empresa=[dict(id="E1", ticker="VIEJA", razon_social="VIEJA", sector="X", cod_bvl="VIEJA", cod_smv="VIEJA", base_principal="INDIVIDUAL", indice_sp_peru="Select", en_muestra=True)])
        for destino, valor in (("universo", lambda: cfg), ("periodos_exigibles", lambda: EXIGIBLES), ("_codigos_smv", lambda: {"VIEJA": "VIEJA"})):
            p = mock.patch.object(revision, destino, valor)
            p.start()
            self.addCleanup(p.stop)
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.carpeta = Path(t.name)

    def correr(self, bolsa=None, smv=None):
        r = revision.ejecutar(self.con, bolsa or BolsaFalsa(), smv or SmvFalsa(), self.carpeta)
        return r, {x["ticker"]: x["propuesta"] for x in r["evaluadas"]}

    def test_propone_y_no_aplica(self):
        for _ in range(2):          # repetir el mismo día no duplica
            r, p = self.correr()
        self.assertEqual(p, {"NUEVA": "INCORPORAR", "VIEJA": "RETIRAR", "OTRA": "RESERVA"})      # RALA no pasa el filtro anual
        self.assertEqual(self.con.execute("SELECT count(*) FROM revision_muestra").fetchone()[0], 3)
        self.assertEqual(self.con.execute("SELECT count(*) FROM dim_muestra_empresas").fetchone()[0], 0)
        self.assertIn('ruc = "COMPLETAR"', r["borrador"].read_text(encoding="utf-8"))
        self.assertIn("NO se aplicaron", revision.texto(r))

    def test_falla_de_la_smv_no_retira(self):
        r, p = self.correr(smv=SmvFalsa(FuenteNoDisponible("caída")))
        self.assertEqual((p["VIEJA"], p["NUEVA"]), ("MANTENER", "POR VERIFICAR"))

    def test_respuesta_vacia_no_prueba_que_falten(self):
        r, p = self.correr(smv=SmvFalsa(vacio="TRIMESTRAL"))
        self.assertEqual((p["VIEJA"], p["NUEVA"]), ("MANTENER", "POR VERIFICAR"))

    def test_fondos_no_se_evaluan(self):
        b = BolsaFalsa()
        lista = b.emisores()
        lista[1]["sectorDescription"] = "Etfs"
        b.emisores = lambda: lista
        self.assertNotIn("NUEVA", self.correr(b)[1])

    def test_captcha_detiene_la_consulta(self):
        r, p = self.correr(smv=SmvFalsa(IntervencionRequerida("captcha")))
        self.assertEqual(p["VIEJA"], "MANTENER")
        self.assertTrue(any("intervención" in a for a in r["avisos"]))

    def test_falla_de_precios_no_retira(self):
        self.assertEqual(self.correr(BolsaFalsa(["VIEJA"]))[1]["VIEJA"], "MANTENER")

    def test_bolsa_caida_no_registra_nada(self):
        with self.assertRaises(FuenteNoDisponible):
            self.correr(BolsaFalsa(["VIEJA", "NUEVA"]))
        self.assertEqual(self.con.execute("SELECT count(*) FROM revision_muestra").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
