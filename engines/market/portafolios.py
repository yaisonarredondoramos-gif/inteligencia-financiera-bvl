"""Optimización y backtesting. Solo compras (sin ventas en corto), con peso máximo por acción."""
import numpy as np
import pandas as pd
from scipy.optimize import minimize

from . import estadistica as est

ESTRATEGIAS = ("IGUAL_PESO", "MINIMA_VARIANZA", "MAXIMO_SHARPE")


def _optimizar(funcion, n, maximo, restricciones=(), inicio=None):
    r = minimize(funcion, inicio if inicio is not None else np.full(n, 1 / n), method="SLSQP", bounds=[(0, maximo)] * n,
                 constraints=[{"type": "eq", "fun": lambda w: w.sum() - 1}, *restricciones], options={"maxiter": 1000, "ftol": 1e-12})
    if not r.success:
        raise RuntimeError(f"La optimización no convergió: {r.message}")
    w = np.where(r.x < 1e-6, 0, r.x)
    return w / w.sum()


def pesos(estrategia, media, cov, rf, maximo):
    """media, cov y rf anualizados."""
    n = len(media)
    if n * maximo < 1:
        raise ValueError("Muy pocos activos para el peso máximo")
    if estrategia == "IGUAL_PESO":
        return np.full(n, 1 / n)
    escala = np.trace(cov) / n
    minima = _optimizar(lambda w: w @ cov @ w / escala, n, maximo)
    if estrategia == "MINIMA_VARIANZA":
        return minima
    negativo = lambda w: -(w @ media - rf) / np.sqrt(w @ cov @ w)
    # Varios puntos de partida, porque el problema puede tener más de un óptimo local.
    mejor_media = _optimizar(lambda w: -w @ media, n, maximo)
    return min((_optimizar(negativo, n, maximo, inicio=x) for x in (None, minima, mejor_media)), key=negativo)


def frontera(media, cov, rf, maximo, puntos=25):
    n, escala = len(media), np.trace(cov) / len(media)
    varianza = lambda w: w @ cov @ w / escala
    w = _optimizar(varianza, n, maximo)
    alto = _optimizar(lambda x: -x @ media, n, maximo) @ media
    for i, objetivo in enumerate(np.linspace(w @ media, alto, puntos)):
        w = _optimizar(varianza, n, maximo, [{"type": "eq", "fun": lambda x, o=objetivo: x @ media - o}], w)
        v = float(np.sqrt(w @ cov @ w))
        yield i + 1, float(w @ media), v, float((w @ media - rf) / v)


def _ventana(d, niveles, fecha, activos):
    """Rendimientos semanales de estimación hasta `fecha` y activos con suficientes cierres."""
    n = d.cfg["portafolio"]["semanas_estimacion"]
    r = niveles.pct_change().loc[:fecha].iloc[-n:]
    observadas = d.pen[activos].resample("W-FRI").last().notna().loc[:fecha].iloc[-n:].mean()
    elegibles = [t for t in activos if observadas[t] >= d.cfg["minimos"]["cobertura"] and r[t].notna().all()]
    return r[elegibles]


def _metricas(r, rf):
    niveles = np.concatenate([[1], (1 + r).cumprod()])
    exceso = r - rf
    return dict(retorno_anual=float(niveles[-1] ** (52 / len(r)) - 1), volatilidad=float(r.std(ddof=1) * np.sqrt(52)), sharpe=est.sharpe(exceso, 52),
                sortino=est.sortino(exceso, 52), caida_maxima=est.caida_maxima(niveles), semanas=float(len(r)))


def simular(rendimientos, objetivos, costo):
    """Valor de una estrategia. objetivos: {semana: Serie de pesos fijados con el cierre de esa semana}.

    Los pesos fijados al cierre de una semana ganan el rendimiento de la siguiente.
    """
    actual, salida, pendiente = None, [], 0.0
    for f, r in rendimientos.iterrows():
        if actual is not None:
            bruto = float((actual * r.reindex(actual.index)).sum())
            neto = (1 - pendiente * costo) * (1 + bruto) - 1
            salida.append((f, neto, pendiente))
            actual, pendiente = actual * (1 + r.reindex(actual.index)) / (1 + bruto), 0.0
        if f in objetivos:
            nuevo = objetivos[f]
            previo = actual if actual is not None else pd.Series(dtype=float)
            pendiente = float(nuevo.sub(previo, fill_value=0).abs().sum())
            actual = nuevo
    return pd.DataFrame(salida, columns=["fecha", "r", "rotacion"]).set_index("fecha")


def calcular(d):
    cfg = d.cfg["portafolio"]
    activos = [t for t in d.activos if t not in d.excluidos]
    # Una semana sin cierre mantiene el último precio: la posición sigue en cartera.
    niveles = d.pen[activos].resample("W-FRI").last().ffill().loc[:d.corte]
    maximo = cfg["peso_maximo"]
    salida = dict(pesos=[], serie=[], metricas=[], frontera=[])

    # Portafolios de hoy
    r = _ventana(d, niveles, d.corte, activos)
    rf = float(d.rf_semanal.reindex(r.index).mean() * 52)
    media, cov = r.mean().to_numpy() * 52, r.cov().to_numpy() * 52
    hoy = r.index[-1].date().isoformat()
    for e in ESTRATEGIAS:
        w = pesos(e, media, cov, rf, maximo)
        v = float(np.sqrt(w @ cov @ w))
        salida["pesos"] += [(e, hoy, t, float(x)) for t, x in zip(r.columns, w) if x > 0]
        for m, x in (("retorno_historico", float(w @ media)), ("volatilidad", v), ("sharpe", float((w @ media - rf) / v)), ("activos", float((w > 0).sum()))):
            salida["metricas"].append((e, "ESTIMACION", m, x, r.index[0].date().isoformat(), hoy))
    salida["frontera"] = list(frontera(media, cov, rf, maximo))

    # Backtesting: en cada rebalanceo solo se usan datos anteriores
    rend = niveles.pct_change()
    n = cfg["semanas_estimacion"]
    objetivos, ultimo = {e: {} for e in ESTRATEGIAS}, None
    for f in rend.index[n + 1:]:
        if ultimo is not None and (f.year - ultimo.year) * 12 + f.month - ultimo.month < cfg["meses_rebalanceo"]:
            continue
        x = _ventana(d, niveles, f, activos)
        if x.shape[1] * maximo < 1 or len(x) < n:
            continue
        ultimo = f
        rf_f = float(d.rf_semanal.reindex(x.index).mean() * 52)
        for e in ESTRATEGIAS:
            objetivos[e][f] = pd.Series(pesos(e, x.mean().to_numpy() * 52, x.cov().to_numpy() * 52, rf_f, maximo), index=x.columns)
    indice = d.indice.resample("W-FRI").last().ffill().loc[:d.corte].pct_change()
    for e in (*ESTRATEGIAS, "INDICE_BVL"):
        s = simular(rend, objetivos[e], cfg["costo_transaccion"]) if e in objetivos else pd.DataFrame({"r": indice.reindex(base), "rotacion": 0.0})
        base = s.index
        valor = 100 * (1 + s.r).cumprod()
        salida["serie"] += [(e, f.date().isoformat(), float(a), float(b), float(c)) for f, a, b, c in zip(s.index, s.r, valor, s.rotacion)]
        desde, hasta = s.index[0].date().isoformat(), s.index[-1].date().isoformat()
        m = _metricas(s.r.to_numpy(), d.rf_semanal.reindex(s.index).to_numpy())
        if e != "INDICE_BVL":
            m["rotacion_anual"] = float(s.rotacion.iloc[1:].sum() / (len(s) / 52))
        salida["metricas"] += [(e, "BACKTEST", k, v, desde, hasta) for k, v in m.items()]
    return salida
