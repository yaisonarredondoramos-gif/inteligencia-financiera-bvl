"""Presupuesto contra real: Excel y tablero (una página que se abre con doble clic). Sirve para la referencia calculada y para el presupuesto propio."""
import json
import os
from datetime import date
from pathlib import Path
from statistics import median

from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font, PatternFill

from config import presupuesto
from engines.budget import DESFAVORABLE, EN_LINEA, FAVORABLE, INFORMATIVO, LINEAS, UTILIDADES, ADICIONALES, comparar, motor, nombres, propio
from engines import credit
from engines.credit import motor as credito
from . import excel, web

LIBRO, TABLERO = "Presupuesto_vs_Real.xlsx", "Tablero_Presupuesto.html"
PRINCIPALES = ("ventas", "utilidad_operativa", "utilidad_neta")
COLUMNAS = [("empresa", 22, None), ("sector", 20, None), ("anio", 8, "entero"), ("periodo", 11, None), ("linea", 30, None), ("moneda", 9, None), ("unidad", 10, None),
            ("presupuesto", 16, "miles"), ("real", 16, "miles"), ("diferencia", 16, "miles"), ("diferencia_pct", 15, "pct"), ("estado", 16, None),
            ("diferencia_soles", 17, "miles"), ("anio_anterior", 16, "miles"), ("nota", 70, None)]


def _fila(x, anio, periodo, trimestres, linea, tolerancia):
    """Suma los trimestres indicados. Presupuesto y real siempre cubren los mismos trimestres."""
    q = [x["datos"][anio][t] for t in trimestres]
    suma = lambda b: None if not q or any(i[b][linea] is None for i in q) else sum(i[b][linea] for i in q)
    p, r, a = suma("presupuesto"), suma("real"), suma("anterior")
    d, pct, estado = comparar(p, r, tolerancia, utilidad=linea in UTILIDADES)
    if linea == "depreciacion" and estado:
        estado = INFORMATIVO
    if estado is None:
        estado = "SIN DATO REAL" if not q or any(i["real"]["ventas"] is None for i in q) else "NO INFORMADO"
    tc = [x["tc"][anio][t] for t in trimestres]
    soles = None if d is None or not all(tc) else sum((i["real"][linea] - i["presupuesto"][linea]) * c for i, c in zip(q, tc))
    return (x["nombre"], x["sector"], anio, periodo, nombres(x["plan"])[linea], x["moneda"], x["unidad"], p, r, d, pct, estado, soles, a, x["notas"].get(anio))


def con_real(x, anio):
    return [t for t in (1, 2, 3, 4) if x["datos"][anio][t]["real"]["ventas"] is not None]


def filas(entidades, tolerancia):
    """(resumen del último año, acumulado por año, por trimestre)."""
    resumen, anual, trimestral = [], [], []
    for x in entidades:
        ultimo = max((a for a in x["datos"] if con_real(x, a)), default=None)
        for anio in x["datos"]:
            hay = con_real(x, anio)
            seguidos = [t for t in hay if hay[:t] == list(range(1, t + 1))]
            for linea in LINEAS:
                if seguidos:
                    f = _fila(x, anio, "AÑO" if len(seguidos) == 4 else f"T1-T{seguidos[-1]}" if len(seguidos) > 1 else "T1", seguidos, linea, tolerancia)
                    anual.append(f)
                    if anio == ultimo and (linea in PRINCIPALES or (linea == "ebitda" and f[8] is not None)):
                        resumen.append(f)
                trimestral += [_fila(x, anio, f"T{t}", [t], linea, tolerancia) for t in (1, 2, 3, 4)]
    return resumen, anual, trimestral


def precision(entidades):
    """¿La referencia se acerca más a lo real que repetir el año anterior? Solo años con cuatro trimestres."""
    for linea in PRINCIPALES:
        casos = []
        for x in entidades:
            for anio, d in x["datos"].items():
                v = [[d[t][b][linea] for t in d] for b in ("presupuesto", "real", "anterior")]
                if all(i is not None for b in v for i in b) and sum(v[1]):
                    casos.append([sum(b) for b in v])
        if casos:
            yield (LINEAS[linea], len(casos), median(abs(p - r) / abs(r) for p, r, _ in casos), median(abs(a - r) / abs(r) for _, r, a in casos),
                   sum(abs(p - r) < abs(a - r) for p, r, a in casos) / len(casos))


def _colores(libro):
    for h in libro:
        encabezados = {c.value: c.column_letter for c in h[1]}
        if (e := encabezados.get("estado")) and h.max_row > 1:
            for estado, letra, fondo in ((FAVORABLE, "0B5D3B", "D6F2E0"), (DESFAVORABLE, "9A3412", "FDE3D3"), (EN_LINEA, "4B5563", "ECEFF1")):
                h.conditional_formatting.add(f"{e}2:{e}{h.max_row}", CellIsRule(operator="equal", formula=[f'"{estado}"'], font=Font(color=letra, bold=True), fill=PatternFill("solid", bgColor=fondo)))
        for c in h[1]:
            c.fill = PatternFill("solid", fgColor="0B5D3B")


def indicadores(con):
    """Segunda hoja del tablero: los indicadores de la página web más el nivel crediticio estimado."""
    d, niveles = web.datos(con), credito.leer(con)
    ids = {e["nombre_comercial"]: e["id_empresa"] for e in motor.empresas(con)}
    for x in d["empresas"]:
        historia = niveles.get(ids.get(x["nombre"]))
        x["credito"] = historia and [[f[0], *[round(v, 3) for v in f[1:6]], f[6], f[7]] for f in historia if f[0][-1] == "A" or f is historia[-1]]
        x.pop("ventas"), x.pop("proyeccion")
    return {**d, "factores": [[p, n, q] for p, n, q in credit.FACTORES.values()], "constante": credit.CONSTANTE, "niveles": credit.NIVELES}


def _hojas_indicadores(ind):
    actual = [("empresa", 22, None), ("sector", 22, None), ("periodo", 10, None), ("nivel_estimado", 15, None), ("puntaje", 10, "decimal"), ("zona", 12, None), ("roe", 9, "pct"), ("margen_neto", 13, "pct"), ("crecimiento_ventas", 19, "pct"),
              ("retorno_anual", 14, "pct"), ("volatilidad", 12, "pct"), ("beta", 9, "decimal"), ("var_95_diario", 14, "pct"), ("mayor_caida_3a", 16, "pct")]
    filas = []
    for x in ind["empresas"]:
        u = x["credito"][-1] if x["credito"] else [None] * 6 + [None, credit.NO_APLICA if x["financiera"] else "SIN DATOS"]
        filas.append((x["nombre"], x["sector"], x["periodo"], u[6], u[5], u[7], *[x.get(k) for k in ("roe", "margen_neto", "crecimiento_ventas", "retorno", "volatilidad", "beta", "var95", "caida")]))
    columnas = [("empresa", 22, None), ("periodo", 10, None), *[(n, 30, "decimal") for _, n, _ in ind["factores"]], ("puntaje", 10, "decimal"), ("nivel_estimado", 15, None), ("zona", 12, None)]
    return [("Indicadores", actual, filas), ("Nivel_Crediticio", columnas, [(x["nombre"], *f) for x in ind["empresas"] for f in x["credito"] or []])]


def libro(entidades, ruta, propia=False, ind=None):
    cfg = presupuesto()
    resumen, anual, trimestral = filas(entidades, cfg["tolerancia"])
    reglas = [("Qué compara", "El presupuesto con el resultado real, en los mismos trimestres. Costos y gastos van en negativo, así que una diferencia positiva siempre favorece a la utilidad."),
              ("Estado", f"EN LÍNEA: hasta {cfg['tolerancia']:.0%} de diferencia. Si no, FAVORABLE o DESFAVORABLE según su efecto en la utilidad."),
              ("Diferencia %", "Queda vacía si el presupuesto es cero o si se presupuestó una pérdida, porque el porcentaje no tendría sentido."),
              ("Diferencia en soles", "Usa el dólar promedio de cada trimestre para el presupuesto y para lo real: no incluye el efecto del tipo de cambio.")]
    reglas.append(("EBITDA", "Utilidad operativa más depreciación y amortización. NO INFORMADO: la empresa no publica su depreciación en el flujo de efectivo de la SMV. No se calcula para bancos."))
    if propia:
        reglas.append(("Presupuesto", "El que se escribió en la plantilla de la carpeta mi_presupuesto."))
    else:
        reglas[:0] = [("Importante", "El presupuesto es una REFERENCIA ESTIMADA. No es el presupuesto oficial de ninguna empresa ni una recomendación de inversión."),
                      ("Ventas", f"Mismo trimestre del año anterior por el crecimiento medio anual de los últimos {cfg['anios_base']} años."),
                      ("Otras líneas", f"Ventas presupuestadas por el peso que tuvo cada línea sobre las ventas de ese trimestre en los últimos {cfg['anios_base']} años."),
                      ("Sin ver el futuro", "Para cada año solo se usan informes trimestrales de años anteriores."),
                      ("Real", "Informes trimestrales de la SMV como se publicaron ese año, sin auditar. La nota avisa si no coinciden con el informe anual o si la empresa cambió cuentas."),
                      ("Bancos", "Ventas son sus ingresos; el margen bruto descuenta intereses y otros costos.")]
    hojas = [("Resumen", COLUMNAS, resumen), ("Acumulado_Anual", COLUMNAS, anual), ("Por_Trimestre", COLUMNAS, trimestral)]
    if ind:
        hojas += _hojas_indicadores(ind)
        reglas += [("Nivel crediticio", f"ESTIMADO con el puntaje Z'' de Altman para mercados emergentes: 3.25 + 6.56·X1 + 3.26·X2 + 6.72·X3 + 1.05·X4. NO es la calificación de una agencia. Fuente: {credit.FUENTE}."),
                   ("Zonas", "SEGURA: desde 5.85. GRIS: de 4.50 a 5.85. RIESGO: menos de 4.50."),
                   ("Límite del modelo", "Solo usa cuatro razones contables. No ve la marca, el grupo, las líneas de crédito ni el sector, y castiga a quien cobra rápido y paga a plazo. Puede diferir mucho de la nota de una agencia."),
                   ("Entidades financieras", "Credicorp y BBVA no llevan nivel: no informan activo ni pasivo corriente y el modelo no se diseñó para bancos.")]
    if not propia:
        hojas.append(("Precision", [("linea", 22, None), ("casos_empresa_anio", 20, "entero"), ("error_tipico_referencia", 24, "pct"), ("error_tipico_repetir_anio_anterior", 34, "pct"), ("veces_que_gana_la_referencia", 30, "pct")], precision(entidades)))
    hojas.append(("Metodo", [("tema", 22, None), ("explicacion", 150, None)], reglas))
    return excel.guardar(Path(ruta).name, hojas, Path(ruta).parent, _colores)


def tablero(entidades, ruta, propia=False, ind=None, inicio=None):
    """Página autónoma: no descarga nada ni envía datos."""
    r = lambda v: None if v is None else round(v)
    visibles = [c for c in LINEAS if c not in ADICIONALES]           # el tablero termina en la utilidad neta; el EBITDA queda en el Excel
    datos = dict(propio=propia, ind=ind, inicio=inicio, fecha=date.today().isoformat(), tolerancia=presupuesto()["tolerancia"], lineas=visibles, utilidades=UTILIDADES, base=presupuesto()["anios_base"], empresas=[
        dict(n=x["nombre"], s=x["sector"], m=x["moneda"], u=x["unidad"], l=[nombres(x["plan"])[c] for c in visibles], notas=x["notas"], tc=x["tc"],
             d={a: [[[r(q[t][b][c]) for c in visibles] for b in ("real", "presupuesto", "anterior")] for t in (1, 2, 3, 4)] for a, q in x["datos"].items()}) for x in entidades])
    plantilla = (Path(__file__).parent / "tablero_plantilla.html").read_text(encoding="utf-8")
    texto = plantilla.replace("/*DATOS*/null", json.dumps(datos, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"))
    ruta = Path(ruta)
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f"~{ruta.name}.tmp")
    temporal.write_text(texto, encoding="utf-8")
    os.replace(temporal, ruta)
    return ruta


def exportar(con):
    e = motor.entidades(con)
    if not e:
        raise RuntimeError("Todavía no hay presupuesto de referencia: ejecute --budget")
    ind = indicadores(con)
    ruta = libro(e, excel.CARPETA / excel.DETALLE / LIBRO, ind=ind)
    tablero(e, excel.CARPETA / excel.DETALLE / TABLERO, ind=ind)
    return ruta


def exportar_propio(con, carpeta=None):
    """Compara lo que haya en mi_presupuesto. Devuelve (archivos generados, avisos)."""
    carpeta = Path(carpeta or propio.CARPETA)
    from forecasting.datos import empresas
    propio.crear_plantilla(carpeta, [(e["nombre_comercial"], e["ticker"], e["moneda_eeff"]) for e in empresas(con)])
    entidades, avisos = propio.cargar(con, carpeta)
    if not entidades:
        return [], avisos
    salida = carpeta / "resultados"
    archivos = [tablero(entidades, salida / "Tablero_mi_presupuesto.html", True)]
    try:
        archivos.append(libro(entidades, salida / "Mi_presupuesto_vs_real.xlsx", True))
    except RuntimeError as e:
        avisos.append(str(e).replace("repita --export", "repite"))
    return archivos, avisos
