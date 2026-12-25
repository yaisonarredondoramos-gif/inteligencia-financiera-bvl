"""Proyecciones: varios métodos compiten sobre el pasado y solo se usa uno complejo si supera al simple.

Cada método recibe la historia y(1..t) y devuelve los siguientes h valores. Se simula la proyección desde muchos
orígenes pasados. La primera mitad de los orígenes elige al mejor; la segunda comprueba si de verdad supera a la referencia.
"""
import warnings

import numpy as np
from statsmodels.tsa.holtwinters import ExponentialSmoothing


def ultimo(y, h, _):
    return np.full(h, y[-1])


def deriva(y, h, _):
    return y[-1] + (y[-1] - y[0]) / (len(y) - 1) * np.arange(1, h + 1)


def media(y, h, omitir):
    return np.full(h, y[~omitir].mean())


def autorregresivo(diferencias=0, maximo=6, paso=1):
    """AR(p) por mínimos cuadrados, p según BIC. `omitir` marca datos que no entran al ajuste. paso=4: diferencia estacional."""
    def f(y, h, omitir):
        z, o = y, omitir
        if diferencias:
            z, o = y[paso:] - y[:-paso], omitir[paso:] | omitir[:-paso]
        mejor = None
        filas = np.arange(maximo, len(z))
        validas = np.array([not o[t - maximo:t + 1].any() for t in filas])
        for p in range(0, maximo + 1):
            X = np.column_stack([np.ones(len(filas)), *[z[filas - j] for j in range(1, p + 1)]])[validas]
            b, *_ = np.linalg.lstsq(X, z[filas][validas], rcond=None)
            e = z[filas][validas] - X @ b
            bic = len(e) * np.log(max(e @ e / len(e), 1e-300)) + (p + 1) * np.log(len(e))
            if mejor is None or bic < mejor[0]:
                mejor = bic, p, b
        _, p, b = mejor
        historia = list(z)
        for _ in range(h):
            historia.append(b[0] + sum(b[j] * historia[-j] for j in range(1, p + 1)))
        futuro = np.array(historia[len(z):])
        if not diferencias:
            return futuro
        salida = list(y)
        for x in futuro:
            salida.append(salida[-paso] + x)
        return np.array(salida[len(y):])
    return f


def suavizado(estacional=False):
    def f(y, h, _):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            m = ExponentialSmoothing(y, trend="add", damped_trend=True, seasonal="add" if estacional else None, seasonal_periods=4 if estacional else None,
                                     initialization_method="estimated").fit()
        return np.asarray(m.forecast(h))
    return f


def mismo_trimestre(y, h, _):
    return np.array([y[len(y) - 4 + i % 4] for i in range(h)])


def mismo_trimestre_mas_cambio(y, h, _):
    """Mismo trimestre del año anterior más el cambio medio del último año."""
    return mismo_trimestre(y, h, _) + (y[-4:].mean() - y[-8:-4].mean()) * (1 + np.arange(h) // 4)


def media_anual(y, h, _):
    return np.full(h, y[-4:].mean())


MENSUALES = {"ULTIMO_VALOR": ultimo, "DERIVA": deriva, "MEDIA": media, "AR": autorregresivo(), "AR_DIFERENCIAS": autorregresivo(1), "SUAVIZADO": suavizado()}
TRIMESTRALES = {"MISMO_TRIMESTRE": mismo_trimestre, "MISMO_TRIMESTRE_MAS_CAMBIO": mismo_trimestre_mas_cambio, "MEDIA_4_TRIMESTRES": media_anual,
                "AR_ESTACIONAL": autorregresivo(1, 2, 4), "SUAVIZADO_ESTACIONAL": suavizado(True)}


def _cuantil(errores, confianza):
    """Cuantil conservador para muestras cortas."""
    e = np.sort(np.abs(errores[~np.isnan(errores)]))
    return float(e[min(int(np.ceil((len(e) + 1) * confianza)), len(e)) - 1])


def competir(y, metodos, h, origenes, confianza, omitir=None, sumas=(), inversa=lambda x: x):
    """metodos: el primero es la referencia. sumas: grupos de pasos cuya suma también se proyecta (años completos).

    `inversa` devuelve las unidades originales; los errores se miden en ellas para las sumas y en la escala de y para cada paso.
    """
    y, omitir = np.asarray(y, float), np.zeros(len(y), bool) if omitir is None else np.asarray(omitir)
    n, nombres = len(y), list(metodos)
    inicio = n - origenes
    errores = np.full((len(nombres), origenes, h), np.nan)
    errores_suma = np.full((len(nombres), origenes, len(sumas)), np.nan)
    for i in range(origenes):
        t = inicio + i
        real = y[t:t + h]
        for m, nombre in enumerate(nombres):
            p = metodos[nombre](y[:t], h, omitir[:t])
            errores[m, i, :len(real)] = real - p[:len(real)]
            for k, pasos in enumerate(sumas):
                if t + max(pasos) < n:
                    errores_suma[m, i, k] = sum(inversa(y[t + j]) - inversa(p[j]) for j in pasos)
    mitad = origenes // 2

    def relativo(parte):
        """Error absoluto medio frente al de la referencia, promediado por horizonte."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            mae = np.nanmean(np.abs(errores[:, parte]), axis=1)
        validos = ~np.isnan(mae[0]) & (mae[0] > 0)
        return (mae[:, validos] / mae[0, validos]).mean(axis=1)
    eleccion, prueba = relativo(slice(0, mitad)), relativo(slice(mitad, None))
    candidato = int(np.argmin(eleccion))
    elegido = candidato if prueba[candidato] < 1 else 0
    # ¿El intervalo calculado con la primera mitad habría contenido lo ocurrido en la segunda?
    dentro = [np.abs(errores[elegido, mitad:, j]) <= _cuantil(errores[elegido, :mitad, j], confianza) for j in range(h)]
    cobertura = float(np.mean(np.concatenate([d[~np.isnan(errores[elegido, mitad:, j])] for j, d in enumerate(dentro)])))
    p = metodos[nombres[elegido]](y, h, omitir)
    ancho = np.maximum.accumulate([_cuantil(errores[elegido, :, j], confianza) for j in range(h)])
    return dict(modelo=nombres[elegido], candidato=nombres[candidato], referencia=nombres[0], error_relativo_eleccion=float(eleccion[candidato]), error_relativo_prueba=float(prueba[candidato]),
                supera_referencia=bool(elegido), cobertura_prueba=cobertura, errores_relativos={m: [float(a), float(b)] for m, a, b in zip(nombres, eleccion, prueba)},
                valor=inversa(p), inferior=inversa(p - ancho), superior=inversa(p + ancho),
                sumas=[(float(sum(inversa(p[j]) for j in pasos)), _cuantil(errores_suma[elegido, :, k], confianza)) for k, pasos in enumerate(sumas)])
