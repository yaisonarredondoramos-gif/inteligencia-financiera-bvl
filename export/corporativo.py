"""Corporate_Financial_Intelligence.xlsx: lee la base ya calculada, no calcula indicadores."""
from statistics import median

from engines.corporate.indicadores import INDICADORES
from engines.corporate.motor import grupos_balance
from .excel import guardar
from .modelos import corporativo as hojas_modelos

ID, PER = ("id_empresa", 11, None), ("id_periodo", 11, None)
# Indicadores en que un valor mayor no es claramente mejor ni peor no llevan posición.
MAYOR_MEJOR = {"margen_bruto", "margen_operativo", "margen_ebitda", "margen_neto", "roa", "roe", "roic", "cobertura_intereses", "rotacion_activos",
               "flujo_operacion_ventas", "crecimiento_ventas", "fin_roa", "fin_roe", "fin_margen_neto", "fin_margen_intereses"}
MENOR_MEJOR = {"deuda_neta_ebitda", "ciclo_efectivo", "fin_eficiencia", "fin_costo_riesgo", "fin_cartera_atrasada"}


def _estados(con, tabla):
    """Filas del periodo de cada informe vigente, con el grupo del balance."""
    filas = con.execute(f"""SELECT f.* FROM {tabla} f JOIN v_presentacion_vigente p
            ON p.expediente = f.expediente AND p.id_empresa = f.id_empresa AND p.base = f.base AND p.frecuencia = f.frecuencia
        WHERE f.es_comparativo = 0 AND p.id_periodo = f.id_periodo
        ORDER BY f.id_empresa, f.id_periodo, f.estado_financiero, f.orden, f.tipo_monto""").fetchall()
    grupos = {}
    if tabla == "fact_balance":
        por_informe = {}
        for f in filas:
            por_informe.setdefault((f["id_empresa"], f["id_periodo"]), []).append(f)
        grupos = {k: grupos_balance(v) for k, v in por_informe.items()}
    for f in filas:
        base = (f["id_empresa"], f["id_periodo"], f["fecha_dato"], f["frecuencia"], f["base"])
        medio = (grupos[f["id_empresa"], f["id_periodo"]][f["orden"]],) if grupos else (f["estado_financiero"], f["tipo_monto"])
        yield (*base, *medio, f["orden"], f["seccion"], f["cuenta"], f["valor"], f["unidad"], f["moneda"], f["fecha_publicacion"],
               f["expediente"], f["estado_validacion"])


def _comparacion(con):
    datos = con.execute("""SELECT r.*, e.plan_cuentas, s.nombre AS sector FROM fact_ratios_financieros r JOIN dim_empresa e USING (id_empresa)
                           JOIN dim_sector s USING (id_sector) JOIN dim_indicador i USING (id_indicador)
                           WHERE r.valor IS NOT NULL AND i.unidad <> 'MILES' ORDER BY r.id_indicador, r.id_periodo, r.id_empresa""").fetchall()
    grupos = {}
    for d in datos:
        grupos.setdefault((d["id_indicador"], d["id_periodo"]), []).append(d)
    for (ind, per), g in grupos.items():
        for d in g:
            sector = [x["valor"] for x in g if x["sector"] == d["sector"]]
            todos = [x["valor"] for x in g]
            med = median(sector) if len(sector) > 1 else None
            posicion = None
            if ind in MAYOR_MEJOR:
                posicion = 1 + sum(x > d["valor"] for x in todos)
            elif ind in MENOR_MEJOR:
                posicion = 1 + sum(x < d["valor"] for x in todos)
            yield (d["id_empresa"], per, ind, d["sector"], d["valor"], med, d["valor"] - med if med is not None else None, len(sector),
                   median(todos), d["valor"] - median(todos), len(todos), posicion)


def exportar(con):
    if not con.execute("SELECT 1 FROM fact_ratios_financieros LIMIT 1").fetchone():
        raise RuntimeError("Todavía no hay indicadores calculados: ejecute --process")
    comunes = [ID, PER, ("fecha_dato", 12, "fecha"), ("frecuencia", 12, None), ("base", 13, None)]
    finales = [("orden", 8, "entero"), ("seccion", 28, None), ("cuenta", 55, None), ("valor", 16, "miles"), ("unidad", 12, None), ("moneda", 9, None),
               ("fecha_publicacion", 17, "fecha"), ("expediente", 13, None), ("estado_validacion", 16, None)]
    flujo = [*comunes, ("estado_financiero", 24, None), ("tipo_monto", 13, None), *finales]
    grupo = {i.id: i.grupo for i in INDICADORES}
    hojas = [
        ("Empresas", [ID, ("ticker", 11, None), ("empresa", 24, None), ("razon_social", 45, None), ("ruc", 13, None), ("sector", 24, None), ("ciiu_rev4", 11, None),
                      ("plan_cuentas", 13, None), ("base_principal", 15, None), ("moneda_eeff", 12, None)],
         con.execute("SELECT e.id_empresa, a.ticker, e.nombre_comercial, e.razon_social, e.ruc, s.nombre, e.ciiu_rev4, e.plan_cuentas, e.base_principal, e.moneda_eeff "
                     "FROM dim_muestra_empresas m JOIN dim_empresa e USING (id_empresa) JOIN dim_sector s USING (id_sector) "
                     "JOIN dim_activo_financiero a ON a.id_activo=m.id_activo WHERE m.en_muestra=1 ORDER BY 1")),
        ("Periodos", [PER, ("anio", 8, "entero"), ("tipo", 12, None), ("trimestre", 10, "entero"), ("fecha_inicio", 12, "fecha"), ("fecha_fin", 12, "fecha")],
         con.execute("SELECT * FROM dim_periodo WHERE id_periodo IN (SELECT id_periodo FROM fact_ratios_financieros) ORDER BY 1")),
        ("Indicadores", [("id_indicador", 26, None), ("indicador", 38, None), ("grupo", 18, None), ("unidad", 13, None), ("formula", 95, None), ("no_aplica_a", 13, None)],
         [(i["id_indicador"], i["nombre"], grupo[i["id_indicador"]], i["unidad"], i["formula"], i["no_aplica_a"])
          for i in con.execute("SELECT * FROM dim_indicador WHERE motor='CORPORATIVO' ORDER BY id_indicador") if i["id_indicador"] in grupo]),
        ("Ratios", [ID, PER, ("fecha_fin", 12, "fecha"), ("frecuencia", 12, None), ("id_indicador", 26, None), ("valor", 14, "decimal"), ("motivo_vacio", 50, None),
                    ("fecha_publicacion", 17, "fecha"), ("naturaleza_dato", 15, None), ("estado_validacion", 16, None)],
         con.execute("SELECT r.id_empresa, r.id_periodo, p.fecha_fin, p.tipo, r.id_indicador, r.valor, r.motivo_nulo, r.fecha_publicacion, r.naturaleza_dato, r.estado_validacion "
                     "FROM fact_ratios_financieros r JOIN dim_periodo p USING (id_periodo) ORDER BY 1, 2, 5")),
        ("Comparacion_Sectorial", [ID, PER, ("id_indicador", 26, None), ("sector", 24, None), ("valor", 14, "decimal"), ("mediana_sector", 15, "decimal"), ("diferencia_sector", 16, "decimal"),
                                   ("empresas_sector", 15, "entero"), ("mediana_muestra", 16, "decimal"), ("diferencia_muestra", 17, "decimal"), ("empresas_muestra", 16, "entero"), ("posicion", 9, "entero")],
         _comparacion(con)),
        ("Cuentas_Clave", [ID, PER, ("fecha_fin", 12, "fecha"), ("frecuencia", 12, None), ("concepto", 26, None), ("ventana", 10, None), ("valor", 16, "miles"), ("moneda", 9, None),
                           ("valor_pen", 16, "miles"), ("tipo_cambio", 12, "decimal"), ("fecha_publicacion", 17, "fecha"), ("estado_validacion", 16, None)],
         con.execute("SELECT c.id_empresa, c.id_periodo, p.fecha_fin, p.tipo, c.concepto, c.ventana, c.valor, c.moneda, c.valor_pen, c.tipo_cambio, c.fecha_publicacion, c.estado_validacion "
                     "FROM fact_cuentas_clave c JOIN dim_periodo p USING (id_periodo) ORDER BY 1, 2, 5")),
        ("Balance", [*comunes, ("grupo", 22, None), *finales], _estados(con, "fact_balance")),
        ("Resultados", flujo, _estados(con, "fact_resultados")),
        ("Flujos", flujo, _estados(con, "fact_flujo_efectivo")),
        *hojas_modelos(con),
    ]
    return guardar("Corporate_Financial_Intelligence.xlsx", hojas)
