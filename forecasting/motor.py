"""Ejecuta los modelos y guarda sus resultados. Cada fecha de corte se conserva, para comparar luego lo proyectado con lo ocurrido."""
import json

import numpy as np
import pandas as pd

from config import modelos, plan_cuentas, riesgo, series_bcrp
from database.db import transaccion
from engines.market.precios import sin_puntos_errados
from . import datos, escenarios, relaciones, volatilidad
from .pruebas import benjamini_hochberg, integracion
from .torneo import MENSUALES, TRIMESTRALES, competir

TIPOS = ("GARCH", "VAR", "VECM", "GRANGER", "PROYECCION_MACRO", "PROYECCION_EMPRESA", "PANEL")
# Factores semanales del motor de riesgo: serie corta y si se mide en puntos (tasas) o en variación
FACTORES = {"mercado": ("indice_bvl", False), "tipo_cambio": ("tc_venta", False), "cobre": ("cobre", False), "oro": ("oro", False), "tasa_eeuu_10a": ("tesoro_eeuu_10a", True)}


class _Registro:
    def __init__(self, version):
        self.version, self.modelos, self.proyecciones, self.escenarios = version, [], [], []

    def modelo(self, id_modelo, corte, tipo, objetivo, frecuencia, resultado, motivo=None, rezagos=None, transformaciones=None, desde=None, hasta=None, n=None, ejecutado=None):
        ejecutado = motivo is None if ejecutado is None else ejecutado
        self.modelos.append((id_modelo, self.version, corte, tipo, objetivo, frecuencia, None if rezagos is None else str(rezagos), transformaciones, desde, hasta, n,
                             "EJECUTADO" if ejecutado else "NO EJECUTADO", motivo, json.dumps(resultado, ensure_ascii=False, default=float) if resultado else None))

    def proyeccion(self, id_modelo, corte, objetivo, fecha, valor, inferior=None, superior=None):
        self.proyecciones.append((id_modelo, self.version, corte, objetivo, fecha, float(valor), None if inferior is None else float(inferior), None if superior is None else float(superior), "ESTIMADO"))


def _mensuales(con, ultimo=True):
    """Último dato (o promedio) de cada mes completo, por serie."""
    hoy, tabla = pd.Timestamp.today().normalize(), {}
    for s in series_bcrp():
        if s["frecuencia"] == "T":
            continue
        x = datos.serie(con, s["tabla"], s["codigo"])
        if s["corto"] == "indice_bvl":
            x = sin_puntos_errados(x)[0]
        if x.empty:
            continue
        m = x.resample("ME").last() if ultimo else x.resample("ME").mean()
        if s["frecuencia"] == "D" and (m.index[-1] > hoy or (m.index[-1] - x.index[-1]).days > 6):
            m = m.iloc[:-1]
        tabla[s["corto"]] = m
    return pd.DataFrame(tabla)


def _garch(con, cfg, reg):
    r_cfg, g = riesgo(), cfg["garch"]
    corte = con.execute("SELECT max(fecha) FROM fact_rendimientos WHERE frecuencia='DIARIA'").fetchone()[0]
    sesiones = [x[0] for x in con.execute("SELECT DISTINCT fecha FROM fact_rendimientos WHERE frecuencia='DIARIA' AND tipo='TOTAL_PEN' ORDER BY 1")][-g["ruedas"]:]
    excluidos = {x["ticker"]: x["motivo"] for x in r_cfg["excluir"]}
    s = datos.serie(con, "fact_macro", r_cfg["indice"])
    s = sin_puntos_errados(s)[0].pct_change().loc[sesiones[0]:].dropna()
    s = s[s.index.strftime("%Y-%m-%d").isin(sesiones)]          # el BCRP repite el valor en feriados
    indice = [(f.date().isoformat(), v) for f, v in s.items()]
    for t in ["INDICE_BVL", *[e["ticker"] for e in datos.empresas(con)]]:
        filas = indice if t == "INDICE_BVL" else con.execute("""SELECT fecha, valor FROM fact_rendimientos JOIN dim_activo_financiero USING (id_activo) WHERE ticker=? AND frecuencia='DIARIA' AND tipo='TOTAL_PEN'
                               AND dias_sin_negociar=0 AND fecha>=? ORDER BY fecha""", (t, sesiones[0])).fetchall()
        resultado, motivo = (None, excluidos[t]) if t in excluidos else volatilidad.estimar(np.log1p([f[1] for f in filas]), g, r_cfg["ruedas_anio"], cfg["significancia"])
        reg.modelo(f"GARCH_{t}", corte, "GARCH", t, "DIARIA", resultado, motivo, "1,1", "rendimiento logarítmico en soles", filas[0][0], filas[-1][0], len(filas))
        if resultado:
            fin = (pd.Timestamp(corte) + pd.offsets.BusinessDay(g["horizonte"])).date().isoformat()
            reg.proyeccion(f"GARCH_{t}", corte, f"{t}|volatilidad_anual", fin, resultado["volatilidad_proyectada"])


def _macro(cfg, tabla, reg):
    m = cfg["macro"]
    unidades = {s["corto"]: s["unidad"] for s in series_bcrp()}
    for o in m["objetivos"]:
        y = tabla[o["serie"]].dropna()
        corte, clave = y.index[-1].date().isoformat(), f"PROY_{o['serie']}"
        comun = dict(transformaciones="logaritmo" if o["transformacion"] == "log" else "nivel", desde=y.index[0].date().isoformat(), hasta=corte, n=len(y))
        if len(y) < m["minimo"] or y.index.to_series().diff().dt.days.max() > 31:
            reg.modelo(clave, corte, "PROYECCION_MACRO", o["serie"], "MENSUAL", None, f"Se requieren {m['minimo']} meses seguidos", **comun)
            continue
        omitir = np.array([o.get("sin_pandemia", False) and cfg["pandemia"][0] <= f.strftime("%Y-%m") <= cfg["pandemia"][1] for f in y.index])
        log = o["transformacion"] == "log"
        r = competir(np.log(y) if log else y, MENSUALES, m["horizonte"], m["origenes"], cfg["confianza"], omitir, inversa=np.exp if log else lambda x: x)
        _guardar_torneo(reg, clave, corte, "PROYECCION_MACRO", o["serie"], "MENSUAL", r, unidades[o["serie"]], comun)
        for i in range(m["horizonte"]):
            fecha = (y.index[-1] + pd.offsets.MonthEnd(i + 1)).date().isoformat()
            reg.proyeccion(clave, corte, f"MACRO|{o['serie']}", fecha, r["valor"][i], r["inferior"][i], r["superior"][i])


def _guardar_torneo(reg, clave, corte, tipo, objetivo, frecuencia, r, unidad, comun):
    detalle = {k: v for k, v in r.items() if k not in ("valor", "inferior", "superior", "sumas")}
    reg.modelo(clave, corte, tipo, objetivo, frecuencia, {**detalle, "unidad": unidad}, **comun)


def _fin(periodo):
    return periodo.end_time.date().isoformat()


def _empresas(con, cfg, reg):
    """Devuelve {(empresa, concepto): (año, importe anual)} del primer año proyectado completo."""
    c, base = cfg["empresas"], {}
    for e in datos.empresas(con):
        tabla = datos.trimestrales(con, e)
        ultimo, h = tabla.index[-1], c["horizonte"]
        futuros = [ultimo + i + 1 for i in range(h)]
        # Años que quedan completos con lo proyectado
        anios = {a: [i for i, p in enumerate(futuros) if p.year == a] for a in {p.year for p in futuros}}
        anios = {a: pasos for a, pasos in sorted(anios.items()) if pd.Period(f"{a}Q4") in futuros}
        for concepto in datos.CONCEPTOS:
            y, clave, corte = tabla[concepto], f"PROY_{e['id_empresa']}_{concepto}", _fin(ultimo)
            log = concepto == "ventas" and (y.dropna() > 0).all()
            comun = dict(transformaciones="logaritmo" if log else "nivel", desde=_fin(tabla.index[0]), hasta=corte, n=int(y.notna().sum()))
            if y.isna().any() or len(y) < c["minimo"]:
                reg.modelo(clave, corte, "PROYECCION_EMPRESA", f"{e['id_empresa']}|{concepto}", "TRIMESTRAL", None, f"Se requieren {c['minimo']} trimestres seguidos en la misma moneda", **comun)
                continue
            inversa = np.exp if log else lambda x: x
            r = competir(np.log(y) if log else y, TRIMESTRALES, h, c["origenes"], cfg["confianza"], sumas=list(anios.values()), inversa=inversa)
            _guardar_torneo(reg, clave, corte, "PROYECCION_EMPRESA", f"{e['id_empresa']}|{concepto}", "TRIMESTRAL", r, f"miles de {e['moneda_eeff']}", comun)
            for i, p in enumerate(futuros):
                reg.proyeccion(clave, corte, f"{e['id_empresa']}|{concepto}|TRIMESTRE", _fin(p), r["valor"][i], r["inferior"][i], r["superior"][i])
            for (a, pasos), (suma, ancho) in zip(anios.items(), r["sumas"]):
                total = suma + float(y[[p for p in y.index if p.year == a]].sum())
                reg.proyeccion(clave, corte, f"{e['id_empresa']}|{concepto}|ANUAL", f"{a}-12-31", total, total - ancho, total + ancho)
                if len(pasos) == 4:
                    base[e["id_empresa"], concepto] = (a, total)
    return base


def _relaciones(con, cfg, tabla, reg):
    r, nivel = cfg["relaciones"], cfg["significancia"]
    niveles = lambda cols: pd.DataFrame({c: np.log(tabla[c]) if c in r["en_log"] else tabla[c] for c in cols}).dropna()
    x = niveles(r["variables"])
    corte = x.index[-1].date().isoformat()
    resultado, motivo, aviso, pasos, muestra = relaciones.var_mensual(x, r, cfg["pandemia"], nivel)
    trans = {c: ("logaritmo; " if c in r["en_log"] else "") + (resultado["transformaciones"][c] if resultado else "ver estacionariedad") for c in x}
    reg.modelo("VAR_MACRO", corte, "VAR", ", ".join(x), "MENSUAL", {**(resultado or {}), "estacionariedad": pasos}, motivo or aviso, resultado and resultado["rezagos"],
               json.dumps(trans, ensure_ascii=False), x.index[0].date().isoformat(), corte, 0 if muestra is None else len(muestra), motivo is None)
    x = niveles(r["cointegracion"])
    resultado, motivo = relaciones.cointegracion(x, r, nivel)
    reg.modelo("VECM_PRECIOS", x.index[-1].date().isoformat(), "VECM", ", ".join(x), "MENSUAL", resultado, motivo, (resultado or {}).get("rezagos"), "logaritmo", x.index[0].date().isoformat(),
               x.index[-1].date().isoformat(), len(x))

    _granger_mensual(cfg, tabla, reg)

    # Granger semanal: factores -> cada acción
    acciones = pd.DataFrame({(f["ticker"], pd.Timestamp(f["fecha"])): [f["valor"]] for f in con.execute(
        "SELECT ticker, fecha, valor FROM fact_rendimientos JOIN dim_activo_financiero USING (id_activo) WHERE frecuencia='SEMANAL' AND tipo='TOTAL_PEN'")}).T[0].unstack(0)
    acciones = acciones.iloc[-r["semanas_granger"]:]
    codigos = {s["corto"]: s for s in series_bcrp()}
    factores = {}
    for nombre, (corto, puntos) in FACTORES.items():
        s = datos.serie(con, codigos[corto]["tabla"], codigos[corto]["codigo"])
        s = (sin_puntos_errados(s)[0] if corto == "indice_bvl" else s).resample("W-FRI").last()
        factores[nombre] = (s.diff() if puntos else s / s.shift(1) - 1).reindex(acciones.index)
    excluidos = {z["ticker"]: z["motivo"] for z in riesgo()["excluir"]}
    corte, hechos = acciones.index[-1].date().isoformat(), []
    for t in [e["ticker"] for e in datos.empresas(con)]:
        for nombre, f in factores.items():
            a, b = (None, excluidos[t]) if t in excluidos else relaciones.granger(acciones[t], f, r["max_rezagos_semanales"], 0.8 * r["semanas_granger"], nivel)
            hechos.append((t, nombre, a, b))
    validos = [a for _, _, a, _ in hechos if a]
    for a, q in zip(validos, benjamini_hochberg([a["p_valor"] for a in validos]) if validos else []):
        a["p_ajustado"], a["significativo"] = float(q), bool(q < nivel)
    for t, nombre, a, b in hechos:
        reg.modelo(f"GRANGER_{nombre}_{t}", corte, "GRANGER", f"{nombre} -> {t}", "SEMANAL", a, b, a and a["rezagos"], "cambio en puntos" if FACTORES[nombre][1] else "variación %",
                   a and a["desde"], a and a["hasta"], a and a["observaciones"])


def _granger_mensual(cfg, tabla, reg):
    r, nivel, hechos = cfg["relaciones"], cfg["significancia"], []
    series, trans = {}, {}
    for c in dict.fromkeys(r["granger_origen"] + r["granger_destino"]):
        s = (np.log(tabla[c]) if c in r["en_log"] else tabla[c]).dropna()
        normal = s[[not cfg["pandemia"][0] <= f.strftime("%Y-%m") <= cfg["pandemia"][1] for f in s.index]] if c == "pbi_var_12m" else s
        d, _ = integracion(normal, nivel)
        trans[c] = ("logaritmo; " if c in r["en_log"] else "") + (f"diferencia de orden {d}" if d else "nivel")
        series[c] = s.diff() if d == 1 else s.diff().diff() if d == 2 else s
    meses = pd.date_range(cfg["pandemia"][0], pd.Period(cfg["pandemia"][1], "M").end_time, freq="ME")
    for destino in r["granger_destino"]:
        for origen in r["granger_origen"]:
            if origen != destino:
                hechos.append((origen, destino, *relaciones.granger(series[destino], series[origen], r["max_rezagos"], cfg["macro"]["minimo"], nivel, meses)))
    validos = [a for *_, a, _ in hechos if a]
    for a, q in zip(validos, benjamini_hochberg([a["p_valor"] for a in validos]) if validos else []):
        a["p_ajustado"], a["significativo"] = float(q), bool(q < nivel)
    corte = tabla.index[-1].date().isoformat()
    for origen, destino, a, b in hechos:
        reg.modelo(f"GRANGER_{origen}_{destino}", corte, "GRANGER", f"{origen} -> {destino}", "MENSUAL", a, b, a and a["rezagos"], json.dumps({origen: trans[origen], destino: trans[destino]}, ensure_ascii=False),
                   a and a["desde"], a and a["hasta"], a and a["observaciones"])


def _impulsores(tabla_media):
    """Promedio trimestral de cada variable y su cambio frente a un año antes; PBI e inflación ya son variaciones interanuales (se usan como fracción)."""
    q = tabla_media.resample("QE").mean()[tabla_media.resample("QE").count() == 3]
    q.index = q.index.to_period("Q")
    s = pd.DataFrame({c: np.log(q[c]).diff(4) for c in ("cobre", "oro", "tc_venta")})
    for c in ("pbi_var_12m", "inflacion_12m"):
        s[c] = q[c] / 100
    s["tasa_interbancaria"] = q["tasa_interbancaria"].diff(4) / 100
    return s


def _escenarios_empresas(con, cfg, tabla_media, base, reg):
    p, planes = cfg["panel"], plan_cuentas()
    imp = _impulsores(tabla_media)
    normales = imp[[not (pd.Period(cfg["pandemia"][0], "Q") <= i <= pd.Period(cfg["pandemia"][1], "Q")) for i in imp.index]]
    centro, bajo, alto = normales.median(), normales.quantile(p["percentil_extremo"]), normales.quantile(1 - p["percentil_extremo"])
    empresas = {e["id_empresa"]: e for e in datos.empresas(con)}
    for grupo, g in p["grupos"].items():
        crec = {i: escenarios.crecimientos(con, empresas[i], planes[empresas[i]["plan_cuentas"]]["RESULTADOS"]) for i in g["empresas"] if i in empresas}
        efectos = {}
        for y in ("ventas", "margen_operativo"):
            tabla = pd.concat([pd.DataFrame({"empresa": i, "periodo": c.index, "y": c[y].to_numpy()}).join(imp[g["variables"]], on="periodo") for i, c in crec.items()], ignore_index=True)
            r, motivo = escenarios.panel(tabla, g["variables"], p, cfg["significancia"])
            fin = _fin(tabla.periodo.max())
            reg.modelo(f"PANEL_{grupo}_{y}", fin, "PANEL", f"{grupo}|{y}", "TRIMESTRAL", r, motivo, 0,
                       "ventas: crecimiento logarítmico interanual; margen: cambio interanual; variables: promedio trimestral, cambio interanual", r and r["desde"], r and r["hasta"], r and r["observaciones"])
            if r and not motivo:
                efectos[y] = {c["variable"]: c["coeficiente"] for c in r["coeficientes"]}
        if "ventas" not in efectos:
            continue
        for nombre, signo in (("TENSION", 1), ("BASE", 0), ("ALIVIO", -1)):
            choque = {v: float(((alto if p["tension"][v] * signo > 0 else bajo)[v] - centro[v]) if signo else 0.0) for v in g["variables"]}
            suma = lambda y: sum(efectos[y][v] * choque[v] for v in choque)
            for i in crec:
                if (i, "ventas") not in base:
                    continue
                anio, ventas = base[i, "ventas"]
                nuevas = ventas * float(np.exp(suma("ventas")))
                filas = [("ventas", nuevas, ventas)]
                if (i, "utilidad_operativa") in base and ("margen_operativo" in efectos or not signo):
                    operativa = base[i, "utilidad_operativa"][1]
                    filas.append(("utilidad_operativa", nuevas * (operativa / ventas + (suma("margen_operativo") if signo else 0)), operativa))
                for concepto, valor, referencia in filas:
                    supuestos = dict(ambito="EMPRESA", grupo=grupo, valor_base=referencia, unidad=f"miles de {empresas[i]['moneda_eeff']}", desvio_frente_a_lo_normal=choque)
                    reg.escenarios.append((f"EMPRESA_{nombre}", f"{i}|{concepto}", f"{anio}-12-31", json.dumps(supuestos, ensure_ascii=False), valor, "ESTIMADO"))


def _escenarios_mercado(con, cfg, reg):
    codigos = {s["corto"]: s for s in series_bcrp()}
    series = {}
    for nombre, (corto, puntos) in FACTORES.items():
        s = datos.serie(con, codigos[corto]["tabla"], codigos[corto]["codigo"])
        series[nombre] = (sin_puntos_errados(s)[0] if corto == "indice_bvl" else s, puntos)
    betas, firmes = {}, {}
    for m in con.execute("SELECT objetivo, fecha_corte, resultados_json FROM fact_modelos WHERE tipo='REGRESION_MULTIPLE' AND estado='EJECUTADO'"):
        coef = [c for c in json.loads(m["resultados_json"])["coeficientes"] if c["variable"] != "constante"]
        betas[m["objetivo"]] = {c["variable"]: c["coeficiente"] for c in coef}
        firmes[m["objetivo"]] = {c["variable"]: c["coeficiente"] * (c["p_valor"] < cfg["significancia"]) for c in coef}
        corte = m["fecha_corte"]
    if not betas:
        return
    pesos = {}
    for f in con.execute("SELECT id_portafolio, ticker, peso FROM fact_portafolio_pesos JOIN dim_activo_financiero USING (id_activo)"):
        pesos.setdefault(f["id_portafolio"], {})[f["ticker"]] = f["peso"]
    for e in cfg["escenario_mercado"]:
        choque = dict.fromkeys(FACTORES, 0.0) | e.get("choque", {})
        if "periodo" in e:
            for n, (s, puntos) in series.items():
                a, b = (float(s[:f].iloc[-1]) for f in e["periodo"])
                choque[n] = b - a if puntos else b / a - 1
        suma = lambda tabla: {t: sum(b[n] * choque[n] for n in FACTORES) for t, b in tabla.items()}
        impacto, firme = suma(betas), suma(firmes)
        supuestos = lambda v: json.dumps(dict(ambito="MERCADO", unidad="rendimiento", periodo=e.get("periodo"), choque=choque, solo_coeficientes_significativos=v), ensure_ascii=False)
        for t, v in impacto.items():
            reg.escenarios.append((f"MERCADO_{e['id']}", t, corte, supuestos(firme[t]), v, "ESTIMADO"))
        for p, w in pesos.items():
            if set(w) <= set(impacto):
                reg.escenarios.append((f"MERCADO_{e['id']}", f"PORTAFOLIO|{p}", corte, supuestos(sum(w[t] * firme[t] for t in w)), sum(w[t] * impacto[t] for t in w), "ESTIMADO"))


def calcular(con):
    """Recalcula los modelos. Repetirlo con los mismos datos da lo mismo. Devuelve un resumen."""
    if not con.execute("SELECT 1 FROM fact_rendimientos LIMIT 1").fetchone() or not con.execute("SELECT 1 FROM fact_macro LIMIT 1").fetchone():
        raise RuntimeError("Faltan datos o los resultados del motor de riesgo: ejecute --process")
    cfg = modelos()
    reg = _Registro(cfg["version"])
    cierre, promedio = _mensuales(con), _mensuales(con, ultimo=False)
    _garch(con, cfg, reg)
    _relaciones(con, cfg, cierre, reg)
    _macro(cfg, cierre, reg)
    base = _empresas(con, cfg, reg)
    _escenarios_empresas(con, cfg, promedio, base, reg)
    _escenarios_mercado(con, cfg, reg)
    with transaccion(con):
        # Se reemplaza solo el mismo corte; los anteriores quedan como historial.
        for m in reg.modelos:
            con.execute("DELETE FROM fact_forecast WHERE id_modelo=? AND version=? AND fecha_corte=?", m[:3])
        con.executemany(f"INSERT OR REPLACE INTO fact_modelos VALUES ({','.join('?' * 14)})", reg.modelos)
        con.executemany(f"INSERT INTO fact_forecast VALUES ({','.join('?' * 9)})", reg.proyecciones)
        con.execute("DELETE FROM fact_escenarios")
        con.executemany(f"INSERT INTO fact_escenarios VALUES ({','.join('?' * 6)})", reg.escenarios)
    ejecutados = sum(m[11] == "EJECUTADO" for m in reg.modelos)
    return dict(ejecutados=ejecutados, no_ejecutados=len(reg.modelos) - ejecutados, proyecciones=len(reg.proyecciones), escenarios=len(reg.escenarios))
