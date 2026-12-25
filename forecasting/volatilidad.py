"""GARCH(1,1) con errores t de Student sobre rendimientos diarios."""
import warnings

import numpy as np
from arch import arch_model
from statsmodels.stats.diagnostic import acorr_ljungbox, het_arch


def _ajustar(r, inicial=None):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return arch_model(r, mean="Constant", vol="GARCH", p=1, q=1, dist="t", rescale=False).fit(disp="off", show_warning=False, starting_values=inicial)


def _qlike(real, varianza):
    """Pérdida para comparar pronósticos de varianza cuando solo se observa el rendimiento al cuadrado."""
    return float(np.mean(np.log(varianza) + real / varianza))


def _comparar(r, cfg):
    """Varianza del día siguiente en los últimos días: GARCH frente a media móvil de 63 días y EWMA (0,94)."""
    n, k = len(r), cfg["evaluacion"]
    garch, movil, ewma = np.empty(k), np.empty(k), np.empty(k)
    v = r[:63].var()
    suavizada = np.empty(n + 1)
    suavizada[0] = v
    for t in range(n):
        suavizada[t + 1] = 0.94 * suavizada[t] + 0.06 * r[t] ** 2
    for i in range(k):
        t = n - k + i
        if i % cfg["reestimar_cada"] == 0:
            mu, omega, alfa, beta = _ajustar(r[:t]).params.iloc[:4]
            s = r[:t].var()
            for x in r[:t]:
                s = omega + alfa * (x - mu) ** 2 + beta * s
        else:
            s = omega + alfa * (r[t - 1] - mu) ** 2 + beta * s
        garch[i], movil[i], ewma[i] = s, r[t - 63:t].var(ddof=1), suavizada[t]
    real = r[n - k:] ** 2
    return dict(GARCH=_qlike(real, garch), MEDIA_MOVIL_63=_qlike(real, movil), EWMA=_qlike(real, ewma))


def estimar(r, cfg, anio, nivel):
    """r: rendimientos logarítmicos consecutivos. Devuelve (resultado, motivo)."""
    if len(r) < cfg["minimo"]:
        return None, f"Solo {len(r)} rendimientos de una rueda; se requieren {cfg['minimo']}"
    x = np.asarray(r) * 100
    # Un solo salto extremo oculta el patrón en esta prueba: se limita el 1 % de cada extremo. El GARCH usa los datos completos.
    z = np.clip(x, *np.quantile(x, [.01, .99]))
    p_arch = float(het_arch(z - z.mean(), nlags=10, result_object=False)[1])
    if p_arch >= nivel:
        return None, f"La volatilidad no se agrupa en el tiempo (prueba ARCH-LM, p = {p_arch:.3f})"
    m = _ajustar(x)
    mu, omega, alfa, beta, gl = (float(v) for v in m.params)
    if m.convergence_flag != 0:
        return None, "El ajuste no convergió"
    if alfa + beta >= 0.999:
        return None, f"Persistencia de {alfa + beta:.3f}: la varianza de largo plazo no está definida"
    p_lb = float(acorr_ljungbox((m.resid / m.conditional_volatility) ** 2, lags=[10]).lb_pvalue.iloc[0])
    if p_lb < nivel:
        return None, f"El GARCH(1,1) deja agrupamiento de volatilidad sin explicar (Ljung-Box, p = {p_lb:.4f})"
    futura = m.forecast(horizon=cfg["horizonte"], reindex=False).variance.to_numpy()[-1]
    anual = lambda v: float(np.sqrt(v * anio) / 100)
    qlike = _comparar(x, cfg)
    return dict(mu=mu, omega=omega, alfa=alfa, beta=beta, grados_libertad=gl, persistencia=alfa + beta, vida_media_ruedas=float(np.log(.5) / np.log(alfa + beta)), p_arch_lm=p_arch, p_ljung_box=p_lb,
                volatilidad_actual=anual(futura[0]), volatilidad_proyectada=anual(futura.mean()), volatilidad_largo_plazo=anual(omega / (1 - alfa - beta)),
                qlike=qlike, mejor_metodo=min(qlike, key=qlike.get)), None
