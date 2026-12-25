"""Relaciones entre variables: VAR, cointegración (VECM) y causalidad de Granger. Miden anticipación estadística, no causa."""
import warnings

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.diagnostic import acorr_ljungbox
from statsmodels.tsa.api import VAR
from statsmodels.tsa.vector_ar.vecm import VECM, coint_johansen

from .pruebas import benjamini_hochberg, diferenciar, estacionaria, integracion


def _limpiar(s, exogenas):
    """Residuo de la serie tras quitar estacionalidad y meses de pandemia, para que no distorsionen las pruebas."""
    return sm.OLS(s, sm.add_constant(exogenas.loc[s.index])).fit().resid


def _orden(s, exogenas, nivel):
    pasos = []
    for d in range(3):
        ok, a, k = estacionaria(_limpiar(s, exogenas), nivel)
        pasos.append(dict(diferencias=d, p_adf=a, p_kpss=k, estacionaria=ok))
        if ok:
            return d, pasos
        s = s.diff().dropna()
    return None, pasos


def var_mensual(niveles, cfg, pandemia, nivel):
    """(resultado, motivo, advertencia, órdenes de integración, muestra)"""
    meses = [m for m in niveles.index if pandemia[0] <= m.strftime("%Y-%m") <= pandemia[1]]
    exogenas = pd.DataFrame({**{f"mes_{j}": (niveles.index.month == j).astype(float) for j in range(2, 13)},
                             **{m.strftime("%Y-%m"): (niveles.index == m).astype(float) for m in meses}}, index=niveles.index)
    ordenes, pasos = {}, {}
    for c in niveles:
        ordenes[c], pasos[c] = _orden(niveles[c], exogenas, nivel)
    malas = [c for c, d in ordenes.items() if d is None]
    if malas:
        return None, f"No se logró estacionariedad en: {', '.join(malas)}", None, pasos, None
    x = diferenciar(niveles, ordenes).dropna()
    ficticias = exogenas.loc[x.index]
    k, utiles = x.shape[1], len(x) - len(meses)
    maximo = min(cfg["max_rezagos"], int((utiles / cfg["observaciones_por_parametro"] - 12) // k))
    if maximo < 1:
        return None, f"Solo {utiles} meses utilizables para {k} variables", None, pasos, x
    # Escala común: el ajuste no cambia y las matrices quedan mejor condicionadas.
    modelo = VAR(x / x.std(), exog=ficticias)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        elegido = max(1, min(range(1, maximo + 1), key=lambda p: VAR((x / x.std()).iloc[maximo - p:], exog=ficticias.iloc[maximo - p:]).fit(p).bic))
        # Si quedan residuos autocorrelacionados se agregan rezagos.
        for p in range(elegido, maximo + 1):
            m = modelo.fit(p)
            blancura = float(m.test_whiteness(nlags=12, adjusted=True).pvalue)
            if blancura > nivel:
                break
    if not m.is_stable():
        return None, "El VAR no es estable", None, pasos, x
    if blancura <= nivel:
        return None, f"Con {p} rezagos (máximo que permiten los datos) los residuos siguen autocorrelacionados (p = {blancura:.4f}): sus conclusiones no serían fiables", None, pasos, x
    pruebas = []
    for efecto in x:
        for causa in x:
            if causa != efecto:
                f = m.test_causality(efecto, causa, kind="f")
                pruebas.append(dict(causa=causa, efecto=efecto, estadistico=float(f.test_statistic), p_valor=float(f.pvalue)))
    for d, q in zip(pruebas, benjamini_hochberg([d["p_valor"] for d in pruebas])):
        d["p_ajustado"], d["significativo"] = float(q), bool(q < nivel)
    # Descomposición de varianza a 12 meses (orden de Cholesky: el de las columnas).
    decomp = m.fevd(12).decomp[:, -1, :]
    r = dict(rezagos=p, rezagos_bic=elegido, transformaciones={c: f"diferencia de orden {d}" if d else "nivel" for c, d in ordenes.items()}, meses_pandemia=len(meses), p_blancura=blancura,
             estable=True, granger=pruebas, varianza_12m={a: {b: float(decomp[i, j]) for j, b in enumerate(x)} for i, a in enumerate(x)})
    return r, None, None, pasos, x


def cointegracion(niveles, cfg, nivel):
    """Johansen (traza al 95 %, corregida por muestra corta) y VECM solo si hay cointegración."""
    x = niveles.dropna()
    ordenes = {c: integracion(x[c], nivel)[0] for c in x}
    if set(ordenes.values()) != {1}:
        return None, "Johansen exige series integradas de orden 1; órdenes hallados: " + ", ".join(f"{c}={d}" for c, d in ordenes.items())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rezagos = max(1, VAR(x / x.std()).select_order(cfg["max_rezagos"]).bic) - 1
    n, k = len(x), x.shape[1]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")         # raíces con parte imaginaria nula
        j = coint_johansen(x, 0, rezagos)
    traza = j.trace_stat * (n - k * (rezagos + 1)) / n
    rango = 0
    while rango < k and traza[rango] > j.trace_stat_crit_vals[rango, 1]:
        rango += 1
    pruebas = [dict(rango_nulo=i, traza=float(traza[i]), critico_95=float(j.trace_stat_crit_vals[i, 1])) for i in range(k)]
    if rango in (0, k):
        return dict(rango=rango, pruebas=pruebas), ("Las series no están cointegradas: no corresponde un VECM" if rango == 0 else "Rango completo: las series serían estacionarias y no corresponde un VECM")
    m = VECM(x, k_ar_diff=rezagos, coint_rank=rango, deterministic="ci").fit()
    return dict(rango=rango, pruebas=pruebas, rezagos=rezagos, beta=m.beta.tolist(), alfa=m.alpha.tolist(), p_alfa=m.pvalues_alpha.tolist(), variables=list(x)), None


def granger(y, x, maximo, minimo, nivel, omitir=None):
    """¿El pasado de x ayuda a anticipar y? MCO con errores robustos; rezagos según BIC, más los que hagan falta para limpiar los residuos.

    omitir: fechas cuyas filas no entran al ajuste (pandemia).
    """
    d = pd.concat([y.rename("y"), x.rename("x")], axis=1).dropna()
    if len(d) < minimo:
        return None, f"Solo {len(d)} periodos completos; se requieren {minimo:.0f}"
    for c in d:
        if not integracion(d[c], nivel, 0)[0] == 0:
            return None, f"Serie no estacionaria según ADF y KPSS ({'variable anticipada' if c == 'y' else 'variable que anticipa'})"
    def diseno(p):
        z = pd.concat([d.y, *[d[c].shift(j).rename(f"{c}{j}") for c in "yx" for j in range(1, p + 1)]], axis=1)
        z = z.iloc[maximo:]
        z = z[~z.index.isin(omitir)] if omitir is not None else z
        return z.y, sm.add_constant(z.drop(columns="y"))
    p = min(range(1, maximo + 1), key=lambda p: sm.OLS(*diseno(p)).fit().bic)
    while True:
        m = sm.OLS(*diseno(p)).fit(cov_type="HC1")
        limpio = float(acorr_ljungbox(m.resid, lags=[12], model_df=0).lb_pvalue.iloc[0])
        if limpio > nivel or p == maximo:
            break
        p += 1
    if limpio <= nivel:
        return None, f"Los residuos siguen autocorrelacionados con {p} rezagos (p = {limpio:.4f})"
    f = m.f_test(np.eye(2 * p + 1)[1 + p:])
    return dict(rezagos=p, observaciones=int(m.nobs), estadistico=float(np.squeeze(f.fvalue)), p_valor=float(f.pvalue), suma_coeficientes=float(m.params.iloc[1 + p:].sum()),
                desde=d.index[0].date().isoformat(), hasta=d.index[-1].date().isoformat()), None
