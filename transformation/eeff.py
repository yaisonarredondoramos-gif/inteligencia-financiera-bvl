"""Intérprete de la página de estados financieros de la SMV (empresas y bancos)."""
import html
import re
from html.parser import HTMLParser

from .comun import fin_de_mes, mes, normalizar, numero

GRILLAS = {
    "grdBalanceGeneral": ("fact_balance", "SITUACION_FINANCIERA"),
    "grdEstadoGP": ("fact_resultados", "RESULTADOS"),
    "grdIntegrales": ("fact_resultados", "RESULTADOS_INTEGRALES"),
    "grdEstadoFlujo": ("fact_flujo_efectivo", "FLUJO_EFECTIVO"),
}


class FormatoInesperado(Exception):
    """La página no tiene la estructura conocida: no se publica nada."""


class _Tablas(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tablas, self.actual, self.fila, self.celda, self.negrita = {}, None, None, None, False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            self.actual = a.get("id") if a.get("id") in GRILLAS else None
            if self.actual:
                self.tablas[self.actual] = []
        elif self.actual and tag == "tr":
            self.fila, self.negrita = [], "bold" in (a.get("style") or "")
        elif self.actual and tag in ("td", "th") and self.fila is not None:
            self.celda = []

    def handle_data(self, data):
        if self.celda is not None:
            self.celda.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.celda is not None:
            self.fila.append(re.sub(r"\s+", " ", "".join(self.celda)).strip())
            self.celda = None
        elif tag == "tr" and self.fila is not None and self.actual:
            self.tablas[self.actual].append((self.fila, self.negrita))
            self.fila = None
        elif tag == "table":
            self.actual = None


def _columna(texto, estado, anual):
    """Encabezado -> (id_periodo, fecha_fin, tipo_monto)."""
    t = texto.strip()
    saldo = estado == "SITUACION_FINANCIERA"
    if re.fullmatch(r"\d{4}", t):
        if not anual:
            raise FormatoInesperado(f"Encabezado anual en un informe trimestral: {t!r}")
        return f"{t}A", f"{t}-12-31", "SALDO" if saldo else "ACUMULADO"
    f = re.findall(r"(\d{1,2}) (?:del|de) ([A-Za-z]+) (?:del|de) (\d{4})", t)
    if not f:
        raise FormatoInesperado(f"Encabezado no reconocido: {t!r}")
    _, nombre_mes, anio = f[-1]
    m = mes(nombre_mes)
    if m % 3:
        raise FormatoInesperado(f"El periodo no cierra en trimestre: {t!r}")
    periodo = f"{anio}A" if anual else f"{anio}T{m // 3}"
    tipo = "SALDO" if saldo else "ESPECIFICO" if t.lower().startswith("espec") else "ACUMULADO"
    return periodo, fin_de_mes(int(anio), m), tipo


def interpretar(contenido):
    """bytes HTML -> dict(base, frecuencia, id_periodo, moneda, total_activo, total_pasivo_patrimonio, filas)."""
    texto = contenido.decode("utf-8", errors="replace")
    plano = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", texto)))
    cab = re.search(r"(INDIVIDUAL|CONSOLIDADA) \| (ANUAL|TRIMESTRE (?:IV|III|II|I)) AL \d+ DE (\w+) (?:DEL?|DE) (\d{4}) ?\( ?EN (MILES|MILLONES|UNIDADES)? ?(?:DE )?([^)]*)\)", plano)
    if not cab:
        raise FormatoInesperado("No se encontró el encabezado del informe")
    base, frec, _, anio, escala, moneda = cab.groups()
    anual = frec == "ANUAL"
    if "SOLES" in moneda:
        moneda = "PEN"
    elif re.search(r"D.LARES", moneda):
        moneda = "USD"
    else:
        raise FormatoInesperado(f"Moneda no reconocida: {moneda!r}")
    if escala != "MILES":
        raise FormatoInesperado(f"Escala no prevista: {escala!r}")
    periodo = f"{anio}A" if anual else f"{anio}T{ {'I': 1, 'II': 2, 'III': 3, 'IV': 4}[frec.split()[1]] }"

    p = _Tablas()
    p.feed(texto)
    vacias = [GRILLAS[g][1] for g in GRILLAS if len(p.tablas.get(g, [])) < 2]
    if vacias:
        raise FormatoInesperado(f"Informe incompleto, sin: {', '.join(vacias)}")
    filas, totales = [], {}
    for grilla, contenido_tabla in p.tablas.items():
        tabla, estado = GRILLAS[grilla]
        encabezado = contenido_tabla[0][0]
        if [c.upper() for c in encabezado[:2]] != ["CUENTA", "NOTA"]:
            raise FormatoInesperado(f"{grilla}: encabezado {encabezado[:3]}")
        columnas = [_columna(c, estado, anual) for c in encabezado[2:]]
        if len(set(columnas)) != len(columnas):
            raise FormatoInesperado(f"{grilla}: columnas repetidas {encabezado[2:]}")
        seccion = None
        for orden, (celdas, negrita) in enumerate(contenido_tabla[1:], 1):
            if len(celdas) != len(encabezado):
                raise FormatoInesperado(f"{grilla}: fila {orden} con {len(celdas)} columnas")
            cuenta = celdas[0]
            valores = [numero(c) for c in celdas[2:]]
            if negrita and not any(valores):
                if not re.match(r"total", cuenta, re.I):
                    seccion = cuenta
                continue
            norma = normalizar(cuenta)
            por_accion = "por_accion" in norma or "por_accion" in normalizar(seccion or "")
            for (per, fecha, tipo), valor in zip(columnas, valores):
                if estado == "SITUACION_FINANCIERA" and per == periodo and valor:
                    if re.fullmatch(r"total_(de_)?activos?", norma):
                        totales["activo"] = valor
                    elif re.fullmatch(r"total_(de_)?pasivos?_y_patrimonio", norma):
                        totales["pasivo"] = valor
                if not valor:
                    continue
                filas.append((tabla, dict(
                    id_periodo=per, estado_financiero=estado, tipo_monto=tipo, orden=orden, seccion=seccion, cuenta=cuenta,
                    cuenta_norm=norma, es_comparativo=int(per != periodo), valor=valor,
                    unidad="POR_ACCION" if por_accion else "MILES", fecha_dato=fecha)))
    if not any(not f["es_comparativo"] for _, f in filas):
        raise FormatoInesperado("El informe no trae importes del periodo solicitado")
    return dict(base=base, frecuencia="ANUAL" if anual else "TRIMESTRAL", id_periodo=periodo, moneda=moneda,
                total_activo=totales.get("activo"), total_pasivo_patrimonio=totales.get("pasivo"), filas=filas)
