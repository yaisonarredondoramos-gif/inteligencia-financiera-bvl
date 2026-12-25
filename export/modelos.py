"""Hojas de modelos y proyecciones que se agregan a los otros libros. Solo se exporta el corte más reciente de cada modelo."""
import json

VIGENTE = "fecha_corte = (SELECT max(x.fecha_corte) FROM fact_modelos x WHERE x.id_modelo = m.id_modelo)"
CORTE, TICKER = ("fecha_corte", 12, "fecha"), ("ticker", 11, None)
D = lambda *n: [(c, max(12, len(c) + 1), "decimal") for c in n]
ESTADO = [("estado", 14, None), ("motivo", 70, None)]


def _vigentes(con, *tipos):
    for m in con.execute(f"SELECT * FROM fact_modelos m WHERE tipo IN ({','.join('?' * len(tipos))}) AND {VIGENTE} ORDER BY tipo, id_modelo", tipos).fetchall():
        yield m, json.loads(m["resultados_json"]) if m["resultados_json"] else {}


def _proyecciones(con, tipo):
    for m, r in _vigentes(con, tipo):
        for f in con.execute("SELECT * FROM fact_forecast WHERE id_modelo=? AND version=? AND fecha_corte=? ORDER BY objetivo, fecha_objetivo", (m["id_modelo"], m["version"], m["fecha_corte"])):
            yield f, r


def registro(con, *tipos):
    columnas = [("id_modelo", 36, None), ("tipo", 20, None), ("objetivo", 40, None), CORTE, ("frecuencia", 12, None), ("rezagos", 9, None), ("transformaciones", 60, None), ("periodo_desde", 14, "fecha"),
                ("periodo_hasta", 14, "fecha"), ("observaciones", 14, "entero"), *ESTADO]
    return "Modelos", columnas, [(m["id_modelo"], m["tipo"], m["objetivo"], m["fecha_corte"], m["frecuencia"], m["rezagos"], m["transformaciones"], m["periodo_desde"], m["periodo_hasta"],
                                  m["observaciones"], m["estado"], m["motivo"]) for m, _ in _vigentes(con, *tipos)]


def granger(con, frecuencia):
    columnas = [("anticipa", 18, None), ("anticipado", 16, None), CORTE, ("rezagos", 9, "entero"), ("observaciones", 14, "entero"), *D("estadistico_f", "p_valor", "p_ajustado", "suma_coeficientes"),
                ("significativo", 13, "entero"), *ESTADO]
    return "Granger", columnas, [(*m["objetivo"].split(" -> "), m["fecha_corte"], r.get("rezagos"), r.get("observaciones"), r.get("estadistico"), r.get("p_valor"), r.get("p_ajustado"), r.get("suma_coeficientes"),
                                  int(r["significativo"]) if r else None, m["estado"], m["motivo"]) for m, r in _vigentes(con, "GRANGER") if m["frecuencia"] == frecuencia]


def corporativo(con):
    evaluacion = [("modelo", 28, None), ("supera_referencia", 17, "entero"), *D("error_relativo", "cobertura_prueba"), CORTE]
    calidad = lambda f, r: (r["modelo"], int(r["supera_referencia"]), r["errores_relativos"][r["modelo"]][1], r["cobertura_prueba"], f["fecha_corte"])
    proyecciones = []
    for f, r in _proyecciones(con, "PROYECCION_EMPRESA"):
        empresa, concepto, periodo = f["objetivo"].split("|")
        proyecciones.append((empresa, concepto, periodo, f["fecha_objetivo"], f["valor"], f["limite_inferior"], f["limite_superior"], r["unidad"][-3:], *calidad(f, r)))
    escenarios = []
    for e in con.execute("SELECT * FROM fact_escenarios WHERE id_escenario LIKE 'EMPRESA_%' ORDER BY objetivo, id_escenario"):
        s, (empresa, concepto) = json.loads(e["supuestos_json"]), e["objetivo"].split("|")
        escenarios.append((empresa, e["id_escenario"][8:], concepto, e["fecha_objetivo"], e["valor"], s["valor_base"], e["valor"] / s["valor_base"] - 1 if s["valor_base"] > 0 else None, s["unidad"][-3:], s["grupo"],
                           "; ".join(f"{k} {v:+.3f}" for k, v in s["desvio_frente_a_lo_normal"].items())))
    sensibilidad = [(*m["objetivo"].split("|"), c["variable"], c["coeficiente"], c["error"], c["p_valor"], r["p_conjunta"], r["r2_dentro"], r["observaciones"], len(r["empresas"]), m["periodo_desde"], m["periodo_hasta"],
                     m["estado"], m["motivo"]) for m, r in _vigentes(con, "PANEL") for c in r.get("coeficientes", [])]
    return [
        ("Proyecciones", [("id_empresa", 11, None), ("concepto", 20, None), ("periodo", 12, None), ("fecha_fin", 12, "fecha"), ("valor_miles", 16, "miles"), ("limite_inferior", 16, "miles"), ("limite_superior", 16, "miles"),
                          ("moneda", 9, None), *evaluacion], proyecciones),
        ("Escenarios", [("id_empresa", 11, None), ("escenario", 12, None), ("concepto", 20, None), ("fecha_fin", 12, "fecha"), ("valor_miles", 16, "miles"), ("valor_base_miles", 17, "miles"), ("cambio", 12, "decimal"),
                        ("moneda", 9, None), ("grupo", 17, None), ("supuestos", 70, None)], escenarios),
        ("Sensibilidad_Macro", [("grupo", 17, None), ("resultado", 18, None), ("variable", 20, None), *D("coeficiente", "error", "p_valor", "p_conjunta", "r2_dentro"), ("observaciones", 14, "entero"),
                                ("empresas", 10, "entero"), ("periodo_desde", 14, "fecha"), ("periodo_hasta", 14, "fecha"), *ESTADO], sensibilidad),
        registro(con, "PROYECCION_EMPRESA", "PANEL"),
    ]


def mercado(con):
    campos = ("alfa", "beta", "grados_libertad", "persistencia", "vida_media_ruedas", "p_arch_lm", "p_ljung_box", "volatilidad_actual", "volatilidad_proyectada", "volatilidad_largo_plazo")
    garch = [(m["objetivo"], m["fecha_corte"], m["observaciones"], *[r.get(c) for c in campos], *[r.get("qlike", {}).get(c) for c in ("GARCH", "MEDIA_MOVIL_63", "EWMA")], r.get("mejor_metodo"), m["estado"], m["motivo"])
             for m, r in _vigentes(con, "GARCH")]
    escenarios = []
    for e in con.execute("SELECT * FROM fact_escenarios WHERE id_escenario LIKE 'MERCADO_%' ORDER BY id_escenario, objetivo"):
        s, portafolio = json.loads(e["supuestos_json"]), e["objetivo"].startswith("PORTAFOLIO|")
        escenarios.append((e["id_escenario"][8:], "PORTAFOLIO" if portafolio else "ACCION", e["objetivo"].split("|")[-1], e["fecha_objetivo"], e["valor"], s["solo_coeficientes_significativos"],
                           *(s["periodo"] or (None, None)), *s["choque"].values()))
    return [
        ("Volatilidad_GARCH", [TICKER, CORTE, ("observaciones", 14, "entero"), *D(*campos, "qlike_garch", "qlike_media_movil", "qlike_ewma"), ("mejor_metodo", 16, None), *ESTADO], garch),
        ("Escenarios_Mercado", [("escenario", 24, None), ("tipo", 12, None), ("id", 18, None), CORTE, *D("impacto", "impacto_solo_significativos"), ("periodo_desde", 14, "fecha"), ("periodo_hasta", 14, "fecha"),
                                *D("choque_mercado", "choque_tipo_cambio", "choque_cobre", "choque_oro", "choque_tasa_eeuu_10a")], escenarios),
        granger(con, "SEMANAL"),
        registro(con, "GARCH", "GRANGER", "REGRESION_MULTIPLE", "BACKTEST_VAR"),
    ]


def macro(con):
    proyecciones = [(f["objetivo"].split("|")[1], f["fecha_objetivo"], f["valor"], f["limite_inferior"], f["limite_superior"], r["unidad"], r["modelo"], int(r["supera_referencia"]),
                     r["errores_relativos"][r["modelo"]][1], r["cobertura_prueba"], f["fecha_corte"]) for f, r in _proyecciones(con, "PROYECCION_MACRO")]
    estacionariedad = [(serie, p["diferencias"], p["p_adf"], p["p_kpss"], int(p["estacionaria"])) for _, r in _vigentes(con, "VAR") for serie, pasos in r["estacionariedad"].items() for p in pasos]
    johansen = [(m["objetivo"], p["rango_nulo"], p["traza"], p["critico_95"], int(p["traza"] > p["critico_95"])) for m, r in _vigentes(con, "VECM") for p in r.get("pruebas", [])]
    return [
        ("Proyecciones_Macro", [("serie", 18, None), ("fecha", 12, "fecha"), *D("valor", "limite_inferior", "limite_superior"), ("unidad", 18, None), ("modelo", 18, None), ("supera_referencia", 17, "entero"),
                                *D("error_relativo", "cobertura_prueba"), CORTE], proyecciones),
        granger(con, "MENSUAL"),
        ("Estacionariedad", [("serie", 16, None), ("diferencias", 12, "entero"), *D("p_adf", "p_kpss"), ("estacionaria", 12, "entero")], estacionariedad),
        ("Cointegracion", [("series", 40, None), ("rango_nulo", 11, "entero"), *D("traza", "critico_95"), ("rechaza", 9, "entero")], johansen),
        registro(con, "PROYECCION_MACRO", "VAR", "VECM", "GRANGER"),
    ]
