"""Pruebas estadísticas previas a los modelos."""
import warnings

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import adfuller, kpss


def _kpss(x):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")         # p-valor fuera de tabla: queda en el límite 0.01 o 0.10
        return float(kpss(x, regression="c", nlags="auto", result_object=False)[1])


def estacionaria(x, nivel=0.05):
    """ADF debe rechazar la raíz unitaria y KPSS no debe rechazar la estacionariedad."""
    x = np.asarray(x, float)
    a, k = float(adfuller(x, autolag="BIC", result_object=False)[1]), _kpss(x)
    return bool(a < nivel and k > nivel), a, k


def integracion(s, nivel=0.05, maximo=2):
    """Diferencias necesarias para que la serie sea estacionaria; None si no basta con `maximo`."""
    pasos, x = [], s.dropna()
    for d in range(maximo + 1):
        ok, a, k = estacionaria(x, nivel)
        pasos.append(dict(diferencias=d, p_adf=a, p_kpss=k, estacionaria=ok))
        if ok:
            return d, pasos
        x = x.diff().dropna()
    return None, pasos


def benjamini_hochberg(p):
    """p-valores corregidos por hacer muchas pruebas a la vez."""
    p = np.asarray(p, float)
    orden = np.argsort(p)
    ajustado = np.minimum.accumulate((p[orden] * len(p) / np.arange(1, len(p) + 1))[::-1])[::-1]
    salida = np.empty(len(p))
    salida[orden] = np.minimum(ajustado, 1)
    return salida


def diferenciar(tabla, ordenes):
    return pd.DataFrame({c: tabla[c].diff(1) if ordenes[c] == 1 else tabla[c].diff().diff() if ordenes[c] == 2 else tabla[c] for c in tabla})
