"""Macroeconomic_Database.xlsx: series del BCRP de la base, con su resumen mensual y variaciones simples."""
import calendar
from datetime import date

import pandas as pd

from config import riesgo, series_bcrp
from engines.market.precios import sin_puntos_errados
from .excel import guardar
from .modelos import macro as hojas_modelos

HOJAS = [("PBI", "PBI"), ("Inflacion", "INFLACION"), ("Tasas", "TASAS"), ("Tipo_Cambio", "TIPO_CAMBIO"), ("Series_Macro", "OTRAS")]
FRECUENCIAS = {"D": "DIARIA", "M": "MENSUAL", "T": "TRIMESTRAL"}
MARGEN_FIN_DE_MES = 6       # días: el último dato puede caer antes por fines de semana y feriados


def en_puntos(s):
    """Tasas, diferenciales e índices de difusión se comparan por diferencia; el resto, por variación porcentual."""
    return s["unidad"] in ("%", "puntos basicos") or s["corto"] == "expectativas_3m"


def comparar(actual, previo, puntos):
    """(variación como fracción, cambio en la unidad de la serie)."""
    if actual is None or previo is None:
        return None, None
    return (None, actual - previo) if puntos else (actual / previo - 1 if previo else None, None)


def leer(con, s):
    filas = con.execute(f"SELECT fecha, valor FROM {s['tabla']} WHERE id_serie=? AND valor IS NOT NULL ORDER BY fecha", (s["codigo"],)).fetchall()
    return pd.Series([f[1] for f in filas], index=pd.to_datetime([f[0] for f in filas]), dtype=float)


def mensual(serie, frecuencia, hoy):
    """[(fin de mes, promedio, último valor, observaciones, completo)]"""
    salida = []
    for mes, g in serie.groupby([serie.index.year, serie.index.month]):
        fin = date(*mes, calendar.monthrange(*mes)[1])
        completo = frecuencia != "D" or (fin <= hoy and (fin - g.index[-1].date()).days <= MARGEN_FIN_DE_MES)
        salida.append((fin, float(g.mean()), float(g.iloc[-1]), len(g), completo))
    return salida


def _hace_un_anio(f):
    return date(f.year - 1, f.month, calendar.monthrange(f.year - 1, f.month)[1])


def exportar(con, hoy=None):
    hoy = hoy or date.today()
    indice = riesgo()["indice"]
    catalogo, detalle, resumen, matriz = [], {g: [] for _, g in HOJAS}, [], {}
    columnas = [s["corto"] for s in series_bcrp() if s["frecuencia"] != "T"]
    for s in series_bcrp():
        original = leer(con, s)
        if original.empty:
            catalogo.append((s["codigo"], s["corto"], s["nombre"], s["grupo"], FRECUENCIAS[s["frecuencia"]], s["unidad"], "BCRP", None, None, 0, None, "SIN DATOS", None))
            continue
        limpia, malos = sin_puntos_errados(original) if s["codigo"] == indice else (original, [])
        puntos, ultimo = en_puntos(s), original.index[-1].date()
        vencida = (hoy - ultimo).days > s["dias_vigencia"]
        nota = f"Punto errado de la fuente, fuera de los promedios: {', '.join(malos)}" if malos else None
        catalogo.append((s["codigo"], s["corto"], s["nombre"], s["grupo"], FRECUENCIAS[s["frecuencia"]], s["unidad"], "BCRP", original.index[0].date().isoformat(), ultimo.isoformat(),
                         len(original), float(original.iloc[-1]), "DESACTUALIZADA" if vencida else "AL DIA", nota))
        por_fecha = {f.date(): v for f, v in original.items()}
        for f, v in por_fecha.items():
            cambio = comparar(v, por_fecha.get(_hace_un_anio(f)), puntos) if s["frecuencia"] != "D" else (None, None)
            detalle[s["grupo"]].append((s["codigo"], s["corto"], f.isoformat(), FRECUENCIAS[s["frecuencia"]], v, s["unidad"], *cambio, "OBSERVADO",
                                        "Punto errado de la fuente" if f.isoformat() in malos else None))
        if s["frecuencia"] == "T":
            continue
        meses = mensual(limpia, s["frecuencia"], hoy)
        completos = {m[0]: m[1] for m in meses if m[4]}
        for fin, promedio, cierre, n, completo in meses:
            cambio = comparar(promedio, completos.get(_hace_un_anio(fin)), puntos) if completo else (None, None)
            resumen.append((s["codigo"], s["corto"], fin.isoformat(), promedio, cierre, n, int(completo), s["unidad"], *cambio, "CALCULADO" if s["frecuencia"] == "D" else "OBSERVADO"))
            if completo:
                matriz.setdefault(fin, {})[s["corto"]] = promedio
    if not any(detalle.values()):
        raise RuntimeError("Todavía no hay series macroeconómicas: ejecute --update bcrp")
    codigo, corto = ("id_serie", 12, None), ("serie", 25, None)
    cambios = [("variacion_12m", 14, "decimal"), ("cambio_12m", 12, "decimal")]
    columnas_detalle = [codigo, corto, ("fecha", 12, "fecha"), ("frecuencia", 12, None), ("valor", 16, "decimal"), ("unidad", 24, None), *cambios, ("naturaleza_dato", 15, None), ("observacion", 26, None)]
    desde, hasta = min(d[2] for g in detalle.values() for d in g), max(d[2] for g in detalle.values() for d in g)
    calendario = [(d.date().isoformat(), d.year, d.quarter, d.month, f"{d.year}-{d.month:02d}", f"{d.year}T{d.quarter}", int(d.is_month_end))
                  for d in pd.date_range(f"{desde[:4]}-01-01", f"{hasta[:4]}-12-31")]
    hojas = [
        ("Series", [codigo, corto, ("nombre", 60, None), ("grupo", 14, None), ("frecuencia", 12, None), ("unidad", 24, None), ("fuente", 9, None), ("desde", 12, "fecha"), ("hasta", 12, "fecha"),
                    ("observaciones", 14, "entero"), ("ultimo_valor", 16, "decimal"), ("estado", 16, None), ("nota", 60, None)], catalogo),
        *[(titulo, columnas_detalle, detalle[grupo]) for titulo, grupo in HOJAS],
        ("Mensual", [codigo, corto, ("fecha", 12, "fecha"), ("promedio", 16, "decimal"), ("ultimo_valor", 16, "decimal"), ("observaciones", 14, "entero"), ("mes_completo", 13, "entero"),
                     ("unidad", 24, None), *cambios, ("naturaleza_dato", 15, None)], resumen),
        ("Matriz_Mensual", [("fecha", 12, "fecha"), *[(c, max(12, len(c) + 2), "decimal") for c in columnas]],
         [(f.isoformat(), *[matriz[f].get(c) for c in columnas]) for f in sorted(matriz)]),
        ("Calendario", [("fecha", 12, "fecha"), ("anio", 8, "entero"), ("trimestre", 10, "entero"), ("mes", 6, "entero"), ("anio_mes", 10, None), ("id_periodo", 11, None), ("fin_de_mes", 11, "entero")], calendario),
        *hojas_modelos(con),
    ]
    return guardar("Macroeconomic_Database.xlsx", hojas)
