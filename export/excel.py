"""Escritura de libros Excel: una tabla con nombre por hoja, lista para Power BI."""
import warnings
from datetime import date

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from config import RAIZ

CARPETA = RAIZ / "exports"            # aquí quedan Base_Maestra.xlsx y el tablero HTML; los demás libros van en la subcarpeta DETALLE
DETALLE = "detalle"
FORMATOS = {"fecha": "yyyy-mm-dd", "miles": "#,##0;[Red]-#,##0", "decimal": "0.0000", "entero": "0", "pct": "0.0%"}


def _fecha(v):
    return date.fromisoformat(v[:10]) if v else None


def guardar(nombre, hojas, carpeta=None, ajustar=None):
    """hojas: [(titulo, [(columna, ancho, formato)], filas)]. Reemplaza el archivo solo si se escribió completo.

    `ajustar(libro)` permite dar formato antes de publicarlo.
    """
    carpeta = carpeta or CARPETA / DETALLE
    libro = Workbook(write_only=True)
    negrita, relleno = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3864")
    for titulo, columnas, filas in hojas:
        filas = [tuple(f) for f in filas]
        hoja = libro.create_sheet(titulo)
        hoja.freeze_panes = "A2"
        for i, (_, ancho, _) in enumerate(columnas, 1):
            hoja.column_dimensions[get_column_letter(i)].width = ancho
        cabecera = []
        for c, _, _ in columnas:
            celda = WriteOnlyCell(hoja, c)
            celda.font, celda.fill, celda.alignment = negrita, relleno, Alignment(vertical="center")
            cabecera.append(celda)
        hoja.append(cabecera)
        for f in filas:
            salida = []
            for valor, (_, _, formato) in zip(f, columnas, strict=True):
                if formato == "fecha":
                    valor = _fecha(valor)
                if formato and valor is not None:
                    celda = WriteOnlyCell(hoja, valor)
                    celda.number_format = FORMATOS[formato]
                    valor = celda
                elif isinstance(valor, str) and valor.startswith(("=", "+", "-", "@")):
                    celda = WriteOnlyCell(hoja, valor)
                    celda.data_type = "s"           # texto de la fuente: nunca una fórmula
                    valor = celda
                salida.append(valor)
            hoja.append(salida)
        tabla = Table(displayName=f"t_{titulo}", ref=f"A1:{get_column_letter(len(columnas))}{max(len(filas), 1) + 1}")
        tabla.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=False)
        tabla._initialise_columns()
        for col, (c, _, _) in zip(tabla.tableColumns, columnas):
            col.name = c
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")     # aviso de openpyxl: las columnas ya se definieron arriba
            hoja.add_table(tabla)
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta, temporal = carpeta / nombre, carpeta / f"~{nombre}.tmp"
    libro.save(temporal)
    if ajustar:
        with open(temporal, "rb") as f:
            libro = load_workbook(f)
        ajustar(libro)
        libro.save(temporal)
    try:
        temporal.replace(ruta)
    except PermissionError:
        temporal.unlink(missing_ok=True)
        raise RuntimeError(f"No se pudo reemplazar {nombre}: ciérrelo en Excel o Power BI y repita --export") from None
    return ruta
