"""Botón de actualización: traducción de pasos y resumen."""
import unittest

import actualizar as b


class Boton(unittest.TestCase):
    def test_pasos(self):
        self.assertIn("Bolsa", b.paso("12:00:00 INFO BVL | 3/15 VOLCABC1"))
        self.assertEqual(b.paso("12:00:00 INFO MOTOR | Excel macroeconómico\n"), "Calculando: Excel macroeconómico")
        self.assertIsNone(b.paso("12:00:00 INFO Respaldo: x.db"))

    def test_resumen(self):
        f = lambda fuente, estado, nuevos=0, errores=0: dict(fuente=fuente, estado=estado, nuevos=nuevos, modificados=0, errores=errores)
        r = dict(fuentes=[f("BCRP", "EXITOSO", 1200), f("BVL", "FALLIDO", 0, 1), f("SMV", "PENDIENTE DE INTERVENCIÓN"), f("SUNAT", "EXITOSO")],
                 motores=[dict(motor="Excel macro", estado="FALLIDO", resumen="abierto"), dict(motor="Otro", estado="EXITOSO", resumen="")])
        t = b.resumen(r)
        self.assertIn("1 200 datos nuevos", t[0])
        self.assertTrue(t[1].startswith("[X]") and t[2].startswith("[!]"))
        self.assertIn("sin novedades", t[3])
        self.assertEqual(t[4:], ["[X]  Excel macro: abierto"])


if __name__ == "__main__":
    unittest.main()
