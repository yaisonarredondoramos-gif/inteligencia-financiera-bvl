"""BVL_15_Companies.xlsx: muestra, criterios, cobertura, cotizaciones, estados e indicadores comparativos."""
import json
from statistics import median

from config import universo
from .corporativo import _comparacion
from .excel import guardar
from .mercado import METRICAS

ID, TICKER, FECHA = ("id_empresa", 11, None), ("ticker", 11, None), ("fecha", 12, "fecha")
CRITERIOS = {
    "frecuencia_12m_min": ("% de ruedas", "Mínimo de ruedas con negociación en los últimos 12 meses"),
    "frecuencia_historica_min": ("% de ruedas", "Mínimo de ruedas con negociación desde 2015 o desde el listado"),
    "anios_eeff_min": ("años", "Estados financieros anuales publicados en la SMV desde 2015"),
    "trimestres_eeff_min": ("trimestres", "Estados financieros trimestrales publicados en la SMV desde 2015"),
    "maximo_por_sector": ("empresas", "Tope por sector de la BVL"),
    "minimo_por_sector": ("empresas", "Mínimo por sector con empresas elegibles"),
    "tamano": ("empresas", "Tamaño de la muestra"),
}
BALANCE = {"activo_corriente", "activo_total", "cartera_judicial", "cartera_neta", "cartera_vencida", "cuentas_por_cobrar", "cuentas_por_pagar", "depositos", "deuda_corriente", "deuda_no_corriente",
           "efectivo", "inventarios", "pasivo_corriente", "pasivo_total", "patrimonio_controladora", "patrimonio_total", "por_cobrar_relacionadas"}
FLUJO = {"compra_activo_fijo", "compra_intangibles", "depreciacion", "dividendos_pagados", "flujo_financiacion", "flujo_inversion", "flujo_operacion"}
# Un valor mayor (o menor) es claramente mejor solo en estas medidas; las demás no llevan posición.
MAYOR_MEJOR, MENOR_MEJOR = {"retorno_anual", "sharpe", "sortino", "caida_maxima"}, {"volatilidad", "var_95", "var_99", "cvar_95", "cvar_99"}


def _estado(concepto):
    return "BALANCE" if concepto in BALANCE else "FLUJO DE EFECTIVO" if concepto in FLUJO else "RESULTADOS"


def _seleccion(con):
    """Empresas evaluadas al formar la muestra, con los datos de ese momento."""
    numero = lambda x: float(x) if x not in (None, "") else None
    parte = lambda x: int(x.split("/")[0]) if x else None
    for h in con.execute("SELECT * FROM historial_seleccion_empresas WHERE accion IN ('SELECCIONADA','NO SELECCIONADA') ORDER BY id"):
        d = json.loads(h["detalle_json"])
        yield (h["fecha"], h["ticker"], h["empresa"].strip(), d["sector_bvl"], h["accion"], h["motivo"] or None, d["cotiz_desde"] or None, d["cotiz_hasta"] or None,
               numero(d["dias_con_negociacion"]), numero(d["pct_dias_12m"]), numero(d["pct_dias_desde_2015_o_listado"]), numero(d["mediana_monto_diario_miles_PEN"]),
               *[parte(d[k]) for k in ("smv_anual_consol_EF/XBRL(de 11)", "smv_anual_indiv_EF/XBRL(de 11)", "smv_trim_consol_EF/XBRL(de 47)", "smv_trim_indiv_EF/XBRL(de 47)")])


def _resumen_cotizaciones(con):
    """Último año de cada acción, contado hacia atrás desde la última rueda de la bolsa."""
    corte = con.execute("SELECT max(fecha) FROM fact_precios WHERE hubo_negociacion=1").fetchone()[0]
    ruedas = [x[0] for x in con.execute("SELECT DISTINCT fecha FROM fact_precios WHERE hubo_negociacion=1 AND fecha > date(?, '-1 year')", (corte,))]
    for a in con.execute("SELECT a.* FROM dim_muestra_empresas m JOIN dim_activo_financiero a USING (id_activo) WHERE m.en_muestra=1 ORDER BY a.id_empresa").fetchall():
        filas = con.execute("""SELECT p.fecha, p.cierre, p.hubo_negociacion, v.monto_pen FROM fact_precios p LEFT JOIN fact_volumen v USING (id_activo, fecha)
                               WHERE p.id_activo=? AND p.fecha > date(?, '-1 year') ORDER BY p.fecha""", (a["id_activo"], corte)).fetchall()
        cierres = [f for f in filas if f["cierre"] is not None]
        negociadas = [f for f in filas if f["hubo_negociacion"]]
        montos = [f["monto_pen"] for f in negociadas if f["monto_pen"] is not None]
        valores = [f["cierre"] for f in cierres]
        yield (a["id_empresa"], a["ticker"], a["moneda"], cierres[-1]["fecha"] if cierres else None, valores[-1] if cierres else None, min(valores, default=None), max(valores, default=None),
               len(ruedas), len(negociadas) / len(ruedas), len(cierres) / len(ruedas), median(montos) if montos else None, sum(montos) if montos else None)


def _bursatiles(con):
    """Medidas de mercado a cada fin de año y a la última fecha, comparadas dentro de la muestra."""
    fechas = [x[0] for x in con.execute("SELECT max(fecha) FROM fact_riesgo GROUP BY substr(fecha,1,4)")]
    grupos = {}
    for r in con.execute(f"""SELECT a.id_empresa, a.ticker, r.* FROM fact_riesgo r JOIN dim_activo_financiero a USING (id_activo) JOIN dim_muestra_empresas m USING (id_activo)
                             WHERE m.en_muestra=1 AND r.fecha IN ({','.join('?' * len(fechas))}) ORDER BY r.fecha, r.metrica, r.ventana, a.id_empresa""", fechas):
        grupos.setdefault((r["fecha"], r["metrica"], r["ventana"]), []).append(r)
    for (fecha, metrica, ventana), g in grupos.items():
        todos = [x["valor"] for x in g if x["valor"] is not None]
        for r in g:
            v, posicion = r["valor"], None
            if v is not None and metrica in MAYOR_MEJOR:
                posicion = 1 + sum(x > v for x in todos)
            elif v is not None and metrica in MENOR_MEJOR:
                posicion = 1 + sum(x < v for x in todos)
            yield (r["id_empresa"], r["ticker"], fecha, metrica, ventana, v, r["motivo_nulo"], median(todos) if todos else None, len(todos), posicion)


def exportar(con):
    if not con.execute("SELECT 1 FROM fact_precios LIMIT 1").fetchone():
        raise RuntimeError("Todavía no hay cotizaciones: ejecute --update all")
    if not con.execute("SELECT 1 FROM fact_cuentas_clave LIMIT 1").fetchone() or not con.execute("SELECT 1 FROM fact_riesgo LIMIT 1").fetchone():
        raise RuntimeError("Faltan los resultados de los motores: ejecute --process")
    ticker = dict(con.execute("SELECT id_empresa, ticker FROM dim_activo_financiero JOIN dim_muestra_empresas USING (id_empresa, id_activo)").fetchall())
    cfg = universo()
    hojas = [
        ("Empresas", [ID, TICKER, ("empresa", 24, None), ("razon_social", 50, None), ("ruc", 13, None), ("sector", 22, None), ("actividad_sunat", 58, None), ("isin", 15, None), ("tipo_accion", 13, None),
                      ("moneda_cotizacion", 18, None), ("moneda_eeff", 12, None), ("base_principal", 15, None), ("plan_cuentas", 13, None), ("indice_sp_peru", 15, None), ("indice_msci_nuam", 17, None),
                      ("fecha_incorporacion", 18, "fecha"), ("fecha_capitalizacion", 19, "fecha"), ("acciones_clase", 17, "miles"), ("capitalizacion_clase", 20, "miles"), ("moneda_capitalizacion", 20, None)],
         con.execute("""SELECT e.id_empresa, a.ticker, e.nombre_comercial, e.razon_social, e.ruc, s.nombre, e.ciiu_rev4, a.isin, a.tipo_accion, a.moneda, e.moneda_eeff, e.base_principal, e.plan_cuentas,
            m.indice_sp_peru, m.indice_msci_nuam, m.fecha_incorporacion, c.fecha, c.acciones, c.capitalizacion, c.moneda
            FROM dim_muestra_empresas m JOIN dim_empresa e USING (id_empresa) JOIN dim_sector s USING (id_sector) JOIN dim_activo_financiero a ON a.id_activo=m.id_activo
            LEFT JOIN fact_capitalizacion c ON c.id_activo=a.id_activo AND c.fecha=(SELECT max(fecha) FROM fact_capitalizacion x WHERE x.id_activo=a.id_activo)
            WHERE m.en_muestra=1 ORDER BY 1""")),
        ("Seleccion", [("fecha_evaluacion", 16, "fecha"), TICKER, ("empresa", 55, None), ("sector", 22, None), ("resultado", 17, None), ("motivo", 55, None), ("cotiza_desde", 13, "fecha"),
                       ("cotiza_hasta", 13, "fecha"), ("ruedas_negociadas", 17, "entero"), ("pct_ruedas_12m", 15, "decimal"), ("pct_ruedas_historico", 19, "decimal"),
                       ("mediana_monto_miles_pen", 23, "decimal"), *[(c, 23, "entero") for c in ("anuales_consolidados", "anuales_individuales", "trimestres_consolidados", "trimestres_individuales")]],
         _seleccion(con)),
        ("Criterios", [("criterio", 26, None), ("valor", 10, "decimal"), ("unidad", 14, None), ("definicion", 75, None), ("version_muestra", 16, None)],
         [(k, v, *CRITERIOS[k], cfg["version"]) for k, v in cfg["reglas"].items()]),
        ("Cambios_Muestra", [("fecha", 12, "fecha"), TICKER, ("empresa", 55, None), ("accion", 18, None), ("motivo", 45, None)],
         con.execute("SELECT fecha, ticker, empresa, accion, motivo FROM historial_seleccion_empresas WHERE accion NOT IN ('SELECCIONADA','NO SELECCIONADA') ORDER BY id")),
        ("Revision_Muestra", [("fecha_revision", 15, "fecha"), TICKER, ("empresa", 55, None), ("sector", 24, None), ("en_muestra", 12, "entero"), ("propuesta", 15, None), ("cumplimiento", 15, None), ("motivo", 75, None),
                              ("situacion", 28, None), ("ultima_negociacion", 18, "fecha"), ("pct_ruedas_12m", 15, "decimal"), ("pct_ruedas_historico", 19, "decimal"), ("mediana_monto_miles_pen", 23, "decimal"),
                              ("capitalizacion", 18, "miles"), ("moneda_capitalizacion", 21, None), ("base", 13, None), ("anuales", 9, "entero"), ("trimestres", 11, "entero"), ("indice_sp_peru", 15, None)],
         con.execute("""SELECT fecha, ticker, empresa, sector, en_muestra, propuesta, estado, motivo, situacion, ultima_negociacion, pct_12m, pct_historico, mediana_miles_pen, capitalizacion, moneda_capitalizacion,
                        base, anuales, trimestres, indice FROM revision_muestra ORDER BY fecha DESC, rowid""")),
        ("Cobertura", [ID, TICKER, ("tipo_informacion", 20, None), ("desde", 12, None), ("hasta", 12, None), ("registros", 11, "entero"), ("faltantes", 30, None), ("estado", 13, None)],
         [(c["id_empresa"], ticker[c["id_empresa"]], c["tipo_informacion"], c["desde"][:10] if c["desde"] else None, c["hasta"][:10] if c["hasta"] else None, c["registros"], c["faltantes"], c["estado"])
          for c in con.execute("SELECT c.* FROM cobertura_historica_empresas c JOIN dim_muestra_empresas m USING (id_empresa) WHERE m.en_muestra=1 ORDER BY 1, 2")]),
        ("Resumen_Cotizaciones", [ID, TICKER, ("moneda", 9, None), ("fecha_ultimo_cierre", 19, "fecha"), ("ultimo_cierre", 14, "decimal"), ("cierre_minimo_12m", 18, "decimal"), ("cierre_maximo_12m", 18, "decimal"),
                                  ("ruedas_12m", 12, "entero"), ("frecuencia_negociacion", 22, "decimal"), ("frecuencia_cierre", 18, "decimal"), ("mediana_monto_diario_pen", 25, "miles"), ("monto_12m_pen", 18, "miles")],
         _resumen_cotizaciones(con)),
        ("Cotizaciones", [ID, TICKER, FECHA, ("cierre", 12, "decimal"), ("moneda", 9, None), ("cierre_ajustado_pen", 19, "decimal"), ("cantidad", 15, "miles"), ("monto_pen", 16, "miles"),
                          ("hubo_negociacion", 16, "entero"), ("estado_validacion", 16, None)],
         con.execute("""SELECT a.id_empresa, a.ticker, p.fecha, p.cierre, p.moneda, j.cierre_ajustado_pen, v.cantidad, v.monto_pen, p.hubo_negociacion, p.estado_validacion
            FROM fact_precios p JOIN dim_activo_financiero a USING (id_activo) JOIN dim_muestra_empresas m USING (id_activo) LEFT JOIN fact_precios_ajustados j USING (id_activo, fecha)
            LEFT JOIN fact_volumen v USING (id_activo, fecha) WHERE m.en_muestra=1 ORDER BY 1, 3""")),
        ("Estados_Financieros", [ID, TICKER, ("id_periodo", 11, None), ("fecha_fin", 12, "fecha"), ("frecuencia", 12, None), ("base", 13, None), ("estado_financiero", 18, None), ("concepto", 26, None),
                                 ("ventana", 10, None), ("valor_miles", 16, "miles"), ("moneda", 9, None), ("valor_miles_pen", 16, "miles"), ("tipo_cambio", 12, "decimal"), ("estado_validacion", 16, None)],
         [(c["id_empresa"], ticker[c["id_empresa"]], c["id_periodo"], c["fecha_fin"], c["tipo"], c["base"], _estado(c["concepto"]), c["concepto"], c["ventana"], c["valor"], c["moneda"], c["valor_pen"],
           c["tipo_cambio"], c["estado_validacion"])
          for c in con.execute("SELECT c.*, p.fecha_fin, p.tipo FROM fact_cuentas_clave c JOIN dim_periodo p USING (id_periodo) JOIN dim_muestra_empresas m USING (id_empresa) WHERE m.en_muestra=1 ORDER BY 1, 2, 4")]),
        ("Indicadores_Contables", [ID, TICKER, ("id_periodo", 11, None), ("id_indicador", 26, None), ("valor", 14, "decimal"), ("mediana_sector", 15, "decimal"), ("empresas_sector", 15, "entero"),
                                   ("mediana_muestra", 16, "decimal"), ("empresas_muestra", 16, "entero"), ("posicion", 9, "entero")],
         [(x[0], ticker[x[0]], x[1], x[2], x[4], x[5], x[7], x[8], x[10], x[11]) for x in _comparacion(con)]),
        ("Indicadores_Bursatiles", [ID, TICKER, FECHA, ("metrica", 20, None), ("ventana", 10, None), ("valor", 14, "decimal"), ("motivo_vacio", 50, None), ("mediana_muestra", 16, "decimal"),
                                    ("empresas_muestra", 16, "entero"), ("posicion", 9, "entero")], _bursatiles(con)),
        ("Definiciones", [("id_indicador", 26, None), ("ambito", 11, None), ("nombre", 40, None), ("unidad", 13, None), ("definicion", 110, None)],
         [*[(i["id_indicador"], "CONTABLE", i["nombre"], i["unidad"], i["formula"]) for i in con.execute("SELECT * FROM dim_indicador WHERE motor='CORPORATIVO' AND unidad<>'MILES' ORDER BY 1")],
          *[(m, "BURSATIL", m, u, d) for m, d, u in METRICAS]]),
    ]
    return guardar("BVL_15_Companies.xlsx", hojas)
