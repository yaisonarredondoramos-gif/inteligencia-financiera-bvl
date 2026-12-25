"""Investment_Market_Risk.xlsx: lee la base ya calculada, no calcula riesgo."""
import json

from .excel import guardar
from .modelos import mercado as hojas_modelos

ID, TICKER, FECHA = ("id_activo", 10, "entero"), ("ticker", 11, None), ("fecha", 12, "fecha")
METRICAS = [
    ("volatilidad", "Volatilidad anualizada de rendimientos diarios en soles; cada rendimiento se pondera por las ruedas que abarca", "FRACCION"),
    ("frecuencia_cierre", "Parte de las ruedas con precio de cierre", "FRACCION"),
    ("beta", "Pendiente del exceso de rendimiento semanal frente al del Índice General BVL", "VECES"),
    ("alfa_anual", "Constante de esa regresión x 52", "FRACCION"),
    ("beta_r2", "R2 de esa regresión: parte del movimiento explicada por el mercado", "FRACCION"),
    ("beta_error", "Error estándar de la beta", "VECES"),
    ("var_95", "Pérdida de un día que se superaría 5 de cada 100 días (histórico)", "FRACCION"),
    ("var_99", "Pérdida de un día que se superaría 1 de cada 100 días (histórico)", "FRACCION"),
    ("cvar_95", "Pérdida media de los días en que se supera el VaR 95", "FRACCION"),
    ("cvar_99", "Pérdida media de los días en que se supera el VaR 99", "FRACCION"),
    ("retorno_anual", "Rendimiento total anualizado, con dividendos, en soles", "FRACCION"),
    ("sharpe", "Exceso de rendimiento semanal medio / desviación estándar, anualizado", "VECES"),
    ("sortino", "Exceso de rendimiento semanal medio / desviación de las pérdidas, anualizado", "VECES"),
    ("caida_maxima", "Mayor caída desde un máximo previo", "FRACCION"),
]
RIESGO = """SELECT a.id_activo, a.ticker, r.fecha, r.metrica, r.ventana, r.valor, r.motivo_nulo, r.observaciones, r.naturaleza_dato
            FROM fact_riesgo r JOIN dim_activo_financiero a USING (id_activo) WHERE r.metrica {} 'volatilidad' ORDER BY 1, 3, 4, 5"""


def _modelos(con, tipo):
    return con.execute("SELECT * FROM fact_modelos WHERE tipo=? ORDER BY objetivo", (tipo,)).fetchall()


def _sensibilidad(con):
    for m in _modelos(con, "REGRESION_MULTIPLE"):
        comun = (m["objetivo"], m["periodo_desde"], m["periodo_hasta"], m["frecuencia"], m["observaciones"], m["estado"], m["motivo"])
        if not m["resultados_json"]:
            yield (*comun, *[None] * 9)
            continue
        r, cambios = json.loads(m["resultados_json"]), json.loads(m["transformaciones"])
        for c in r["coeficientes"]:
            yield (*comun, c["variable"], cambios.get(c["variable"]), c["coeficiente"], c["error"], c["t"], c["p_valor"], c["vif"], r["r2"], r["r2_ajustado"])


def _prueba_var(con):
    for m in _modelos(con, "BACKTEST_VAR"):
        r = json.loads(m["resultados_json"]) if m["resultados_json"] else {None: {}}
        for nivel, x in r.items():
            p = x.get("p_kupiec")
            yield (m["objetivo"], m["periodo_desde"], m["periodo_hasta"], m["estado"], m["motivo"], int(nivel) if nivel else None, x.get("dias"), x.get("excepciones"),
                   x.get("esperadas"), x.get("frecuencia"), p, None if p is None else "ADECUADO" if p >= 0.05 else "SUBESTIMA" if x["excepciones"] > x["esperadas"] else "SOBRESTIMA")


def exportar(con):
    if not con.execute("SELECT 1 FROM fact_riesgo LIMIT 1").fetchone():
        raise RuntimeError("Todavía no hay medidas de riesgo calculadas: ejecute --process")
    riesgo = [ID, TICKER, FECHA, ("metrica", 20, None), ("ventana", 10, None), ("valor", 14, "decimal"), ("motivo_vacio", 50, None), ("observaciones", 14, "entero"), ("naturaleza_dato", 15, None)]
    hojas = [
        ("Activos", [ID, TICKER, ("isin", 15, None), ("id_empresa", 11, None), ("empresa", 24, None), ("sector", 24, None), ("tipo_accion", 14, None), ("moneda", 9, None),
                     ("fecha_capitalizacion", 19, "fecha"), ("acciones", 18, "miles"), ("capitalizacion", 20, "miles"), ("moneda_capitalizacion", 20, None)],
         con.execute("""SELECT a.id_activo, a.ticker, a.isin, e.id_empresa, e.nombre_comercial, s.nombre, a.tipo_accion, a.moneda, c.fecha, c.acciones, c.capitalizacion, c.moneda
            FROM dim_muestra_empresas m JOIN dim_activo_financiero a USING (id_activo) JOIN dim_empresa e ON e.id_empresa=a.id_empresa JOIN dim_sector s USING (id_sector)
            LEFT JOIN fact_capitalizacion c ON c.id_activo=a.id_activo AND c.fecha=(SELECT max(fecha) FROM fact_capitalizacion x WHERE x.id_activo=a.id_activo)
            WHERE m.en_muestra=1 ORDER BY e.id_empresa""")),
        ("Metricas", [("metrica", 20, None), ("definicion", 100, None), ("unidad", 12, None)], METRICAS),
        ("Precios", [ID, TICKER, FECHA, *[(c, 12, "decimal") for c in ("apertura", "maximo", "minimo", "cierre", "promedio")], ("moneda", 9, None), ("factor_ajuste", 13, "decimal"),
                     ("cierre_ajustado", 15, "decimal"), ("tipo_cambio", 12, "decimal"), ("cierre_ajustado_pen", 19, "decimal"), ("cantidad", 15, "miles"), ("monto_pen", 16, "miles"),
                     ("hubo_negociacion", 16, "entero"), ("estado_validacion", 16, None)],
         con.execute("""SELECT p.id_activo, a.ticker, p.fecha, p.apertura, p.maximo, p.minimo, p.cierre, p.promedio, p.moneda, j.factor, j.cierre_ajustado, j.tipo_cambio, j.cierre_ajustado_pen,
            v.cantidad, v.monto_pen, p.hubo_negociacion, p.estado_validacion FROM fact_precios p JOIN dim_activo_financiero a USING (id_activo)
            LEFT JOIN fact_precios_ajustados j ON j.id_activo=p.id_activo AND j.fecha=p.fecha LEFT JOIN fact_volumen v ON v.id_activo=p.id_activo AND v.fecha=p.fecha ORDER BY 1, 3""")),
        ("Rendimientos", [ID, TICKER, FECHA, ("frecuencia", 12, None), ("tipo", 14, None), ("valor", 14, "decimal"), ("ruedas_sin_cierre", 17, "entero")],
         con.execute("SELECT r.id_activo, a.ticker, r.fecha, r.frecuencia, r.tipo, r.valor, r.dias_sin_negociar FROM fact_rendimientos r JOIN dim_activo_financiero a USING (id_activo) ORDER BY 1, 4, 5, 3")),
        ("Volatilidad", riesgo, con.execute(RIESGO.format("="))),
        ("Riesgo", riesgo, con.execute(RIESGO.format("<>"))),
        ("Correlaciones", [("variable_a", 12, None), ("variable_b", 12, None), FECHA, ("ventana", 10, None), ("metodo", 13, None), ("frecuencia", 12, None), ("valor", 14, "decimal"),
                           ("p_valor", 12, "decimal"), ("observaciones", 14, "entero")],
         con.execute("SELECT variable_a, variable_b, fecha, ventana, metodo, frecuencia, valor, p_valor, observaciones FROM fact_correlaciones ORDER BY 3, 5, 1, 2")),
        ("Portafolios", [("id_portafolio", 18, None), FECHA, ID, TICKER, ("peso", 12, "decimal")],
         con.execute("SELECT p.id_portafolio, p.fecha, p.id_activo, a.ticker, p.peso FROM fact_portafolio_pesos p JOIN dim_activo_financiero a USING (id_activo) ORDER BY 1, 5 DESC")),
        ("Portafolios_Metricas", [("id_portafolio", 18, None), ("tipo", 13, None), ("metrica", 20, None), ("valor", 14, "decimal"), ("periodo_desde", 14, "fecha"), ("periodo_hasta", 14, "fecha")],
         con.execute("SELECT * FROM fact_portafolio_metricas ORDER BY 2, 1, 3")),
        ("Backtest", [("id_portafolio", 18, None), FECHA, ("retorno", 14, "decimal"), ("valor", 14, "decimal"), ("rotacion", 12, "decimal")],
         con.execute("SELECT * FROM fact_portafolio_serie ORDER BY 1, 2")),
        ("Frontera", [("punto", 8, "entero"), ("retorno", 14, "decimal"), ("volatilidad", 14, "decimal"), ("sharpe", 12, "decimal")], con.execute("SELECT * FROM fact_frontera ORDER BY 1")),
        ("Sensibilidad", [TICKER, ("periodo_desde", 14, "fecha"), ("periodo_hasta", 14, "fecha"), ("frecuencia", 12, None), ("observaciones", 14, "entero"), ("estado", 14, None), ("motivo", 40, None),
                          ("variable", 16, None), ("transformacion", 30, None), *[(c, 13, "decimal") for c in ("coeficiente", "error", "t", "p_valor", "vif", "r2", "r2_ajustado")]], _sensibilidad(con)),
        ("Prueba_VaR", [TICKER, ("periodo_desde", 14, "fecha"), ("periodo_hasta", 14, "fecha"), ("estado", 14, None), ("motivo", 40, None), ("nivel", 8, "entero"), ("dias", 8, "entero"),
                        ("excepciones", 12, "entero"), ("esperadas", 11, "decimal"), ("frecuencia", 12, "decimal"), ("p_kupiec", 12, "decimal"), ("resultado", 13, None)], _prueba_var(con)),
        ("Dividendos", [ID, TICKER, ("tipo", 7, None), ("valor", 14, "decimal"), ("unidad", 22, None), ("moneda", 9, None), ("fecha_acuerdo", 14, "fecha"), ("fecha_corte", 12, "fecha"),
                        ("fecha_registro", 14, "fecha"), ("fecha_entrega", 14, "fecha")],
         con.execute("SELECT d.id_activo, a.ticker, d.tipo, d.valor, d.unidad, d.moneda, d.fecha_acuerdo, d.fecha_corte, d.fecha_registro, d.fecha_entrega FROM fact_dividendos d JOIN dim_activo_financiero a USING (id_activo) ORDER BY 1, 8")),
        ("Eventos", [("id_empresa", 11, None), ("fecha_publicacion", 17, "fecha"), ("asunto", 60, None), ("observacion", 80, None), ("documentos", 60, None)],
         con.execute("SELECT id_empresa, fecha_publicacion, asunto, substr(observacion,1,500), documentos FROM fact_eventos_corporativos ORDER BY 1, 2")),
        *hojas_modelos(con),
    ]
    return guardar("Investment_Market_Risk.xlsx", hojas)
