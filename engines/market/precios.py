"""Precios ajustados y rendimientos. Lee precios, eventos, tipo de cambio e índice; no usa datos contables."""
import numpy as np
import pandas as pd


def serie(con, tabla, codigo):
    s = pd.read_sql_query(f"SELECT fecha, valor FROM {tabla} WHERE id_serie=? ORDER BY fecha", con, params=(codigo,), index_col="fecha").valor
    s.index = pd.to_datetime(s.index)
    return s


def sin_puntos_errados(s, salto=0.15, retorno=0.05):
    """Quita puntos aislados: saltan más de `salto` y al dato siguiente vuelven al nivel previo. Devuelve (serie, fechas)."""
    previo, siguiente = s.shift(1), s.shift(-1)
    malos = ((s / previo - 1).abs() > salto) & ((siguiente / previo - 1).abs() < retorno)
    return s[~malos], [d.date().isoformat() for d in s.index[malos]]


def factores(cierres, sesiones, eventos, ajustes, moneda, tc, reducciones=()):
    """Factor de cada evento: se aplica en la primera rueda posterior a la fecha de corte.

    cierres: Serie con precio. eventos: [(tipo, valor, moneda, fecha_corte)]. ajustes: [(fecha, factor)].
    reducciones: {fecha_corte: fracción de acciones cancelada}, para pagos que son devolución de aportes.
    Devuelve {fecha de la rueda sin derecho: factor}.
    """
    salida = {}
    for tipo, valor, mon, corte in eventos:
        despues = sesiones[sesiones > pd.Timestamp(corte)]
        previos = cierres[cierres.index <= pd.Timestamp(corte)]
        if not len(despues) or previos.empty:
            continue
        ex, previo = despues[0], previos.iloc[-1]
        if tipo == "AL":        # acciones liberadas: porcentaje de acciones nuevas
            f = 1 / (1 + valor / 100)
        else:
            cambio = tc.asof(pd.Timestamp(corte))
            dividendo = valor if mon == moneda else valor / cambio if moneda == "USD" else valor * cambio
            f = 1 - dividendo / previo
            if corte in reducciones:
                f /= 1 - reducciones[corte]     # quedan menos acciones: el precio teórico sube
                salida[ex] = salida.get(ex, 1.0) * f
                continue
            if not 0 < f < 1:
                raise ValueError(f"Dividendo incoherente con el precio: {valor} {mon} frente a {previo} {moneda} ({corte})")
        salida[ex] = salida.get(ex, 1.0) * f
    for fecha, f in ajustes:
        salida[pd.Timestamp(fecha)] = salida.get(pd.Timestamp(fecha), 1.0) * f
    return salida


def ajustar(cierres, factores_evento):
    """Ajuste hacia atrás: el último precio queda igual y los anteriores se multiplican por los factores posteriores."""
    acumulado = pd.Series(1.0, index=cierres.index)
    for ex, f in factores_evento.items():
        acumulado[acumulado.index < ex] *= f
    return acumulado


def cargar(con, cfg):
    """{ticker: dict(id, moneda, tabla de precios ajustados)}, sesiones y tipo de cambio."""
    tc = serie(con, "fact_tipo_cambio", "PD04638PD")
    sesiones = pd.DatetimeIndex(pd.to_datetime([x[0] for x in con.execute("SELECT DISTINCT fecha FROM fact_precios ORDER BY 1")]))
    activos = {}
    for a in con.execute("SELECT a.*, e.nombre_comercial FROM dim_muestra_empresas m JOIN dim_activo_financiero a USING (id_activo) JOIN dim_empresa e ON e.id_empresa=a.id_empresa "
                         "WHERE m.en_muestra=1 ORDER BY a.id_empresa").fetchall():
        p = pd.read_sql_query("SELECT fecha, cierre FROM fact_precios WHERE id_activo=? AND cierre IS NOT NULL ORDER BY fecha", con, params=(a["id_activo"],), index_col="fecha").cierre
        if p.empty:
            continue
        p.index = pd.to_datetime(p.index)
        eventos = [tuple(x) for x in con.execute("SELECT tipo, valor, moneda, fecha_corte FROM fact_dividendos WHERE id_activo=? AND fecha_corte IS NOT NULL AND fecha_corte>=? ORDER BY fecha_corte",
                                                 (a["id_activo"], p.index[0].date().isoformat()))]
        manuales = [(x["fecha"], x["factor"]) for x in cfg["ajuste"] if x["ticker"] == a["ticker"]]
        f = factores(p, sesiones, eventos, manuales, a["moneda"], tc,
                     {x["fecha_corte"]: x["fraccion_cancelada"] for x in cfg["reduccion_capital"] if x["ticker"] == a["ticker"]})
        t = pd.DataFrame({"cierre": p, "factor": ajustar(p, f)})
        t["ajustado"] = t.cierre * t.factor
        t["tc"] = 1.0 if a["moneda"] == "PEN" else tc.reindex(tc.index.union(t.index)).ffill().reindex(t.index)
        t["pen"] = t.ajustado * t.tc
        if t.isna().any().any():
            raise ValueError(f"{a['ticker']}: falta tipo de cambio en alguna fecha")
        activos[a["ticker"]] = dict(id=a["id_activo"], moneda=a["moneda"], nombre=a["nombre_comercial"], tabla=t)
    return activos, sesiones, tc


def diarios(tabla, sesiones):
    """Rendimientos entre cierres consecutivos, con las ruedas que separan a cada par (1 = consecutivas)."""
    posicion = pd.Series(np.arange(len(sesiones)), index=sesiones).reindex(tabla.index)
    return pd.DataFrame({"r": tabla.pen.pct_change(), "ruedas": posicion.diff()}).dropna()


def periodicos(niveles, regla):
    """Rendimiento entre el último cierre de cada periodo. Un periodo sin cierre queda vacío, igual que el siguiente."""
    ultimo = niveles.resample(regla).last()
    return ultimo / ultimo.shift(1) - 1
