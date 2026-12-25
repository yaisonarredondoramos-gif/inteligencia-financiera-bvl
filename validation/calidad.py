"""Controles de calidad sobre la base ya publicada (comando --validate)."""
import csv
import json
import random
from datetime import date, datetime

from config import RAIZ, ajustes
from connectors import CONECTORES
from database.db import CLAVES
from extraction.http import leer_original
from .cobertura import actualizar_cobertura
from .reglas import validar

HECHOS = ("fact_balance", "fact_resultados", "fact_flujo_efectivo", "fact_precios", "fact_volumen", "fact_macro", "fact_tasas", "fact_tipo_cambio",
          "fact_dividendos", "fact_eventos_corporativos")


def _contraste_con_originales(con, muestra):
    """Reinterpreta originales al azar y compara valor por valor con la base."""
    ids = [x[0] for x in con.execute("SELECT id_extraccion FROM log_extraccion WHERE tipo NOT LIKE '%_descartado'")]
    conectores, revisados = {c.fuente: c() for c in CONECTORES.values()}, 0
    for i in random.sample(ids, min(muestra, len(ids))):
        x = con.execute("SELECT * FROM log_extraccion WHERE id_extraccion=?", (i,)).fetchone()
        for tabla, f in conectores[x["id_fuente"]].interpretar(x["tipo"], json.loads(x["parametros_json"]), leer_original(x["archivo_original"])):
            f, _ = validar(tabla, f)
            if f is None:
                continue
            k = CLAVES[tabla]
            b = con.execute(f"SELECT * FROM {tabla} WHERE {' AND '.join(c + '=?' for c in k)}", [f[c] for c in k]).fetchone()
            revisados += 1
            if b is None:
                yield "ERROR", f"{tabla} {[f[c] for c in k]}", "Está en el original y no en la base"
            elif b["id_extraccion"] == i:       # si otra extracción posterior lo actualizó, no es comparable
                malos = [c for c, v in f.items() if v is not None and b[c] != v]
                if malos:
                    yield "ERROR", f"{tabla} {[f[c] for c in k]}", f"Difiere del original en {malos}"
    yield "INFO", "contraste", f"{revisados} registros comparados con sus originales"


def controles(con, muestra=40):
    hoy = date.today()
    actualizar_cobertura(con)
    if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        yield "integridad", "ERROR", "base", "PRAGMA integrity_check falló"
    for x in con.execute("PRAGMA foreign_key_check").fetchall():
        yield "integridad", "ERROR", x[0], f"Referencia rota hacia {x[2]}"
    for t in HECHOS:
        n = con.execute(f"SELECT count(*) FROM {t} WHERE id_extraccion IS NULL").fetchone()[0]
        if n:
            yield "trazabilidad", "ERROR", t, f"{n} filas sin extracción de origen"
    for x in con.execute("""SELECT id_empresa, base, frecuencia, id_periodo, count(*) n FROM smv_presentaciones
                            GROUP BY 1,2,3,4 HAVING n > 1"""):
        yield "duplicados", "INFO", f"{x[0]} {x[1]} {x[2]} {x[3]}", f"{x[4]} presentaciones; se usa la más reciente"
    for x in con.execute("SELECT * FROM smv_presentaciones WHERE estado_validacion='OBSERVADO'"):
        yield "cuadre contable", "AVISO", f"{x['id_empresa']} {x['id_periodo']} exp. {x['expediente']}", (f"Activo {x['total_activo']} frente a {x['total_pasivo_patrimonio']}"
               if x["total_activo"] else "El informe no trae el total del activo")
    for x in con.execute("""SELECT e.nombre_comercial, p.id_periodo, p.moneda, e.moneda_eeff FROM smv_presentaciones p JOIN dim_empresa e USING (id_empresa)
                            WHERE p.moneda <> e.moneda_eeff"""):
        yield "moneda", "AVISO", f"{x[0]} {x[1]}", f"Reporta en {x[2]}, se esperaba {x[3]}"
    for x in con.execute("""SELECT * FROM (SELECT e.nombre_comercial n, id_periodo p, moneda, total_activo t,
                              lag(total_activo) OVER w a, lag(moneda) OVER w m FROM v_presentacion_vigente JOIN dim_empresa e USING (id_empresa)
                              WHERE frecuencia='TRIMESTRAL' WINDOW w AS (PARTITION BY id_empresa, base ORDER BY id_periodo))
                            WHERE m = moneda AND (t > 2 * a OR t < 0.5 * a)"""):
        yield "cambio anormal", "AVISO", f"{x['n']} {x['p']}", f"El activo pasa de {x['a']:.0f} a {x['t']:.0f} miles de {x['moneda']}"
    for x in con.execute("""SELECT e.nombre_comercial, a.id_periodo, a.total_activo, t.total_activo FROM v_presentacion_vigente a
                            JOIN v_presentacion_vigente t ON t.id_empresa=a.id_empresa AND t.base=a.base AND t.frecuencia='TRIMESTRAL'
                                 AND t.id_periodo = substr(a.id_periodo,1,4)||'T4' JOIN dim_empresa e ON e.id_empresa=a.id_empresa
                            WHERE a.frecuencia='ANUAL' AND a.moneda=t.moneda AND abs(a.total_activo/t.total_activo-1) > 0.01"""):
        yield "anual frente a T4", "AVISO", f"{x[0]} {x[1]}", f"Activo auditado {x[2]:.0f} frente a {x[3]:.0f} del cuarto trimestre"
    for x in con.execute("SELECT ticker, fecha, cierre_anterior, cierre, minimo, maximo FROM fact_precios JOIN dim_activo_financiero USING (id_activo) WHERE estado_validacion='OBSERVADO'"):
        if x[2] and abs(x[3] / x[2] - 1) > ajustes()["validacion"]["salto_precio"]:
            yield "salto de precio", "AVISO", f"{x[0]} {x[1]}", f"De {x[2]} a {x[3]}: revisar evento corporativo"
        else:
            yield "cierre fuera de rango", "AVISO", f"{x[0]} {x[1]}", f"Cierre {x[3]} fuera del mínimo {x[4]} y máximo {x[5]} del día"
    for x in con.execute("SELECT e.nombre_comercial, c.tipo_informacion, c.estado, c.faltantes FROM cobertura_historica_empresas c JOIN dim_empresa e USING (id_empresa) WHERE c.estado <> 'COMPLETA'"):
        yield "faltantes", "AVISO", f"{x[0]} {x[1]}", x[3] or x[2]
    for x in con.execute("SELECT * FROM dim_serie").fetchall():
        u = con.execute(f"SELECT max(fecha) FROM {x['tabla']} WHERE id_serie=?", (x["id_serie"],)).fetchone()[0]
        if not u or (hoy - date.fromisoformat(u)).days > x["dias_vigencia"]:
            yield "desactualizado", "AVISO", x["nombre"], f"Último dato: {u or 'ninguno'}"
    for x in con.execute("""SELECT a.ticker, max(p.fecha) FROM dim_muestra_empresas m JOIN dim_activo_financiero a USING (id_activo)
                            LEFT JOIN fact_precios p USING (id_activo) WHERE m.en_muestra=1 GROUP BY 1"""):
        if not x[1] or (hoy - date.fromisoformat(x[1])).days > 7:
            yield "desactualizado", "AVISO", x[0], f"Último precio: {x[1] or 'ninguno'}"
    n = con.execute("SELECT count(*) FROM stg_registros WHERE estado='RECHAZADO'").fetchone()[0]
    if n:
        yield "rechazados", "AVISO", "stg_registros", f"{n} registros rechazados, con su motivo"
    for nivel, entidad, mensaje in _contraste_con_originales(con, muestra):
        yield "original frente a base", nivel, entidad, mensaje


def ejecutar(con):
    filas = list(controles(con))
    ruta = RAIZ / "reports" / f"calidad_{datetime.now():%Y%m%d_%H%M%S}.csv"
    with open(ruta, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["control", "nivel", "entidad", "mensaje"])
        w.writerows(filas)
    return filas, ruta
