"""Medidas de riesgo. Funciones puras: reciben rendimientos y devuelven números."""
import numpy as np
from scipy import stats


def volatilidad_diaria(r, ruedas, anio):
    """Anualizada. Cada rendimiento se pondera por las ruedas que abarca, para no inflarla en acciones poco líquidas."""
    lr, n = np.log1p(np.asarray(r)), np.asarray(ruedas, float)
    media = lr.sum() / n.sum()
    return float(np.sqrt(((lr - media * n) ** 2).sum() / (n.sum() - 1) * anio))


def beta(activo, mercado):
    """(beta, alfa por periodo, R2, error estándar)."""
    x = stats.linregress(mercado, activo)
    return x.slope, x.intercept, x.rvalue ** 2, x.stderr


def var_cvar(r, nivel):
    """VaR y CVaR históricos a un día, como pérdidas positivas."""
    r = np.sort(np.asarray(r))
    corte = np.quantile(r, 1 - nivel)
    return float(-corte), float(-r[r <= corte].mean())


def sharpe(exceso, periodos):
    return float(exceso.mean() / exceso.std(ddof=1) * np.sqrt(periodos))


def sortino(exceso, periodos):
    baja = np.sqrt((np.minimum(exceso, 0) ** 2).mean())
    return float(exceso.mean() / baja * np.sqrt(periodos)) if baja > 0 else None


def caida_maxima(niveles):
    n = np.asarray(niveles, float)
    return float((n / np.maximum.accumulate(n) - 1).min())


def kupiec(excepciones, n, probabilidad):
    """p-valor de que la frecuencia de excepciones sea la prometida por el VaR."""
    def lv(p):
        return (n - excepciones) * np.log(1 - p) + (excepciones * np.log(p) if excepciones else 0)
    observada = excepciones / n
    lr = -2 * (lv(probabilidad) - (lv(observada) if 0 < observada < 1 else 0))
    return float(stats.chi2.sf(max(lr, 0), 1))


def mco_newey_west(y, x, nombres):
    """Regresión lineal con errores robustos a autocorrelación y heterocedasticidad."""
    y, X = np.asarray(y, float), np.column_stack([np.ones(len(y)), np.asarray(x, float)])
    n, k = X.shape
    inv = np.linalg.inv(X.T @ X)
    b = inv @ X.T @ y
    e = y - X @ b
    rezagos = int(np.floor(4 * (n / 100) ** (2 / 9)))
    u = X * e[:, None]
    s = u.T @ u
    for j in range(1, rezagos + 1):
        g = u[j:].T @ u[:-j]
        s += (1 - j / (rezagos + 1)) * (g + g.T)
    se = np.sqrt(np.diag(inv @ s @ inv) * n / (n - k))
    p = 2 * stats.t.sf(np.abs(b / se), n - k)
    r2 = 1 - (e @ e) / ((y - y.mean()) ** 2).sum()
    vif = np.diag(np.linalg.inv(np.corrcoef(np.asarray(x, float), rowvar=False)))
    return dict(r2=float(r2), r2_ajustado=float(1 - (1 - r2) * (n - 1) / (n - k)), observaciones=n, rezagos_newey_west=rezagos,
                coeficientes=[dict(variable=v, coeficiente=float(b[i]), error=float(se[i]), t=float(b[i] / se[i]), p_valor=float(p[i]),
                                   vif=None if i == 0 else float(vif[i - 1])) for i, v in enumerate(["constante", *nombres])])
