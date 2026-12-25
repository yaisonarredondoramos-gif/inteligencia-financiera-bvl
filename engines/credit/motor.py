"""Calcula el nivel crediticio estimado de cada empresa en cada informe anual y trimestral de la SMV."""
from database.db import transaccion
from forecasting.datos import empresas

from . import NO_APLICA, nivel, puntaje, zona

CUENTAS = ("activo_corriente", "pasivo_corriente", "activo_total", "pasivo_total", "patrimonio_total", "utilidad_operativa")


def factores(c):
    """c: cuentas del periodo; la utilidad operativa es la de los últimos 12 meses. None si falta un dato: no se supone."""
    if any(c.get(k) is None for k in (*CUENTAS, "resultados_acumulados")) or c["activo_total"] <= 0 or c["pasivo_total"] <= 0:
        return None
    a = c["activo_total"]
    return (c["activo_corriente"] - c["pasivo_corriente"]) / a, c["resultados_acumulados"] / a, c["utilidad_operativa"] / a, c["patrimonio_total"] / c["pasivo_total"]


def _cuentas(con, e):
    clave, periodos = (e["id_empresa"], e["base_principal"]), {}
    for p, c, v in con.execute(f"SELECT id_periodo, concepto, valor FROM fact_cuentas_clave WHERE id_empresa=? AND base=? AND concepto IN ({','.join('?' * len(CUENTAS))})", (*clave, *CUENTAS)):
        periodos.setdefault(p, {})[c] = v
    for p, v in con.execute("""SELECT f.id_periodo, f.valor FROM fact_balance f JOIN v_presentacion_vigente p ON p.expediente=f.expediente AND p.id_empresa=f.id_empresa AND p.base=f.base
            AND p.frecuencia=f.frecuencia AND p.id_periodo=f.id_periodo WHERE f.id_empresa=? AND f.base=? AND f.cuenta_norm='resultados_acumulados'""", clave):
        periodos.setdefault(p, {})["resultados_acumulados"] = v
    return periodos


def calcular(con):
    filas = []
    for e in empresas(con):
        if e["plan_cuentas"] == "FINANCIERO":       # no informan activo ni pasivo corriente: el modelo no es para bancos
            filas.append((e["id_empresa"], "ULTIMO", None, None, None, None, None, None, NO_APLICA, "CALCULADO"))
            continue
        for p, c in _cuentas(con, e).items():
            if x := factores(c):
                z = puntaje(*x)
                filas.append((e["id_empresa"], p, *x, z, nivel(z), zona(z), "ESTIMADO"))
    if not any(f[6] is not None for f in filas):
        raise RuntimeError("Faltan cuentas clave de la SMV: ejecute --process")
    with transaccion(con):
        con.execute("DELETE FROM fact_credito")
        con.executemany(f"INSERT INTO fact_credito VALUES ({','.join('?' * 10)})", filas)
    return dict(empresas=len({f[0] for f in filas if f[6] is not None}), periodos=sum(f[6] is not None for f in filas), no_aplica=sum(f[8] == NO_APLICA for f in filas))


def leer(con):
    """{id_empresa: None si no aplica, o [(periodo, x1, x2, x3, x4, puntaje, nivel, zona)] en orden de cierre}."""
    salida = {}
    for f in con.execute("SELECT * FROM fact_credito"):
        if f["zona"] == NO_APLICA:
            salida[f["id_empresa"]] = None
        else:
            salida.setdefault(f["id_empresa"], []).append(tuple(f)[1:9])
    orden = lambda p: (int(p[:4]), 4 if p[-1] == "A" else int(p[-1]), p[-1] == "A")      # el anual auditado va después del cuarto trimestre
    return {k: v and sorted(v, key=lambda f: orden(f[0])) for k, v in salida.items()}
