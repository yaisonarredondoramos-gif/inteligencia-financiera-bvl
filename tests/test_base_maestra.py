"""Pruebas de la base maestra. No usan la base real ni tocan exports/."""
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from openpyxl import load_workbook

from config import RAIZ
from export import base_maestra as b


class BaseMaestra(unittest.TestCase):
    def setUp(self):
        self.con = con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        con.executescript((RAIZ / "database" / "schema.sql").read_text(encoding="utf-8"))
        con.execute("PRAGMA foreign_keys=OFF")
        def poner(tabla, **v):
            con.execute(f"INSERT OR REPLACE INTO {tabla} ({','.join(v)}) VALUES ({','.join('?' * len(v))})", tuple(v.values()))
        self.poner = poner

    def test_calendario_sin_saltos_y_anios_completos(self):
        c = b.calendario(["2024-03-05", "2025-02-01"])
        self.assertEqual((len(c), c[0][0], c[-1][0]), (366 + 365, "2024-01-01", "2025-12-31"))
        self.assertEqual(c[0][1:], (2024, "T1", "2024T1", 1, "Ene", "2024-01"))

    def test_columnas_de_relacion_existen(self):
        columnas = {h: {c[0] for c in cols} for h, cols in b.COLUMNAS.items()}
        for datos, llave, apoyo in b.RELACIONES:
            self.assertIn(llave, columnas[datos])
            self.assertIn(llave, columnas[apoyo])

    def test_sin_datos_avisa(self):
        with self.assertRaises(RuntimeError):
            b.tablas(self.con, date(2025, 6, 30))

    def test_no_incluye_nivel_crediticio(self):
        texto = str(b.COLUMNAS).lower()
        for palabra in ("nivel", "puntaje", "zona", "credit"):
            self.assertNotIn(palabra, texto)

    def test_escribe_todas_las_hojas(self):
        t = {h: [tuple([None] * len(c))] for h, c in b.COLUMNAS.items()}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(b, "tablas", return_value=t):
            ruta = b.exportar(self.con, Path(d))
            libro = load_workbook(ruta)
            self.assertEqual(libro.sheetnames, ["Proceso", *b.COLUMNAS, "Diccionario"])
            libro.close()


if __name__ == "__main__":
    unittest.main()
