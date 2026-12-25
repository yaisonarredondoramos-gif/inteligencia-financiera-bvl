"""Presupuesto propio: plantilla de Excel que llena el usuario. Sus datos no entran a la base ni se suben a GitHub."""
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

from config import RAIZ
from . import LINEAS, UTILIDADES

CARPETA = RAIZ / "mi_presupuesto"
PLANTILLA = "Plantilla_presupuesto.xlsx"
BLOQUES = {"presupuesto": 2, "real": 6, "anterior": 10}         # primera columna de cada bloque de cuatro trimestres
FILA = 9                                                         # primera línea del estado de resultados
FILAS = {linea: FILA + i for i, linea in enumerate(LINEAS)}
GASTOS = ("costo", "gastos_ventas", "gastos_administracion", "impuestos_otros")     # se escriben en positivo
SUMAS = {"utilidad_bruta": ("ventas", "costo"), "utilidad_operativa": ("utilidad_bruta", "gastos_ventas", "gastos_administracion", "otros_operativos"),
         "utilidad_antes_impuestos": ("utilidad_operativa", "financieros_otros"), "utilidad_neta": ("utilidad_antes_impuestos", "impuestos_otros")}


CALCULADAS = (*SUMAS, "ebitda")


class DatoInvalido(Exception):
    pass


def crear_plantilla(carpeta, empresas=()):
    """Crea la plantilla vacía si no existe. Nunca reemplaza un archivo."""
    ruta = Path(carpeta) / PLANTILLA
    if ruta.exists():
        return ruta
    ruta.parent.mkdir(parents=True, exist_ok=True)
    libro = Workbook()
    h = libro.active
    h.title = "Datos"
    verde, suave, blanco, celda = (PatternFill("solid", fgColor=c) for c in ("0B5D3B", "DDF1E4", "FFFFFF", "FFF9E5"))
    borde = Border(*[Side(style="thin", color="BFD9CA")] * 4)
    h["A1"] = "Mi presupuesto contra lo real"
    h["A1"].font = Font(bold=True, size=16, color="0B5D3B")
    for i, (texto, valor) in enumerate((("Empresa", None), ("Año", None), ("Moneda", "PEN"), ("Importes en", "miles")), 2):
        h.cell(i, 1, texto).font = Font(bold=True)
        c = h.cell(i, 2, valor)
        c.fill, c.border = celda, borde
    h["D2"] = "Llena solo las celdas amarillas. Costos, gastos e impuestos van en positivo; las utilidades se calculan solas."
    h["D3"] = "Los trimestres sin ventas se dejan vacíos. «Año anterior» es opcional."
    h["D5"] = "Depreciación y amortización: escribe la que ya está dentro de tus costos y gastos. Solo sirve para calcular el EBITDA."
    h["D4"] = "Si la empresa es una de las 15 de la plataforma, puedes dejar vacíos «Real» y «Año anterior»: se toman de la SMV."
    for lista, celda_ in (('"PEN,USD"', "B4"), ('"miles,unidades"', "B5")):
        v = DataValidation(type="list", formula1=lista, allow_blank=False)
        h.add_data_validation(v)
        v.add(celda_)
    for nombre, col in BLOQUES.items():
        h.merge_cells(start_row=FILA - 2, start_column=col, end_row=FILA - 2, end_column=col + 3)
        h.cell(FILA - 2, col, {"presupuesto": "Presupuesto", "real": "Real", "anterior": "Año anterior"}[nombre])
        for t in range(4):
            h.cell(FILA - 1, col + t, f"T{t + 1}")
            h.column_dimensions[h.cell(FILA - 1, col + t).column_letter].width = 13
    h.cell(FILA - 1, 1, "Línea")
    for f in (FILA - 2, FILA - 1):
        for c in range(1, 14):
            x = h.cell(f, c)
            x.font, x.fill, x.alignment = Font(bold=True, color="FFFFFF"), verde, Alignment(horizontal="left" if c == 1 else "center")
    for linea, f in FILAS.items():
        h.cell(f, 1, LINEAS[linea]).font = Font(bold=linea in UTILIDADES)
        for c in range(1, 14):
            x = h.cell(f, c)
            x.border, x.fill = borde, suave if linea in UTILIDADES else blanco if c == 1 else celda
            if c > 1:
                x.number_format = "#,##0;[Red]-#,##0"
                if linea == "ebitda":
                    L = x.column_letter
                    v, d = f'{L}{FILAS["ventas"]}', f'{L}{FILAS["depreciacion"]}'
                    x.value, x.font = f'=IF(OR({v}="",{d}=""),"",{L}{FILAS["utilidad_operativa"]}+{d})', Font(bold=True)
                elif linea in SUMAS:
                    L = x.column_letter
                    suma = "".join(("-" if s in GASTOS else "+") + f"{L}{FILAS[s]}" for s in SUMAS[linea])[1:]
                    x.value, x.font = f'=IF({L}{FILAS["ventas"]}="","",{suma})', Font(bold=True)
    h.column_dimensions["A"].width = 32
    h.freeze_panes = "B9"
    e = libro.create_sheet("Empresas")
    e.append(["Nombre para escribir en «Empresa»", "Código en bolsa", "Moneda"])
    for fila in empresas:
        e.append(list(fila))
    e.column_dimensions["A"].width, e.column_dimensions["B"].width = 36, 18
    for c in e[1]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), verde
    libro.save(ruta)
    return ruta


def _bloque(h, columna):
    """{trimestre: líneas con signo} de los trimestres que tienen ventas."""
    salida = {}
    for t in range(1, 5):
        crudo = {}
        for linea in (x for x in LINEAS if x not in CALCULADAS):
            c = h.cell(FILAS[linea], columna + t - 1)
            v = c.value
            if isinstance(v, str) and not v.strip():
                v = None
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
                raise DatoInvalido(f"la celda {c.coordinate} no es un número: {v}")
            if linea in (*GASTOS, "depreciacion") and v is not None and v < 0 and linea != "impuestos_otros":
                raise DatoInvalido(f"la celda {c.coordinate} ({LINEAS[linea]}) debe ir en positivo")
            crudo[linea] = v
        if crudo["ventas"] is None:
            if any(v is not None for v in crudo.values()):
                raise DatoInvalido(f"faltan las ventas en la celda {h.cell(FILAS['ventas'], columna + t - 1).coordinate}")
            continue
        s = {x: -(v or 0) if x in GASTOS else (v or 0) for x, v in crudo.items()}
        for total, partes in SUMAS.items():
            s[total] = sum(s[p] for p in partes)
        s["depreciacion"] = crudo["depreciacion"]
        s["ebitda"] = None if s["depreciacion"] is None else s["utilidad_operativa"] + s["depreciacion"]
        salida[t] = {x: None if s[x] is None else float(s[x]) for x in LINEAS}
    return salida


def leer(ruta, con=None):
    """Una entidad con la estructura común (ver motor.entidades), o None si la plantilla sigue vacía."""
    libro = load_workbook(ruta)
    try:
        if "Datos" not in libro.sheetnames:
            raise DatoInvalido("no tiene la hoja Datos de la plantilla")
        h = libro["Datos"]
        nombre, anio, moneda, unidad = (h.cell(i, 2).value for i in range(2, 6))
        bloques = {b: _bloque(h, c) for b, c in BLOQUES.items()}
    finally:
        libro.close()
    if not any(bloques.values()) and not nombre:
        return None
    if not nombre:
        raise DatoInvalido("falta la empresa (celda B2)")
    if not isinstance(anio, int) or not 2000 <= anio <= date.today().year + 10:
        raise DatoInvalido("el año (celda B3) debe ser un número, por ejemplo 2026")
    if moneda not in ("PEN", "USD") or unidad not in ("miles", "unidades"):
        raise DatoInvalido("la moneda debe ser PEN o USD, y los importes en miles o unidades")
    if not bloques["presupuesto"]:
        raise DatoInvalido("falta el presupuesto: llena las columnas B a E")
    nombre = str(nombre).strip()
    x = dict(id=Path(ruta).stem, nombre=nombre, sector="Presupuesto propio", moneda=moneda, unidad=unidad, plan="GENERAL", notas={}, datos={}, tc={})
    if con is not None:
        _completar(con, x, nombre, anio, bloques)
    vacio = dict.fromkeys(LINEAS)
    x["datos"][anio] = {t: {b: bloques[b].get(t, vacio) for b in BLOQUES} for t in range(1, 5)}
    x["tc"][anio] = {t: 1.0 if moneda == "PEN" else _cambio(con, anio, t) for t in range(1, 5)}
    return x


def _cambio(con, anio, t):
    return con and con.execute("SELECT avg(valor) FROM fact_tipo_cambio WHERE id_serie='PD04638PD' AND fecha BETWEEN ? AND date(?, '+3 months', '-1 day')", (f"{anio}-{3 * t - 2:02d}-01",) * 2).fetchone()[0]


def _completar(con, x, nombre, anio, bloques):
    """Si es una empresa de la muestra, toma de la SMV los bloques que el usuario dejó vacíos."""
    from forecasting.datos import empresas
    from .motor import publicados
    e = next((e for e in empresas(con) if nombre.casefold() in (e["nombre_comercial"].casefold(), e["ticker"].casefold(), e["razon_social"].casefold())), None)
    if e is None:
        return
    x["plan"] = e["plan_cuentas"]
    faltan = [(b, a) for b, a in (("real", anio), ("anterior", anio - 1)) if not bloques[b]]
    if not faltan:
        return
    if e["moneda_eeff"] != x["moneda"]:
        raise DatoInvalido(f"{e['nombre_comercial']} informa en {e['moneda_eeff']}: usa esa moneda o llena también lo real")
    p, factor = publicados(con, e), 1 if x["unidad"] == "miles" else 1000
    for b, a in faltan:
        bloques[b] = {t: {c: None if v is None else v * factor for c, v in p[a, t][a].items()} for t in range(1, 5) if a in p.get((a, t), {})}
    x["notas"][anio] = "Lo que no se llenó se tomó de los informes trimestrales de la SMV"


def cargar(con, carpeta=CARPETA):
    """(entidades, avisos). Lee la plantilla y cualquier copia suya que esté en la carpeta."""
    salida, avisos = [], []
    for ruta in sorted(Path(carpeta).glob("*.xlsx")):
        if ruta.name.startswith("~"):
            continue
        try:
            x = leer(ruta, con)
            if x:
                salida.append(x)
        except DatoInvalido as e:
            avisos.append(f"{ruta.name}: {e}")
        except PermissionError:
            avisos.append(f"{ruta.name}: está abierto en Excel; guárdalo, ciérralo y repite")
        except Exception as e:
            avisos.append(f"{ruta.name}: no se pudo leer ({e})")
    return salida, avisos
