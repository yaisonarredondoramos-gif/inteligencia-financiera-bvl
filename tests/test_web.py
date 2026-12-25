"""Página web pública: los datos se incrustan sin romper el HTML y sin el nivel crediticio."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from export import web


class Pagina(unittest.TestCase):
    def test_incrusta_escapa_y_no_publica_el_nivel(self):
        d = {"empresas": [{"nombre": "</script><b>", "ventas": [], "proyeccion": []}], "macro": []}
        x = dict(nombre="X", sector="S", moneda="PEN", unidad="miles", plan="GENERAL", notas={}, tc={}, datos={})
        with tempfile.TemporaryDirectory() as t, mock.patch.object(web, "DESTINO", Path(t)), mock.patch.object(web, "datos", return_value=d), \
             mock.patch("engines.budget.motor.entidades", return_value=[x]), mock.patch("engines.credit.motor.leer") as nivel:
            h = web.exportar(None).read_text(encoding="utf-8")
        nivel.assert_not_called()
        datos = json.loads(re.search(r"^const D=(.+?),\$=x=>", h, re.M)[1])
        self.assertEqual(datos["ind"]["empresas"], [{"nombre": "</script><b>", "ventas": []}])
        self.assertEqual(h.count("</script>"), 1)
        self.assertNotIn("C:\\", h)

    def test_sin_presupuesto_no_reemplaza_la_pagina(self):
        with mock.patch("engines.budget.motor.entidades", return_value=[]), self.assertRaises(RuntimeError):
            web.exportar(None)


if __name__ == "__main__":
    unittest.main()
