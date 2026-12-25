"""Página web: los datos se incrustan sin romper el HTML."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from export import web


class Pagina(unittest.TestCase):
    def test_incrusta_y_escapa(self):
        d = {"empresas": [{"nombre": "</script><b>"}], "macro": []}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(web, "DESTINO", Path(t)), mock.patch.object(web, "datos", return_value=d):
            h = web.exportar(None).read_text(encoding="utf-8")
        self.assertEqual(json.loads(re.search(r"^const D=(.+);$", h, re.M)[1]), d)
        self.assertEqual(h.count("</script>"), 1)
        self.assertNotIn("C:\\", h)


if __name__ == "__main__":
    unittest.main()
