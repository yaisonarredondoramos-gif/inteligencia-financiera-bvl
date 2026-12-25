"""Series de entrada de los modelos, leídas de la base."""
import pandas as pd

from config import plan_cuentas

CONCEPTOS = ("ventas", "utilidad_operativa", "utilidad_neta")


def serie(con, tabla, codigo):
    filas = con.execute(f"SELECT fecha, valor FROM {tabla} WHERE id_serie=? AND valor IS NOT NULL ORDER BY fecha", (codigo,)).fetchall()
    return pd.Series([f[1] for f in filas], index=pd.to_datetime([f[0] for f in filas]), dtype=float)


def empresas(con):
    return con.execute("""SELECT e.*, a.ticker FROM dim_empresa e JOIN dim_muestra_empresas m USING (id_empresa)
                          JOIN dim_activo_financiero a ON a.id_activo = m.id_activo WHERE m.en_muestra=1 ORDER BY 1""").fetchall()


def trimestrales(con, e):
    """Importes de cada trimestre suelto (no acumulados), en miles de la moneda de la empresa.

    2014 sale de las columnas comparativas de 2015. Un trimestre declarado en otra moneda se deja vacío.
    """
    plan = plan_cuentas()[e["plan_cuentas"]]["RESULTADOS"]
    filas = con.execute("""SELECT f.id_periodo, f.cuenta_norm, f.es_comparativo, f.valor, f.moneda FROM fact_resultados f JOIN v_presentacion_vigente p
            ON p.expediente=f.expediente AND p.id_empresa=f.id_empresa AND p.base=f.base AND p.frecuencia=f.frecuencia
        WHERE f.id_empresa=? AND f.base=? AND f.frecuencia='TRIMESTRAL' AND f.estado_financiero='RESULTADOS' AND f.tipo_monto='ESPECIFICO'
        ORDER BY f.es_comparativo""", (e["id_empresa"], e["base_principal"])).fetchall()
    valores = {}
    for f in filas:                     # el comparativo publicado un año después recoge las reclasificaciones
        if f["moneda"] == e["moneda_eeff"]:
            valores[f["cuenta_norm"], f["id_periodo"]] = f["valor"]
    periodos = sorted({p for _, p in valores})
    indice = pd.period_range(f"{periodos[0][:4]}Q{periodos[0][-1]}", f"{periodos[-1][:4]}Q{periodos[-1][-1]}", freq="Q")
    tabla = pd.DataFrame(index=indice, columns=CONCEPTOS, dtype=float)
    for c in CONCEPTOS:
        for p in indice:
            clave = f"{p.year}T{p.quarter}"
            tabla.loc[p, c] = next((valores[n, clave] for n in plan[c]["cuentas"] if (n, clave) in valores), float("nan"))
    return tabla
