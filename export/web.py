"""docs/index.html: página pública con resultados calculados. Un solo archivo, sin servidor; GitHub Pages la publica tal cual.

Son los dos tableros sin el nivel crediticio estimado. No incluye la base, los precios diarios ni los documentos originales."""
from datetime import date

from config import RAIZ

DESTINO = RAIZ / "docs"
INICIO = "Cementos Pacasmayo"          # empresa que se ve al abrir la página
MACRO = [("PN01273PM", "fact_macro", "Inflación, 12 meses", "%"), ("PD12301MD", "fact_tasas", "Tasa de referencia BCRP", "%"), ("PD04638PD", "fact_tipo_cambio", "Dólar, venta", "S/"),
         ("PN01728AM", "fact_macro", "PBI, variación anual", "%"), ("PD04701XD", "fact_macro", "Cobre", "cUS$/lb")]
RATIOS = {"GENERAL": {"roe": "roe", "margen_neto": "margen_neto", "crecimiento_ventas": "crecimiento_ventas"}, "FINANCIERO": {"fin_roe": "roe", "fin_margen_neto": "margen_neto"}}
RIESGO = {("retorno_anual", "156S"): "retorno", ("volatilidad", "252R"): "volatilidad", ("beta", "104S"): "beta", ("var_95", "756R"): "var95", ("caida_maxima", "156S"): "caida"}
ESCENARIOS = {"MERCADO_INICIO_PANDEMIA_2020": "Como el inicio de la pandemia (2020)", "MERCADO_ABRIL_AGOSTO_2021": "Como abril-agosto de 2021", "MERCADO_CAIDA_BOLSA_20": "La bolsa cae 20 %",
              "MERCADO_CAIDA_COBRE_20": "El cobre cae 20 %", "MERCADO_ALZA_DOLAR_10": "El dólar sube 10 %"}


def _redondo(v, n=4):
    return None if v is None else round(v, n)


def _empresa(con, e, corte):
    ratios = RATIOS[e["plan_cuentas"]]
    periodo = con.execute("SELECT max(id_periodo) FROM fact_ratios_financieros WHERE id_empresa=? AND base=? AND id_periodo LIKE '%T%'", (e["id_empresa"], e["base_principal"])).fetchone()[0]
    d = dict(ticker=e["ticker"], nombre=e["nombre_comercial"], sector=e["sector"], moneda=e["moneda_eeff"], periodo=periodo, financiera=e["plan_cuentas"] == "FINANCIERO")
    for r in con.execute("SELECT id_indicador, valor FROM fact_ratios_financieros WHERE id_empresa=? AND base=? AND id_periodo=?", (e["id_empresa"], e["base_principal"], periodo)):
        if r["id_indicador"] in ratios:
            d[ratios[r["id_indicador"]]] = _redondo(r["valor"])
    for r in con.execute("SELECT metrica, ventana, valor FROM fact_riesgo WHERE id_activo=? AND fecha=?", (e["id_activo"], corte)):
        if (r["metrica"], r["ventana"]) in RIESGO:
            d[RIESGO[r["metrica"], r["ventana"]]] = _redondo(r["valor"])
    semanas = {}
    for f, v in con.execute("SELECT fecha, cierre_ajustado_pen FROM fact_precios_ajustados WHERE id_activo=? AND cierre_ajustado_pen > 0 ORDER BY fecha", (e["id_activo"],)):
        semanas[date.fromisoformat(f).isocalendar()[:2]] = (f, v)
    puntos = list(semanas.values())
    d["indice"] = [[f, round(100 * v / puntos[0][1], 1)] for f, v in puntos]
    d["ventas"] = [[int(p[:4]), round(v / 1000, 1)] for p, v in con.execute(
        "SELECT id_periodo, valor FROM fact_cuentas_clave WHERE id_empresa=? AND base=? AND concepto='ventas' AND ventana='12 MESES' AND id_periodo LIKE '%A' AND valor IS NOT NULL ORDER BY 1", (e["id_empresa"], e["base_principal"]))]
    d["proyeccion"] = [[int(f[:4]), *[round(x / 1000, 1) for x in v]] for f, *v in con.execute(
        """SELECT fecha_objetivo, valor, limite_inferior, limite_superior FROM fact_forecast f WHERE objetivo=? AND limite_inferior IS NOT NULL
           AND fecha_corte=(SELECT max(fecha_corte) FROM fact_forecast WHERE objetivo=f.objetivo) ORDER BY 1""", (f"{e['id_empresa']}|ventas|ANUAL",))]
    return d


def datos(con):
    corte = con.execute("SELECT max(fecha) FROM fact_riesgo").fetchone()[0]
    if corte is None:
        raise RuntimeError("Faltan los resultados de los motores: ejecute --process")
    empresas = con.execute("""SELECT e.*, a.id_activo, a.ticker, s.nombre sector FROM dim_muestra_empresas m JOIN dim_empresa e USING (id_empresa) JOIN dim_activo_financiero a ON a.id_activo=m.id_activo
                              JOIN dim_sector s USING (id_sector) WHERE m.en_muestra=1 ORDER BY e.nombre_comercial""").fetchall()
    macro = []
    for serie, tabla, nombre, unidad in MACRO:
        x = con.execute(f"SELECT fecha, valor FROM {tabla} WHERE id_serie=? AND valor IS NOT NULL ORDER BY fecha DESC LIMIT 1", (serie,)).fetchone()
        if x:
            macro.append(dict(nombre=nombre, unidad=unidad, fecha=x["fecha"], valor=round(x["valor"], 3)))
    escenarios = [dict(nombre=n, valor=_redondo(x[0])) for i, n in ESCENARIOS.items() if (x := con.execute("SELECT valor FROM fact_escenarios WHERE id_escenario=? AND objetivo='PORTAFOLIO|IGUAL_PESO'", (i,)).fetchone())]
    return dict(corte=corte, macro=macro, escenarios=escenarios, empresas=[_empresa(con, e, corte) for e in empresas])


def exportar(con):
    """Los dos tableros, sin el nivel crediticio estimado: ese dato queda solo en los archivos de esta PC."""
    from engines.budget import motor
    from .presupuesto import tablero
    entidades = motor.entidades(con)
    if not entidades:
        raise RuntimeError("Falta el presupuesto de referencia: ejecute --budget")
    d = datos(con)
    for x in d["empresas"]:
        x.pop("proyeccion")
    ruta = tablero(entidades, DESTINO / "index.html", ind=d, inicio=INICIO)
    (DESTINO / ".nojekyll").touch()
    return ruta
