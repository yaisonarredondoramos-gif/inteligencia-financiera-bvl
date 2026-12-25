"""Presupuesto de referencia: lo que se habría esperado con los informes trimestrales de los años anteriores.

Ventas = mismo trimestre del año anterior x (1 + crecimiento medio anual). Las demás líneas = ventas presupuestadas x su peso habitual
sobre las ventas de ese trimestre, así que el estado suma. No es el presupuesto oficial de ninguna empresa.
"""
from config import presupuesto
from database.db import transaccion
from forecasting.datos import empresas
from . import ADICIONALES, LINEAS, UTILIDADES

TRIMESTRES = (1, 2, 3, 4)
DESCUADRE = "La suma de los trimestres difiere del informe anual en más de 2 % de las ventas"
RECLASIFICADO = "La empresa cambió la presentación de cuentas ese año: compare con cautela"
# (línea, cuentas de la SMV, ¿obligatoria?)
CUENTAS = {
    "GENERAL": [("ventas", ("ingresos_de_actividades_ordinarias",), True), ("utilidad_bruta", ("ganancia_perdida_bruta",), True),
                ("gastos_ventas", ("gastos_de_ventas_y_distribucion",), False), ("gastos_administracion", ("gastos_de_administracion",), False),
                ("utilidad_operativa", ("ganancia_perdida_operativa", "ganancia_perdida_por_actividades_de_operacion"), True),
                ("utilidad_antes_impuestos", ("ganancia_perdida_antes_de_impuestos",), True), ("utilidad_neta", ("ganancia_perdida_neta_del_ejercicio",), True)],
    "FINANCIERO": [("ventas", ("ingresos_de_actividades_ordinarias",), True), ("utilidad_bruta", ("margen_bruto",), True),
                   ("gastos_ventas", ("provision_para_creditos",), False), ("gastos_administracion", ("gastos_de_administracion",), False),
                   ("utilidad_operativa", ("resultado_de_operacion",), True), ("utilidad_antes_impuestos", ("resultado_antes_de_impuesto_a_las_ganancias",), True),
                   ("utilidad_neta", ("resultado_neto_del_ejercicio",), True)]}


DEPRECIACION = "depreciacion_amortizacion_y_agotamiento"


def estado(cuentas, plan, depreciacion=None):
    """Líneas de un trimestre a partir de {cuenta: importe}, o None si falta una obligatoria. Lo no detallado queda en «otros»."""
    s = {}
    for linea, nombres, obligatoria in CUENTAS[plan]:
        v = next((cuentas[n] for n in nombres if cuentas.get(n) is not None), None)
        if v is None and obligatoria:
            return None
        s[linea] = v or 0.0
    s["costo"] = s["utilidad_bruta"] - s["ventas"]
    s["otros_operativos"] = s["utilidad_operativa"] - s["utilidad_bruta"] - s["gastos_ventas"] - s["gastos_administracion"]
    s["financieros_otros"] = s["utilidad_antes_impuestos"] - s["utilidad_operativa"]
    s["impuestos_otros"] = s["utilidad_neta"] - s["utilidad_antes_impuestos"]
    s["depreciacion"] = depreciacion
    s["ebitda"] = None if depreciacion is None else s["utilidad_operativa"] + depreciacion
    return {x: s[x] for x in LINEAS}


def _depreciacion(con, e):
    """{(año, trimestre, año del informe): importe del trimestre}. El flujo de efectivo es acumulado: se resta el trimestre previo."""
    if e["plan_cuentas"] != "GENERAL":
        return {}           # en un banco el EBITDA no tiene sentido
    acumulado = {(int(f[0][:4]), int(f[0][-1]), int(f[1][:4])): f[2] for f in con.execute(
        """SELECT f.id_periodo, p.id_periodo, f.valor FROM fact_flujo_efectivo f JOIN v_presentacion_vigente p
            ON p.expediente=f.expediente AND p.id_empresa=f.id_empresa AND p.base=f.base AND p.frecuencia=f.frecuencia
        WHERE f.id_empresa=? AND f.base=? AND f.moneda=? AND f.frecuencia='TRIMESTRAL' AND f.tipo_monto='ACUMULADO' AND f.cuenta_norm=? AND f.valor IS NOT NULL""",
        (e["id_empresa"], e["base_principal"], e["moneda_eeff"], DEPRECIACION))}
    return {(a, t, i): v - (0 if t == 1 else acumulado[a, t - 1, i]) for (a, t, i), v in acumulado.items() if t == 1 or (a, t - 1, i) in acumulado}


def publicados(con, e):
    """{(año, trimestre): {año del informe: líneas}}, trimestres sueltos en miles de la moneda de la empresa."""
    crudos = {}
    for f in con.execute("""SELECT f.id_periodo, f.cuenta_norm, f.valor, p.id_periodo informe FROM fact_resultados f JOIN v_presentacion_vigente p
            ON p.expediente=f.expediente AND p.id_empresa=f.id_empresa AND p.base=f.base AND p.frecuencia=f.frecuencia
        WHERE f.id_empresa=? AND f.base=? AND f.moneda=? AND f.frecuencia='TRIMESTRAL' AND f.estado_financiero='RESULTADOS' AND f.tipo_monto='ESPECIFICO'""",
                         (e["id_empresa"], e["base_principal"], e["moneda_eeff"])):
        crudos.setdefault((int(f["id_periodo"][:4]), int(f["id_periodo"][-1])), {}).setdefault(int(f["informe"][:4]), {})[f["cuenta_norm"]] = f["valor"]
    salida, deprec = {}, _depreciacion(con, e)
    for k, informes in crudos.items():
        for i, cuentas in informes.items():
            if (x := estado(cuentas, e["plan_cuentas"], deprec.get((*k, i)))) is not None:
                salida.setdefault(k, {})[i] = x
    return salida


def referencia(p, anio, base):
    """({trimestre: líneas}, None) o (None, motivo). Solo mira informes de años anteriores a `anio`."""
    h = {}
    for a in range(anio - base - 1, anio):
        for t in TRIMESTRES:
            versiones = {i: x for i, x in p.get((a, t), {}).items() if i < anio}
            if not versiones:
                return None, f"Falta el trimestre {a}T{t} en la moneda de la empresa"
            h[a, t] = versiones[max(versiones)]         # la última corrección conocida entonces
    total = lambda a: sum(h[a, t]["ventas"] for t in TRIMESTRES)
    if any(h[a, t]["ventas"] <= 0 for a, t in h):
        return None, "Hay trimestres sin ventas positivas"
    crecimiento = (total(anio - 1) / total(anio - base - 1)) ** (1 / base) - 1
    salida = {}
    for t in TRIMESTRES:
        ventas, usados = h[anio - 1, t]["ventas"] * (1 + crecimiento), [h[a, t] for a in range(anio - base, anio)]
        salida[t] = {x: None if any(u[x] is None for u in usados) else ventas * sum(u[x] for u in usados) / sum(u["ventas"] for u in usados) for x in LINEAS}
    return salida, None


def reclasificado(p, anio):
    """True si los informes del año corrigieron en más de 1 % de las ventas lo publicado un año antes: real y presupuesto no miden igual."""
    for t in TRIMESTRES:
        x = p.get((anio - 1, t), {})
        if anio - 1 in x and anio in x and any(abs(x[anio - 1][c] - x[anio][c]) > 0.01 * abs(x[anio - 1]["ventas"]) for c in ("ventas", *UTILIDADES) if c not in ADICIONALES):
            return True
    return False


def _descuadre(con, e, anio, trimestres):
    """True si los cuatro trimestres publicados no suman lo del informe anual (que puede traer ajustes de auditoría)."""
    anual = dict(con.execute("SELECT concepto, valor FROM fact_cuentas_clave WHERE id_empresa=? AND id_periodo=? AND base=? AND moneda=?",
                             (e["id_empresa"], f"{anio}A", e["base_principal"], e["moneda_eeff"])).fetchall())
    return bool(anual.get("ventas")) and all(x["ventas"] is not None for x in trimestres) and any(
        c in anual and abs(sum(x[c] for x in trimestres) - anual[c]) > 0.02 * abs(anual["ventas"]) for c in ("ventas", "utilidad_operativa", "utilidad_neta"))


def calcular(con):
    base = presupuesto()["anios_base"]
    filas, sin_base, vacio = [], 0, dict.fromkeys(LINEAS)
    for e in empresas(con):
        p = publicados(con, e)
        if not p:
            continue
        real = lambda a, t: p.get((a, t), {}).get(a) or vacio          # como se publicó ese mismo año
        ultimo = max(a for a, _ in p)
        # El presupuesto del año siguiente aparece cuando ya se publicó el cuarto trimestre.
        for anio in range(min(a for a, _ in p) + base + 1, ultimo + 1 + (real(ultimo, 4) is not vacio)):
            r, motivo = referencia(p, anio, base)
            sin_base += r is None
            avisos = [motivo] if motivo else []
            avisos += [RECLASIFICADO] if reclasificado(p, anio) else []
            avisos += [DESCUADRE] if _descuadre(con, e, anio, [real(anio, t) for t in TRIMESTRES]) else []
            nota = ". ".join(avisos) or None
            for t in TRIMESTRES:
                tc = 1.0 if e["moneda_eeff"] == "PEN" else con.execute(
                    "SELECT avg(valor) FROM fact_tipo_cambio WHERE id_serie='PD04638PD' AND fecha BETWEEN ? AND date(?, '+3 months', '-1 day')",
                    (f"{anio}-{3 * t - 2:02d}-01",) * 2).fetchone()[0]
                for c in LINEAS:
                    filas.append((e["id_empresa"], anio, t, c, r and r[t][c], real(anio, t)[c], real(anio - 1, t)[c], e["moneda_eeff"], tc, f"{anio - 1}T4", "ESTIMADO", nota))
    if not filas:
        raise RuntimeError("No hay estados financieros suficientes para calcular el presupuesto de referencia")
    with transaccion(con):
        con.execute("DELETE FROM fact_presupuesto")
        con.executemany(f"INSERT INTO fact_presupuesto VALUES ({','.join('?' * 12)})", filas)
    return dict(calculados=len({(f[0], f[1]) for f in filas if f[4] is not None}), sin_base=sin_base, desde=min(f[1] for f in filas), hasta=max(f[1] for f in filas))


def entidades(con):
    """Lo calculado, en la estructura común que usan el Excel y el tablero."""
    info = {e["id_empresa"]: e for e in empresas(con)}
    sectores = dict(con.execute("SELECT id_sector, nombre FROM dim_sector").fetchall())
    salida = {}
    for f in con.execute("SELECT * FROM fact_presupuesto ORDER BY id_empresa, anio, trimestre"):
        e = info.get(f["id_empresa"])
        if e is None:
            continue
        x = salida.setdefault(f["id_empresa"], dict(id=f["id_empresa"], nombre=e["nombre_comercial"], sector=sectores[e["id_sector"]], moneda=f["moneda"], unidad="miles", plan=e["plan_cuentas"], notas={}, datos={}, tc={}))
        q = x["datos"].setdefault(f["anio"], {}).setdefault(f["trimestre"], dict(presupuesto={}, real={}, anterior={}))
        q["presupuesto"][f["concepto"]], q["real"][f["concepto"]], q["anterior"][f["concepto"]] = f["presupuesto"], f["real"], f["anio_anterior"]
        x["tc"].setdefault(f["anio"], {})[f["trimestre"]] = f["tipo_cambio"]
        if f["nota"]:
            x["notas"][f["anio"]] = f["nota"]
    return list(salida.values())
