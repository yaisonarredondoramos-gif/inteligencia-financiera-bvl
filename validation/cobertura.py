"""Cobertura histórica por empresa: qué hay y qué falta."""
from datetime import date, timedelta

from config import ajustes
from database.db import ahora, transaccion
from database.universo import empresas


def periodos_exigibles():
    """Periodos que ya deberían estar publicados (plazo prudente: 60 días trimestral, 120 anual)."""
    hoy, primero = date.today(), int(ajustes()["general"]["fecha_inicio"][:4])
    fin = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}
    trimestres = [f"{a}T{t}" for a in range(primero, hoy.year + 1) for t in fin if date(a, *fin[t]) + timedelta(days=60) <= hoy]
    anuales = [f"{a}A" for a in range(primero, hoy.year) if date(a, 12, 31) + timedelta(days=120) <= hoy]
    return anuales, trimestres


def actualizar_cobertura(con):
    anuales, trimestres = periodos_exigibles()
    with transaccion(con):
        for e in empresas(con):
            def guardar(tipo, desde, hasta, n, faltan):
                estado = "SIN DATOS" if not n else "INCOMPLETA" if faltan else "COMPLETA"
                con.execute("INSERT OR REPLACE INTO cobertura_historica_empresas VALUES (?,?,?,?,?,?,?,?)",
                            (e["id_empresa"], tipo, desde, hasta, n, ", ".join(faltan) or None, estado, ahora()))
            for tipo, exigidos, frec in (("EEFF_ANUAL", anuales, "ANUAL"), ("EEFF_TRIMESTRAL", trimestres, "TRIMESTRAL")):
                hay = {x[0] for x in con.execute("SELECT DISTINCT id_periodo FROM smv_presentaciones WHERE id_empresa=? AND base=? AND frecuencia=?",
                                                 (e["id_empresa"], e["base_principal"], frec))}
                guardar(tipo, min(hay, default=None), max(hay, default=None), len(hay), [p for p in exigidos if p not in hay])
            for tipo, sql, clave in (
                    ("PRECIOS", "SELECT min(fecha), max(fecha), count(*) FROM fact_precios WHERE hubo_negociacion=1 AND id_activo=?", "id_activo"),
                    ("DIVIDENDOS", "SELECT min(fecha_corte), max(fecha_corte), count(*) FROM fact_dividendos WHERE id_activo=?", "id_activo"),
                    ("HECHOS_IMPORTANCIA", "SELECT min(fecha_publicacion), max(fecha_publicacion), count(*) FROM fact_eventos_corporativos WHERE id_empresa=?", "id_empresa"),
                    ("CIIU", "SELECT min(periodo), max(periodo), count(*) FROM sunat_contribuyentes WHERE ciiu_rev4 IS NOT NULL AND ruc=?", "ruc")):
                guardar(tipo, *con.execute(sql, (e[clave],)).fetchone(), [])


def resumen_cobertura(con):
    anuales, trimestres = periodos_exigibles()
    salida = []
    for e in empresas(con):
        c = {x["tipo_informacion"]: x for x in con.execute("SELECT * FROM cobertura_historica_empresas WHERE id_empresa=?", (e["id_empresa"],))}
        if not c:
            continue
        pendiente = [t for t in ("PRECIOS", "DIVIDENDOS", "HECHOS_IMPORTANCIA") if c[t]["estado"] == "SIN DATOS"]
        if c["CIIU"]["estado"] == "SIN DATOS":
            pendiente.append("CIIU" if e["ruc"] else "sin RUC (emisor extranjero)")
        for t in ("EEFF_ANUAL", "EEFF_TRIMESTRAL"):
            if c[t]["faltantes"]:
                f = c[t]["faltantes"].split(", ")
                pendiente.append(f"{t}: " + ("todo" if not c[t]["registros"] else ", ".join(f[:4]) + (f" y {len(f) - 4} más" if len(f) > 4 else "")))
        sin_balance = [x[0] for x in con.execute("SELECT id_periodo FROM v_presentacion_vigente WHERE id_empresa=? AND base=? AND total_activo IS NULL ORDER BY 1",
                                                 (e["id_empresa"], e["base_principal"]))]
        if sin_balance:
            pendiente.append("balance vacío en la SMV: " + ", ".join(sin_balance))
        falta = lambda t: len(c[t]["faltantes"].split(", ")) if c[t]["faltantes"] else 0
        salida.append(dict(ticker=e["ticker"], empresa=e["nombre_comercial"], precios_desde=c["PRECIOS"]["desde"], precios_hasta=c["PRECIOS"]["hasta"],
                           anual=f"{len(anuales) - falta('EEFF_ANUAL')}/{len(anuales)}", trimestral=f"{len(trimestres) - falta('EEFF_TRIMESTRAL')}/{len(trimestres)}",
                           ultimo_trimestre=c["EEFF_TRIMESTRAL"]["hasta"], pendiente="; ".join(pendiente)))
    return salida
