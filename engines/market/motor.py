"""Motor 2: rendimientos, riesgo, correlaciones, sensibilidad y portafolios. No usa datos contables."""
import json

import numpy as np
import pandas as pd
from scipy import stats

from config import riesgo
from database.db import transaccion
from . import estadistica as est
from . import portafolios
from .precios import cargar, diarios, periodicos, serie, sin_puntos_errados

SEMANAL, MENSUAL = "W-FRI", "ME"
IGBVL = "IGBVL"
# Factores del modelo de sensibilidad: (nombre, tabla, serie, transformación)
FACTORES = [("mercado", None, None, "exceso del índice BVL"), ("tipo_cambio", "fact_tipo_cambio", "PD04638PD", "variación %"),
            ("cobre", "fact_macro", "PD04701XD", "variación %"), ("oro", "fact_macro", "PD04704XD", "variación %"),
            ("tasa_eeuu_10a", "fact_tasas", "PD04719XD", "cambio en puntos porcentuales")]


def _iso(f):
    return f.date().isoformat()


class Datos:
    """Series comunes a todos los cálculos, en soles."""

    def __init__(self, con, cfg):
        self.cfg = cfg
        self.activos, self.sesiones, self.tc = cargar(con, cfg)
        self.indice, self.puntos_errados = sin_puntos_errados(serie(con, "fact_macro", cfg["indice"]))
        self.indice = self.indice[self.indice.index.isin(self.sesiones)]
        self.tasa = serie(con, "fact_tasas", cfg["tasa_libre_riesgo"])
        self.excluidos = {x["ticker"]: x["motivo"] for x in cfg["excluir"]}
        self.corte = self.sesiones[-1]
        self.diarios = {t: diarios(a["tabla"], self.sesiones) for t, a in self.activos.items()}
        self.pen = pd.DataFrame({t: a["tabla"].pen for t, a in self.activos.items()}).reindex(self.sesiones)
        # La etiqueta es el fin del periodo: el que está en curso queda fuera.
        self.semanal = periodicos(self.pen, SEMANAL).loc[:self.corte]
        self.mensual = periodicos(self.pen, MENSUAL).loc[:self.corte]
        self.indice_semanal = periodicos(self.indice, SEMANAL).reindex(self.semanal.index)
        semanas = self.tasa.resample(SEMANAL).mean().reindex(self.semanal.index).ffill()
        self.rf_semanal = (1 + semanas / 100) ** (1 / 52) - 1


def _riesgo_activo(d, t, fecha):
    """[(metrica, ventana, valor, motivo, observaciones)] con datos hasta `fecha`."""
    cfg, v, minimo = d.cfg, d.cfg["ventanas"], d.cfg["minimos"]
    tabla = d.activos[t]["tabla"]
    ses = d.sesiones[d.sesiones <= fecha]
    r = d.diarios[t][d.diarios[t].index <= fecha]
    salida = []

    def cobertura(n):
        ventana = ses[-n:]
        return tabla.index.isin(ventana).sum() / n if len(ses) >= n else 0.0

    for n in v["volatilidad_ruedas"]:
        x = r[r.index > ses[-n - 1]] if len(ses) > n else r.iloc[:0]
        ok = len(x) >= n / 2
        salida.append(("volatilidad", f"{n}R", est.volatilidad_diaria(x.r, x.ruedas, cfg["ruedas_anio"]) if ok else None,
                       None if ok else "Menos de la mitad de las ruedas con precio de cierre", len(x)))
    salida.append(("frecuencia_cierre", "252R", cobertura(252) if len(ses) >= 252 else None, None if len(ses) >= 252 else "Historia insuficiente", min(len(ses), 252)))

    s = d.semanal.loc[:fecha, t]
    m, rf = d.indice_semanal.loc[:fecha], d.rf_semanal.loc[:fecha]
    for n in v["semanas_beta"]:
        par = pd.DataFrame({"a": s - rf, "m": m - rf}).iloc[-n:].dropna()
        motivo = d.excluidos.get(t)
        if not motivo and (len(par) < minimo["retornos_beta"] or len(par) < minimo["cobertura"] * n):
            motivo = "Pocas semanas con precio de cierre"
        nombres = ("beta", "alfa_anual", "beta_r2", "beta_error")
        if motivo:
            salida += [(x, f"{n}S", None, motivo, len(par)) for x in nombres]
        else:
            b, a, r2, e = est.beta(par.a, par.m)
            salida += [(x, f"{n}S", y, None, len(par)) for x, y in zip(nombres, (b, a * 52, r2, e))]

    n = v["ruedas_var"]
    x = r[(r.index > ses[-n - 1]) & (r.ruedas == 1)] if len(ses) > n else r.iloc[:0]
    motivo = d.excluidos.get(t)
    if not motivo and (len(x) < minimo["retornos_var"] or cobertura(n) < minimo["cobertura"]):
        motivo = "Pocas ruedas consecutivas con precio de cierre"
    for nivel in (95, 99):
        var, cvar = (None, None) if motivo else est.var_cvar(x.r, nivel / 100)
        salida += [(f"var_{nivel}", f"{n}R", var, motivo, len(x)), (f"cvar_{nivel}", f"{n}R", cvar, motivo, len(x))]

    n = v["semanas_desempeno"]
    x = pd.DataFrame({"r": s, "rf": rf}).iloc[-n:].dropna()
    niveles = tabla.pen[(tabla.index <= fecha) & (tabla.index > fecha - pd.Timedelta(weeks=n))]
    ok = len(x) >= minimo["cobertura"] * n
    motivo = None if ok else "Pocas semanas con precio de cierre"
    exceso = x.r - x.rf
    anios = (niveles.index[-1] - niveles.index[0]).days / 365.25 if len(niveles) > 1 else 0
    valores = ((niveles.iloc[-1] / niveles.iloc[0]) ** (1 / anios) - 1, est.sharpe(exceso, 52), est.sortino(exceso, 52), est.caida_maxima(niveles)) if ok else (None,) * 4
    salida += [(a, f"{n}S", b, motivo, len(x)) for a, b in zip(("retorno_anual", "sharpe", "sortino", "caida_maxima"), valores)]
    return salida


def _correlaciones(d, fecha):
    n = d.cfg["ventanas"]["semanas_correlacion"]
    x = d.semanal.assign(**{IGBVL: d.indice_semanal}).loc[:fecha].iloc[-n:]
    nombres = list(x.columns)
    for i, a in enumerate(nombres):
        for b in nombres[i:]:
            par = x[[a, b]].dropna() if a != b else x[[a]].dropna().assign(_b=lambda z: z[a])
            if len(par) < d.cfg["minimos"]["retornos_beta"]:
                continue
            u, w = par.iloc[:, 0], par.iloc[:, 1]
            filas = [("COVARIANZA", float(np.cov(u, w, ddof=1)[0, 1]) * 52, None)]
            if a != b:
                p, s = stats.pearsonr(u, w), stats.spearmanr(u, w)
                filas += [("PEARSON", float(p.statistic), float(p.pvalue)), ("SPEARMAN", float(s.statistic), float(s.pvalue))]
            for metodo, valor, pv in filas:
                yield (a, b, _iso(fecha), f"{n}S", metodo, "SEMANAL", 0, valor, pv, len(par), "CALCULADO")


def _sensibilidad(con, d):
    """Regresión múltiple semanal de cada acción sobre el mercado y factores externos."""
    n = max(d.cfg["ventanas"]["semanas_beta"])
    f = pd.DataFrame({"mercado": d.indice_semanal - d.rf_semanal})
    for nombre, tabla, codigo, cambio in FACTORES[1:]:
        s = serie(con, tabla, codigo).resample(SEMANAL).last().reindex(f.index)
        f[nombre] = s.diff() if "puntos" in cambio else s / s.shift(1) - 1
    transformaciones = json.dumps({x[0]: x[3] for x in FACTORES}, ensure_ascii=False)
    for t in d.activos:
        x = pd.concat([(d.semanal[t] - d.rf_semanal).rename("y"), f], axis=1).iloc[-n:].dropna()
        motivo = d.excluidos.get(t) or (None if len(x) >= d.cfg["minimos"]["cobertura"] * n else "Pocas semanas con datos completos")
        resultado = None if motivo else est.mco_newey_west(x.y, x[[c[0] for c in FACTORES]], [c[0] for c in FACTORES])
        yield (f"SENSIBILIDAD_{t}", "1", _iso(d.corte), "REGRESION_MULTIPLE", t, "SEMANAL", "0", transformaciones,
               _iso(x.index[0]) if len(x) else None, _iso(x.index[-1]) if len(x) else None, len(x), "NO EJECUTADO" if motivo else "EJECUTADO", motivo,
               json.dumps(resultado, ensure_ascii=False) if resultado else None)


def _prueba_var(d):
    """Compara el VaR histórico de cada día con la pérdida del día siguiente (test de Kupiec)."""
    n = d.cfg["minimos"]["retornos_var"]
    for t in d.activos:
        r = d.diarios[t]
        r = r.r[r.ruedas == 1]
        motivo = d.excluidos.get(t) or (None if len(r) >= 2 * n else "Menos de 1 000 rendimientos consecutivos")
        resultado = None
        if not motivo:
            resultado = {}
            for nivel in (95, 99):
                limite = r.rolling(n).quantile(1 - nivel / 100).shift(1)
                usados = limite.notna()
                k, total = int((r[usados] < limite[usados]).sum()), int(usados.sum())
                resultado[str(nivel)] = dict(excepciones=k, dias=total, esperadas=round(total * (1 - nivel / 100), 1), frecuencia=k / total,
                                             p_kupiec=est.kupiec(k, total, 1 - nivel / 100))
        yield (f"PRUEBA_VAR_{t}", "1", _iso(d.corte), "BACKTEST_VAR", t, "DIARIA", str(n), "rendimiento simple en soles", _iso(r.index[0]), _iso(r.index[-1]), len(r),
               "NO EJECUTADO" if motivo else "EJECUTADO", motivo, json.dumps(resultado) if resultado else None)


def _rendimientos(d):
    for t, a in d.activos.items():
        for f, x in d.diarios[t].iterrows():
            yield (a["id"], _iso(f), "DIARIA", "TOTAL_PEN", x.r, int(x.ruedas) - 1, "CALCULADO", "VALIDO")
        local = a["tabla"].ajustado.pct_change().dropna()
        for f, x in local.items():
            yield (a["id"], _iso(f), "DIARIA", "TOTAL_LOCAL", x, None, "CALCULADO", "VALIDO")
        for nombre, tabla in (("SEMANAL", d.semanal), ("MENSUAL", d.mensual)):
            for f, x in tabla[t].dropna().items():
                yield (a["id"], _iso(f), nombre, "TOTAL_PEN", x, None, "CALCULADO", "VALIDO")


def _insertar(con, tabla, filas):
    filas = [tuple(None if isinstance(v, float) and not np.isfinite(v) else v.item() if isinstance(v, np.generic) else v for v in f) for f in filas]
    if filas:
        con.executemany(f"INSERT INTO {tabla} VALUES ({','.join('?' * len(filas[0]))})", filas)
    return len(filas)


def calcular(con):
    """Recalcula todo. Devuelve un resumen."""
    cfg = riesgo()
    d = Datos(con, cfg)
    ids = {t: a["id"] for t, a in d.activos.items()}
    fechas = [f for f in pd.Series(d.sesiones, index=d.sesiones).resample("ME").last().dropna() if f < d.corte] + [d.corte]
    filas_riesgo = [(ids[t], _iso(f), m, v, valor, motivo, n, "CALCULADO", "VALIDO")
                    for f in fechas for t in ids if d.activos[t]["tabla"].index[0] <= f for m, v, valor, motivo, n in _riesgo_activo(d, t, f)]
    anuales = [f for f in pd.Series(d.sesiones, index=d.sesiones).resample("YE").last().dropna() if f < d.corte] + [d.corte]
    correlaciones = [x for f in anuales for x in _correlaciones(d, f)]
    modelos = [*_sensibilidad(con, d), *_prueba_var(d)]
    cartera = portafolios.calcular(d)
    precios = [(ids[t], _iso(f), x.cierre, x.factor, x.ajustado, x.tc, x.pen) for t, a in d.activos.items() for f, x in a["tabla"].iterrows()]
    rendimientos = list(_rendimientos(d))
    with transaccion(con):
        for tabla in ("fact_precios_ajustados", "fact_rendimientos", "fact_riesgo", "fact_correlaciones", "fact_portafolio_pesos",
                      "fact_portafolio_serie", "fact_portafolio_metricas", "fact_frontera"):
            con.execute(f"DELETE FROM {tabla}")
        con.execute("DELETE FROM fact_modelos WHERE tipo IN ('REGRESION_MULTIPLE','BACKTEST_VAR')")
        _insertar(con, "fact_precios_ajustados", precios)
        n = _insertar(con, "fact_rendimientos", rendimientos)
        m = _insertar(con, "fact_riesgo", filas_riesgo)
        k = _insertar(con, "fact_correlaciones", correlaciones)
        _insertar(con, "fact_modelos", modelos)
        _insertar(con, "fact_portafolio_pesos", [(p, f, ids[t], w) for p, f, t, w in cartera["pesos"]])
        for clave, tabla in (("serie", "fact_portafolio_serie"), ("metricas", "fact_portafolio_metricas"), ("frontera", "fact_frontera")):
            _insertar(con, tabla, cartera[clave])
    vacias = sum(x[4] is None for x in filas_riesgo)
    return dict(corte=_iso(d.corte), rendimientos=n, metricas=m - vacias, vacias=vacias, correlaciones=k, modelos=sum(x[11] == "EJECUTADO" for x in modelos),
                puntos_errados_indice=d.puntos_errados)
