"""Motor 1: cuentas clave e indicadores financieros. Solo lee estados financieros y tipo de cambio."""
import re

from config import plan_cuentas
from database.db import transaccion
from .indicadores import INDICADORES, SinDato

TABLAS = {"SITUACION_FINANCIERA": "fact_balance", "RESULTADOS": "fact_resultados", "FLUJO_EFECTIVO": "fact_flujo_efectivo"}
CORTES = [("ACTIVO_CORRIENTE", r"total_activos?_corrientes?"), ("ACTIVO_NO_CORRIENTE", r"total_activos?_no_corrientes?"),
          ("TOTAL_ACTIVO", r"total_(de_)?activos?"), ("PASIVO_CORRIENTE", r"total_pasivos?_corrientes?"),
          ("PASIVO_NO_CORRIENTE", r"total_pasivos?_no_corrientes?"), ("TOTAL_PASIVO", r"total_pasivos?"),
          ("PATRIMONIO", r"total_pasivos?_y_patrimonio")]

LINEAS = {"ingresos_de_actividades_ordinarias": "ventas", "ganancia_perdida_bruta": "bruta", "margen_bruto": "bruta",
          "ganancia_perdida_operativa": "operativa", "ganancia_perdida_por_actividades_de_operacion": "operativa", "resultado_de_operacion": "operativa",
          "ganancia_perdida_neta_del_ejercicio": "neta", "resultado_neto_del_ejercicio": "neta"}


def grupos_balance(filas):
    """{orden: grupo} según la posición de cada cuenta respecto de los totales del balance."""
    cortes = []
    for grupo, patron in CORTES:
        o = [f["orden"] for f in filas if re.fullmatch(patron, f["cuenta_norm"])]
        if o:
            cortes.append((min(o), grupo))
    salida = {}
    for f in filas:
        if f["cuenta_norm"].startswith(("cuentas_contingentes", "cuentas_de_orden")):
            salida[f["orden"]] = "CUENTAS_DE_ORDEN"
        else:
            salida[f["orden"]] = next((g for o, g in sorted(cortes) if f["orden"] <= o), "PATRIMONIO")
    return salida


class Informe:
    """Una presentación: conceptos del periodo y del comparativo incluido en ella."""

    def __init__(self, con, p, plan):
        self.p, self.valores, self.motivos = p, {}, {}
        for estado, conceptos in plan.items():
            filas = con.execute(f"SELECT * FROM {TABLAS[estado]} WHERE expediente=? AND id_empresa=? AND base=? AND frecuencia=? AND estado_financiero=? "
                                "AND unidad='MILES' AND tipo_monto <> 'ESPECIFICO'", (p["expediente"], p["id_empresa"], p["base"], p["frecuencia"], estado)).fetchall()
            grupos = grupos_balance(filas) if estado == "SITUACION_FINANCIERA" else {}
            for per in {f["id_periodo"] for f in filas}:
                propias = [f for f in filas if f["id_periodo"] == per]
                for concepto, regla in conceptos.items():
                    v = self._buscar(propias, grupos, regla)
                    if v is not None:
                        self.valores[per, concepto] = v

    @staticmethod
    def _buscar(filas, grupos, regla):
        for nombre in regla.get("cuentas") or [None]:
            hallado = [f["valor"] for f in filas if (f["cuenta_norm"] == nombre if nombre else re.search(regla["patron"], f["cuenta_norm"]))
                       and ("grupo" not in regla or grupos[f["orden"]] in regla["grupo"])]
            if len(hallado) > 1 and not regla.get("sumar"):
                raise ValueError(f"Cuenta repetida dentro del mismo grupo: {nombre or regla['patron']}")
            if hallado:
                return sum(hallado)
        return 0.0 if regla["vacio"] == "cero" else None

    def valor(self, concepto, periodo=None):
        v = self.valores.get((periodo or self.p["id_periodo"], concepto))
        if v is None:
            raise SinDato(f"La SMV no informa: {concepto.replace('_', ' ')}")
        return v


def _anterior(periodo):
    return f"{int(periodo[:4]) - 1}{periodo[4:]}"


class Empresa:
    def __init__(self, con, e, plan):
        self.e, self.saldos = e, set(plan["SITUACION_FINANCIERA"])
        self.reclasificado = self._reclasificados(con)
        self.informes = {p["id_periodo"]: Informe(con, p, plan) for p in con.execute(
            "SELECT * FROM v_presentacion_vigente WHERE id_empresa=? AND base=?", (e["id_empresa"], e["base_principal"]))}

    def _reclasificados(self, con):
        """Años en que la suma de los trimestres publicados no da el acumulado: la empresa movió importes de lugar."""
        filas = con.execute(f"""SELECT id_periodo, tipo_monto, cuenta_norm, valor FROM v_eeff_vigente WHERE id_empresa=? AND base=?
            AND frecuencia='TRIMESTRAL' AND estado_financiero='RESULTADOS' AND cuenta_norm IN ({','.join('?' * len(LINEAS))})""",
            (self.e["id_empresa"], self.e["base_principal"], *LINEAS)).fetchall()
        suma, cierre = {}, {}
        for f in filas:
            k = f["id_periodo"][:4], LINEAS[f["cuenta_norm"]]
            if f["tipo_monto"] == "ESPECIFICO":
                suma[k] = suma.get(k, 0) + f["valor"]
            elif f["id_periodo"].endswith("T4"):
                cierre[k] = f["valor"]
        return {a for (a, linea), v in cierre.items() if abs(v - suma.get((a, linea), 0)) > 0.01 * abs(cierre.get((a, "ventas"), v))}

    def informe(self, periodo, moneda=None):
        i = self.informes.get(periodo)
        if i is None:
            raise SinDato(f"Falta el informe {periodo}")
        if moneda and i.p["moneda"] != moneda:
            raise SinDato(f"El informe {periodo} está en otra moneda")
        return i

    def _uno(self, concepto, periodo):
        """Saldo a la fecha, o flujo de los 12 meses que terminan en el periodo."""
        actual = self.informe(periodo)
        if concepto in self.saldos or periodo.endswith("A") or periodo.endswith("T4"):
            return actual.valor(concepto)
        moneda, previo = actual.p["moneda"], _anterior(periodo)
        cierre = self.informe(previo[:4] + "T4", moneda).valor(concepto)
        # El tramo que se descuenta debe medir lo mismo que el cierre del año anterior.
        descuento = actual.valor(concepto, previo) if previo[:4] in self.reclasificado else self.informe(previo, moneda).valor(concepto)
        return actual.valor(concepto) + cierre - descuento

    def comparable(self, periodo):
        """False si los 12 meses o la comparación anual unen cifras de antes y después de una reclasificación."""
        if periodo.endswith("A"):
            return True
        previo = _anterior(periodo)
        if previo[:4] in self.reclasificado:
            return False
        for linea in ("ventas", "utilidad_bruta", "margen_bruto", "utilidad_operativa", "utilidad_neta"):
            try:
                diferencia = self.informe(previo).valor(linea) - self.informe(periodo).valor(linea, previo)
                if abs(diferencia) > 0.01 * abs(self.informe(previo).valor("ventas")):
                    return False
            except SinDato:
                continue
        return True

    def valor(self, concepto, periodo):
        if concepto in ("utilidad_atribuible", "patrimonio_atribuible"):
            # En estados individuales no existe la porción de la controladora: se usa el total.
            particular, total = {"utilidad_atribuible": ("utilidad_controladora", "utilidad_neta"),
                                 "patrimonio_atribuible": ("patrimonio_controladora", "patrimonio_total")}[concepto]
            return self._uno(total if self.e["base_principal"] == "INDIVIDUAL" else particular, periodo)
        return self._uno(concepto, periodo)

    def hace_un_anio(self, concepto, periodo):
        previo = _anterior(periodo)
        if periodo.endswith("A"):       # el comparativo del propio informe recoge las reexpresiones
            nombre = concepto
            if concepto == "patrimonio_atribuible":
                nombre = "patrimonio_total" if self.e["base_principal"] == "INDIVIDUAL" else "patrimonio_controladora"
            return self.informe(periodo).valor(nombre, previo)
        self.informe(previo, self.informe(periodo).p["moneda"])
        return self.valor(concepto, previo)


def _tasa(anio, tasas):
    return tasas[str(max(int(a) for a in tasas if int(a) <= max(anio, min(map(int, tasas)))))]


def _cambio(con, periodo, saldo):
    fin = con.execute("SELECT fecha_fin FROM dim_periodo WHERE id_periodo=?", (periodo,)).fetchone()[0]
    if saldo:
        return con.execute("SELECT valor FROM fact_tipo_cambio WHERE id_serie='PD04638PD' AND fecha<=? ORDER BY fecha DESC LIMIT 1", (fin,)).fetchone()[0]
    return con.execute("SELECT avg(valor) FROM fact_tipo_cambio WHERE id_serie='PD04638PD' AND fecha<=? AND fecha>date(?, '-1 year')", (fin, fin)).fetchone()[0]


def calcular(con):
    """Recalcula todo desde los estados vigentes. Devuelve (cuentas, indicadores, vacios)."""
    planes = plan_cuentas()
    cuentas, ratios, cambios = [], [], {}
    for e in con.execute("SELECT e.* FROM dim_empresa e JOIN dim_muestra_empresas m USING (id_empresa) WHERE m.en_muestra=1 ORDER BY 1").fetchall():
        emp = Empresa(con, e, planes[e["plan_cuentas"]])
        conceptos = [c for estado in planes[e["plan_cuentas"]].values() for c in estado]
        for per, inf in sorted(emp.informes.items()):
            comun = (e["id_empresa"], per, e["base_principal"])
            estado = inf.p["estado_validacion"] if emp.comparable(per) else "OBSERVADO"
            moneda = inf.p["moneda"]
            for c in conceptos:
                try:
                    valor = emp.valor(c, per)
                except SinDato:
                    continue
                saldo = c in emp.saldos
                if (per, saldo) not in cambios:
                    cambios[per, saldo] = _cambio(con, per, saldo)
                tc = 1.0 if moneda == "PEN" else cambios[per, saldo]
                # Si la moneda declarada es dudosa no se convierte.
                en_pen = valor * tc if moneda == e["moneda_eeff"] else None
                cuentas.append((*comun, c, "SALDO" if saldo else "12 MESES", valor, moneda, en_pen, tc if en_pen is not None else None,
                                inf.p["fecha_publicacion"], "CALCULADO", estado))
            v = lambda c: emp.valor(c, per)
            a = lambda c: emp.hace_un_anio(c, per)
            m = lambda c: (v(c) + a(c)) / 2
            tasa = _tasa(int(per[:4]), planes["tasa_impuesto"])
            for i in INDICADORES:
                if i.plan != e["plan_cuentas"]:
                    continue
                try:
                    valor, motivo = i.calcular(v, m, a, tasa), None
                except SinDato as x:
                    valor, motivo = None, str(x)
                ratios.append((*comun, i.id, valor, motivo, inf.p["fecha_publicacion"], "CALCULADO", estado))
    if not ratios:
        raise RuntimeError("No hay estados financieros cargados: ejecute primero --update smv")
    with transaccion(con):
        con.executemany("INSERT INTO dim_indicador (id_indicador,nombre,motor,unidad,formula,no_aplica_a) VALUES (?,?,'CORPORATIVO',?,?,?) "
                        "ON CONFLICT(id_indicador) DO UPDATE SET nombre=excluded.nombre, unidad=excluded.unidad, formula=excluded.formula, no_aplica_a=excluded.no_aplica_a",
                        [(i.id, i.nombre, i.unidad, i.formula, "FINANCIERO" if i.plan == "GENERAL" else "GENERAL") for i in INDICADORES])
        con.execute("DELETE FROM fact_cuentas_clave")
        con.execute("DELETE FROM fact_ratios_financieros")
        con.executemany(f"INSERT INTO fact_cuentas_clave VALUES ({','.join('?' * 12)})", cuentas)
        con.executemany("INSERT INTO fact_ratios_financieros (id_empresa,id_periodo,base,id_indicador,valor,motivo_nulo,fecha_publicacion,naturaleza_dato,estado_validacion) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", ratios)
    return len(cuentas), sum(r[4] is not None for r in ratios), sum(r[4] is None for r in ratios)
