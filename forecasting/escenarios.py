"""Escenarios de empresas (panel) y de mercado (sensibilidades del motor de riesgo)."""
import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats


def crecimientos(con, e, cuentas):
    """Crecimiento logarítmico de ventas y cambio del margen operativo frente al año anterior, ambos dentro del mismo informe.

    Comparar con la columna comparativa evita saltos por reclasificaciones.
    """
    filas = con.execute("""SELECT f.id_periodo, f.cuenta_norm, f.valor, p.id_periodo informe FROM fact_resultados f JOIN v_presentacion_vigente p
            ON p.expediente=f.expediente AND p.id_empresa=f.id_empresa AND p.base=f.base AND p.frecuencia=f.frecuencia
        WHERE f.id_empresa=? AND f.base=? AND f.frecuencia='TRIMESTRAL' AND f.estado_financiero='RESULTADOS' AND f.tipo_monto='ESPECIFICO' AND f.moneda=?""",
        (e["id_empresa"], e["base_principal"], e["moneda_eeff"])).fetchall()
    v = {(f["informe"], f["id_periodo"], f["cuenta_norm"]): f["valor"] for f in filas}
    toma = lambda i, p, c: next((v[i, p, n] for n in cuentas[c]["cuentas"] if (i, p, n) in v), None)
    salida = {}
    for i in sorted({k[0] for k in v}):
        previo = f"{int(i[:4]) - 1}{i[4:]}"
        a, b, oa, ob = toma(i, i, "ventas"), toma(i, previo, "ventas"), toma(i, i, "utilidad_operativa"), toma(i, previo, "utilidad_operativa")
        if None not in (a, b, oa, ob) and a > 0 and b > 0:
            salida[pd.Period(i.replace("T", "Q"), "Q")] = (np.log(a / b), oa / a - ob / b)
    return pd.DataFrame.from_dict(salida, orient="index", columns=["ventas", "margen_operativo"])


def panel(datos, variables, cfg, nivel):
    """Efectos fijos por empresa. datos: columnas empresa, periodo, y, variables. Errores robustos a correlación entre empresas y trimestres."""
    d = datos.dropna().sort_values(["empresa", "periodo"]).reset_index(drop=True)
    empresas, k = sorted(d.empresa.unique()), len(variables)
    parametros = k + len(empresas)
    if len(d) < cfg["observaciones_por_parametro"] * parametros:
        return None, f"Solo {len(d)} observaciones para {parametros} parámetros"
    bajo, alto = d.y.quantile([cfg["recorte"], 1 - cfg["recorte"]])
    y = d.y.clip(bajo, alto)
    X = pd.concat([d[variables], pd.get_dummies(d.empresa, dtype=float)], axis=1)
    if np.linalg.cond((X[variables] - X[variables].mean()) / X[variables].std()) > 30:
        return None, "Las variables explicativas están demasiado correlacionadas"
    if len(empresas) > 1:           # Driscoll-Kraay
        m = sm.OLS(y, X).fit(cov_type="hac-groupsum", cov_kwds=dict(time=d.periodo.map(lambda p: p.ordinal).to_numpy() - d.periodo.min().ordinal, maxlags=4))
    else:
        m = sm.OLS(y, X).fit(cov_type="HAC", cov_kwds=dict(maxlags=4))
    # Grados de libertad por trimestres: la información independiente está en el tiempo, no en el número de empresas.
    trimestres = int(d.periodo.nunique())
    b, V = m.params[variables].to_numpy(), np.asarray(m.cov_params())[:k, :k]
    conjunta = float(stats.f.sf(b @ np.linalg.solve(V, b) / k, k, trimestres - 1))
    p_individual = 2 * stats.t.sf(np.abs(b / np.sqrt(np.diag(V))), trimestres - 1)
    # R2 dentro de cada empresa
    dentro = y - y.groupby(d.empresa).transform("mean")
    r = dict(coeficientes=[dict(variable=v, coeficiente=float(m.params[v]), error=float(m.bse[v]), p_valor=float(p)) for v, p in zip(variables, p_individual)], p_conjunta=conjunta,
             r2_dentro=float(1 - (m.resid ** 2).sum() / (dentro ** 2).sum()), observaciones=len(d), empresas=empresas, trimestres=trimestres, recorte=[float(bajo), float(alto)],
             desde=d.periodo.min().end_time.date().isoformat(), hasta=d.periodo.max().end_time.date().isoformat())
    return r, None if conjunta < nivel else f"Las variables no explican el resultado en conjunto (p = {conjunta:.3f})"
