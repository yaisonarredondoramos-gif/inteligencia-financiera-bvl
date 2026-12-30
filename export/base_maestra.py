"""Base_Maestra.xlsx: de todo lo extraído, solo las tablas necesarias para los tableros, más una hoja que explica cómo se obtuvo cada una.

Modelo estrella: cuatro tablas de datos (Resultados, Balance, Precios, Macro) y tres de apoyo (Empresas, Calendario, Lineas). Solo lee la base.
"""
from datetime import date

import pandas as pd

from engines.budget import ADICIONALES, LINEAS, LINEAS_BANCO, UTILIDADES
from . import excel
from .macro import leer, mensual
from config import riesgo, series_bcrp
from engines.market.precios import sin_puntos_errados

LIBRO = "Base_Maestra.xlsx"
MESES = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Set", "Oct", "Nov", "Dic")
SERIES = {"tc_venta": "tipo_cambio", "tasa_referencia": "tasa_referencia", "inflacion_12m": "inflacion_12m", "pbi_var_12m": "pbi_var_12m", "cobre": "cobre", "oro": "oro", "indice_bvl": "indice_bvl"}
SALDOS = ("activo_corriente", "activo_total", "pasivo_corriente", "pasivo_total", "patrimonio_total")
EMPRESAS = """SELECT e.id_empresa, e.nombre_comercial, s.nombre, a.ticker, e.moneda_eeff, a.moneda, CASE e.plan_cuentas WHEN 'FINANCIERO' THEN 'SI' ELSE 'NO' END, e.ruc
              FROM dim_muestra_empresas m JOIN dim_empresa e USING (id_empresa) JOIN dim_activo_financiero a ON a.id_activo=m.id_activo JOIN dim_sector s USING (id_sector)
              WHERE m.en_muestra=1 ORDER BY 1"""
RESULTADOS = """SELECT p.id_empresa, d.fecha_fin, p.concepto, p.presupuesto, p.real, p.anio_anterior, p.presupuesto*p.tipo_cambio, p.real*p.tipo_cambio
                FROM fact_presupuesto p JOIN dim_periodo d ON d.id_periodo=p.anio||'T'||p.trimestre JOIN dim_muestra_empresas m ON m.id_empresa=p.id_empresa AND m.en_muestra=1
                WHERE p.concepto NOT IN ({}) ORDER BY 1, 2"""
BALANCE = """SELECT c.id_empresa, d.fecha_fin, {}, max(CASE WHEN c.concepto='utilidad_neta' AND c.ventana='12 MESES' THEN c.valor END),
             (SELECT r.valor FROM fact_ratios_financieros r WHERE r.id_empresa=c.id_empresa AND r.id_periodo=c.id_periodo AND r.id_indicador IN ('roe','fin_roe') AND r.valor IS NOT NULL)
             FROM fact_cuentas_clave c JOIN dim_periodo d USING (id_periodo) JOIN dim_muestra_empresas m ON m.id_empresa=c.id_empresa AND m.en_muestra=1
             WHERE d.tipo='TRIMESTRAL' GROUP BY c.id_empresa, c.id_periodo HAVING max(CASE WHEN c.concepto='activo_total' THEN c.valor END) IS NOT NULL ORDER BY 1, 2"""
PRECIOS = """SELECT a.id_empresa, p.fecha, p.cierre, j.cierre_ajustado_pen, r.valor, v.cantidad, v.monto_pen
             FROM fact_precios p JOIN dim_muestra_empresas m ON m.id_activo=p.id_activo AND m.en_muestra=1 JOIN dim_activo_financiero a ON a.id_activo=p.id_activo
             LEFT JOIN fact_precios_ajustados j ON j.id_activo=p.id_activo AND j.fecha=p.fecha
             LEFT JOIN fact_rendimientos r ON r.id_activo=p.id_activo AND r.fecha=p.fecha AND r.frecuencia='DIARIA' AND r.tipo='TOTAL_PEN'
             LEFT JOIN fact_volumen v ON v.id_activo=p.id_activo AND v.fecha=p.fecha WHERE p.cierre IS NOT NULL ORDER BY 1, 2"""

# hoja: [(columna, ancho, formato, qué es)]
COLUMNAS = {
    "Empresas": [("id_empresa", 12, None, "Código único. Une con Resultados, Balance y Precios"), ("empresa", 24, None, "Nombre comercial"), ("sector", 24, None, "Sector de la BVL"), ("ticker", 12, None, "Código en bolsa"),
                 ("moneda_estados", 16, None, "Moneda de Resultados y Balance (PEN o USD)"), ("moneda_accion", 15, None, "Moneda de cierre en Precios"), ("es_banco", 10, None, "SI: usa los nombres de línea de los bancos"), ("ruc", 14, None, "Vacío si no tiene RUC peruano")],
    "Calendario": [("fecha", 12, "fecha", "Un día por fila, sin saltos. Une con las cuatro tablas de datos"), ("anio", 8, "entero", "Año"), ("trimestre", 11, None, "T1 a T4"), ("periodo", 10, None, "Año y trimestre: 2025T1"),
                   ("mes", 7, "entero", "1 a 12: sirve para ordenar nombre_mes"), ("nombre_mes", 12, None, "Ene a Dic"), ("anio_mes", 11, None, "2025-01")],
    "Lineas": [("id_linea", 26, None, "Código de la línea. Une con Resultados"), ("linea", 32, None, "Nombre para mostrar"), ("linea_en_bancos", 30, None, "Nombre que le corresponde en Credicorp y BBVA Perú"),
               ("orden", 8, "entero", "Orden del estado de resultados: use «Ordenar por columna»"), ("tipo", 12, None, "SUBTOTAL ya incluye las líneas anteriores: no sumar con ellas")],
    "Resultados": [("id_empresa", 12, None, "Código de la empresa"), ("fecha", 12, "fecha", "Cierre del trimestre"), ("id_linea", 26, None, "Código de la línea"), ("budget", 16, "miles", "ESTIMADO con el historial. No es el presupuesto oficial. Miles, moneda de la empresa"),
                   ("real", 16, "miles", "Informe trimestral de la SMV. Miles. Vacío si aún no se publica"), ("anio_anterior", 16, "miles", "Mismo trimestre del año anterior"),
                   ("budget_soles", 16, "miles", "budget por el dólar promedio del trimestre: permite comparar empresas"), ("real_soles", 16, "miles", "real por el dólar promedio del trimestre")],
    "Balance": [("id_empresa", 12, None, "Código de la empresa"), ("fecha", 12, "fecha", "Cierre del trimestre. Es un saldo: no sumar entre trimestres"), *[(c, 20, "miles", t) for c, t in zip(SALDOS, (
        "Miles. Vacío en los bancos: no lo informan", "Miles", "Miles. Vacío en los bancos: no lo informan", "Miles", "Miles"))], ("utilidad_neta_12m", 19, "miles", "Utilidad neta de los últimos 12 meses"),
                ("roe", 9, "pct", "Utilidad de 12 meses entre patrimonio promedio, de la controladora. No sumar ni promediar")],
    "Precios": [("id_empresa", 12, None, "Código de la empresa (una acción por empresa)"), ("fecha", 12, "fecha", "Día con precio de cierre"), ("cierre", 12, "decimal", "Precio publicado, en la moneda de la acción"),
                ("cierre_ajustado_soles", 22, "decimal", "Cierre corregido por dividendos y cambios de acciones, en soles: use este para gráficos y riesgo"),
                ("rendimiento_diario", 19, "decimal", "Variación frente al cierre anterior, con dividendos, en soles. 0.01 = 1 %"), ("acciones_negociadas", 20, "miles", "Cantidad del día"), ("monto_soles", 16, "miles", "Monto negociado del día")],
    "Macro": [("fecha", 12, "fecha", "Fin de mes; solo meses completos"), ("tipo_cambio", 13, "decimal", "Soles por dólar, promedio del mes"), ("tasa_referencia", 16, "decimal", "Tasa del BCRP, %"), ("inflacion_12m", 14, "decimal", "Inflación de 12 meses, %"),
              ("pbi_var_12m", 13, "decimal", "PBI mensual frente al mismo mes del año anterior, %"), ("cobre", 11, "decimal", "Centavos de dólar por libra"), ("oro", 11, "decimal", "Dólares por onza"), ("indice_bvl", 13, "decimal", "Índice General de la BVL")],
}
RELACIONES = [("Resultados", "id_empresa", "Empresas"), ("Resultados", "fecha", "Calendario"), ("Resultados", "id_linea", "Lineas"), ("Balance", "id_empresa", "Empresas"), ("Balance", "fecha", "Calendario"),
              ("Precios", "id_empresa", "Empresas"), ("Precios", "fecha", "Calendario"), ("Macro", "fecha", "Calendario")]


def macro(con, hoy):
    meses, indice = {}, riesgo()["indice"]
    for s in series_bcrp():
        if s["corto"] in SERIES and not (datos := leer(con, s)).empty:
            limpia = sin_puntos_errados(datos)[0] if s["codigo"] == indice else datos
            for fin, promedio, _, _, completo in mensual(limpia, s["frecuencia"], hoy):
                if completo:
                    meses.setdefault(fin.isoformat(), {})[SERIES[s["corto"]]] = promedio
    return [(f, *[meses[f].get(c) for c in SERIES.values()]) for f in sorted(meses)]


def calendario(fechas):
    return [(d.date().isoformat(), d.year, f"T{d.quarter}", f"{d.year}T{d.quarter}", d.month, MESES[d.month - 1], f"{d.year}-{d.month:02d}")
            for d in pd.date_range(f"{min(fechas)[:4]}-01-01", f"{max(fechas)[:4]}-12-31")]


def tablas(con, hoy=None):
    filas = lambda sql: [tuple(f) for f in con.execute(sql)]
    t = {"Empresas": filas(EMPRESAS), "Lineas": [(c, n, LINEAS_BANCO[c], i, "SUBTOTAL" if c in UTILIDADES else "LINEA") for i, (c, n) in enumerate(((c, n) for c, n in LINEAS.items() if c not in ADICIONALES), 1)],
         "Resultados": filas(RESULTADOS.format(",".join(f"'{c}'" for c in ADICIONALES))),
         "Balance": filas(BALANCE.format(", ".join(f"max(CASE WHEN c.concepto='{c}' AND c.ventana='SALDO' THEN c.valor END)" for c in SALDOS))),
         "Precios": filas(PRECIOS), "Macro": macro(con, hoy or date.today())}
    if not t["Resultados"] or not t["Precios"]:
        raise RuntimeError("Todavía no hay resultados o precios procesados: ejecute --process")
    orden = {c: i for i, c in enumerate(LINEAS)}
    t["Resultados"].sort(key=lambda f: (f[0], f[1], orden[f[2]]))
    t["Calendario"] = calendario([f[0] for f in t["Macro"]] + [f[1] for n in ("Resultados", "Balance", "Precios") for f in t[n]])
    return {n: t[n] for n in COLUMNAS}


def proceso(con, t):
    n = lambda *tablas: sum(con.execute(f"SELECT count(*) FROM {x}").fetchone()[0] for x in tablas)
    filas = [("Empresas", "BVL, SMV y SUNAT", n("dim_empresa"), "Creé un código por empresa (EMP001) y junté nombre, sector, código en bolsa y monedas.", "Un solo filtro de empresa y sector para todos los gráficos"),
             ("Calendario", "Creada por mí", None, "Generé todos los días, de enero del primer año a diciembre del último, con su mes, trimestre y año.", "Unir datos diarios, mensuales y trimestrales"),
             ("Lineas", "Creada por mí", None, "Numeré las líneas del estado de resultados y marqué cuáles son subtotales.", "Ordenar las filas y no sumar dos veces"),
             ("Resultados", "SMV, informes trimestrales", n("fact_resultados"), "Uní cada empresa a líneas comunes, separé los acumulados en trimestres y calculé el budget con años anteriores. Quité EBITDA y depreciación: casi ninguna empresa la informa.", "Budget contra real"),
             ("Balance", "SMV, informes trimestrales", n("fact_balance"), "De todas las cuentas dejé los totales y los pasé a columnas. Agregué la utilidad de 12 meses y el ROE. Quité el informe anual: repite el cuarto trimestre.", "Liquidez, deuda y ROE"),
             ("Precios", "BVL, cotizaciones diarias", n("fact_precios"), "Quité los días sin precio de cierre, corregí por dividendos y cambios de acciones, pasé a soles y agregué el rendimiento diario y el monto negociado.", "Rendimiento y riesgo"),
             ("Macro", "BCRP, series estadísticas", n("fact_macro", "fact_tasas", "fact_tipo_cambio"), f"Elegí {len(SERIES)} de {n('dim_serie')} series, saqué el promedio de cada mes y puse una columna por serie.", "Contexto: dólar, tasas, inflación y metales")]
    return [(i, *f[:3], f[3], len(t[f[0]]), f[4]) for i, f in enumerate(filas, 1)]


def exportar(con, carpeta=None, hoy=None):
    t = tablas(con, hoy)
    pasos = [("paso", 7, "entero"), ("tabla_final", 14, None), ("fuente", 30, None), ("filas_extraidas", 16, "miles"), ("que_se_hizo", 95, None), ("filas_finales", 14, "miles"), ("para_que_sirve", 58, None)]
    llaves = {(a, c): f"Muchos a uno con {b}" for a, c, b in RELACIONES}
    diccionario = [(h, c, d, llaves.get((h, c))) for h, cols in COLUMNAS.items() for c, _, _, d in cols]
    hojas = [("Proceso", pasos, proceso(con, t)), *[(h, [c[:3] for c in cols], t[h]) for h, cols in COLUMNAS.items()],
             ("Diccionario", [("tabla", 14, None), ("columna", 24, None), ("que_es", 100, None), ("relacion", 32, None)], diccionario)]
    return excel.guardar(LIBRO, hojas, carpeta or excel.CARPETA, _formato)


def _formato(libro):
    from openpyxl.styles import Alignment, PatternFill
    for h in libro:
        for c in h[1]:
            c.fill = PatternFill("solid", fgColor="D04A02")
        h.sheet_properties.tabColor = "7F7F7F" if h.title in ("Proceso", "Diccionario") else "D04A02" if h.title in ("Resultados", "Balance", "Precios", "Macro") else "F7A873"
    for f in libro["Proceso"].iter_rows(min_row=2):
        for c in f:
            c.alignment = Alignment(wrap_text=True, vertical="top")
