"""Pruebas del nivel crediticio estimado con datos inventados."""
import unittest

from engines.credit import NIVELES, nivel, puntaje, zona
from engines.credit.motor import factores

BASE = dict(activo_corriente=200, pasivo_corriente=400, activo_total=400, resultados_acumulados=50, utilidad_operativa=100, patrimonio_total=1500, pasivo_total=500)


class Credito(unittest.TestCase):
    def test_ejemplo_publicado(self):
        """Ejemplo del apéndice de una tesis de la Universidad de Ciudad del Cabo: 5.21, BB, zona gris."""
        z = puntaje(*factores(BASE))
        self.assertAlmostEqual(z, 5.21, places=2)
        self.assertEqual((nivel(z), zona(z)), ("BB", "GRIS"))

    def test_cortes(self):
        for z, n in ((9, "AAA"), (7.6, "AA+"), (6.18, "BBB+"[:3]), (5.84, "BBB-"), (3.7, "CCC+"), (1.74, "D"), (-5, "D")):
            self.assertEqual(nivel(z), n)
        self.assertEqual([zona(z) for z in (5.85, 5.84, 4.5, 4.49)], ["SEGURA", "GRIS", "GRIS", "RIESGO"])
        self.assertEqual([x for x, _ in NIVELES], sorted((x for x, _ in NIVELES), reverse=True))

    def test_falta_un_dato(self):
        self.assertIsNone(factores({**BASE, "resultados_acumulados": None}))
        self.assertIsNone(factores({**BASE, "pasivo_total": 0}))
