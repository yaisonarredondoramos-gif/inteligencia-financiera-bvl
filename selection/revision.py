"""Consulta la BVL y la SMV, aplica las reglas de universe.toml y registra una propuesta. No modifica la muestra."""
import csv
import html
import json
import logging
import re
import time
from datetime import date, timedelta

from config import RAIZ, universo
from connectors.bvl import BASE as BVL_URL
from connectors.smv import FORMULARIO, FRECUENCIAS, SMV
from database.db import ahora, transaccion
from extraction.http import Cliente, FuenteNoDisponible, IntervencionRequerida, archivar
from transformation.eeff import FormatoInesperado
from validation.cobertura import periodos_exigibles
from .criterios import CUMPLE, NO_CUMPLE, SIN_VERIFICAR, buscar_codigo, estados, liquidez_anual, periodo_smv, proponer

log = logging.getLogger("revision")
ERRORES = (FuenteNoDisponible, FormatoInesperado, ValueError, KeyError, TypeError)
COLUMNAS = ("ticker", "empresa", "sector", "en_muestra", "propuesta", "estado", "motivo", "situacion", "ultima_negociacion", "ruedas_negociadas_12m", "pct_12m", "pct_historico", "mediana_miles_pen",
            "capitalizacion", "moneda_capitalizacion", "base", "anuales", "trimestres", "indice", "cod_bvl", "cod_smv", "isin")


class Bolsa:
    def __init__(self):
        self.http = Cliente("BVL")

    def _json(self, metodo, ruta, nombre, **kw):
        r = self.http.pedir(metodo, BVL_URL + ruta, **kw)
        datos = json.loads(r.content.decode("utf-8"))
        if not isinstance(datos, list):
            raise FormatoInesperado(f"La BVL no devolvió una lista en {ruta[:60]}")
        archivar("BVL", f"revision_{nombre}", r.content, "json")
        return datos

    def emisores(self):
        e = [x for x in self._json("POST", "/issuers/search", "emisores", json={"firstLetter": "", "sectorCode": "", "companyName": ""}) if x.get("stock")]
        if len(e) < 100:            # la bolsa tiene más de 200: una lista corta es una respuesta incompleta
            raise FuenteNoDisponible(f"La BVL devolvió solo {len(e)} emisores con acciones")
        return e

    def negociacion(self, ticker, desde):
        """({fecha: monto en soles} de los días con negociación, total de ruedas informadas). Excluye la rueda en curso."""
        hoy = date.today().isoformat()
        filas = [x for x in self._json("GET", f"/issuers/stock/{ticker}?startDate={desde}&endDate={hoy}", f"precios_{ticker}") if x["date"] < hoy]
        if any(x["nemonico"] != ticker for x in filas):
            raise FormatoInesperado(f"Se pidió {ticker} y llegó otro valor")
        dias = {x["date"]: float(x["quantityNegotiated"] or 0) for x in filas}
        return {x["date"]: float(x["solAmountNegotiated"] or 0) for x in filas if dias[x["date"]] > 0}, len(dias)

    def valor(self, codigo, ticker):
        v = next((v for v in self._json("GET", f"/issuers/{codigo}/value", f"valor_{ticker}") if v["nemonico"] == ticker), {})
        s = max(v.get("listStock") or [], key=lambda s: s["date"], default={})
        return dict(isin=v.get("isin"), capitalizacion=float(s["capital"]) if s.get("capital") else None, moneda_capitalizacion=(s.get("coin") or "").strip() or None)


class Estados:
    """Listado de estados financieros presentados en la SMV: solo cuenta periodos, no descarga informes."""
    def __init__(self):
        self.cfg = universo()["revision"]
        self._visita()

    def _visita(self):
        """Empieza de nuevo en la página: tras una consulta, la misma sesión suele responder vacío a la siguiente."""
        self.smv, self.formulario = SMV(), None
        self.smv.http.pausa = max(self.smv.http.pausa, self.cfg["pausa_smv"])

    def _inicio(self):
        if self.formulario is None:
            self.formulario = self.smv.http.pedir("GET", FORMULARIO).text
        return self.formulario

    def opciones(self):
        lista = re.search(r'<select name="ctl00\$MainContent\$cboDenominacionSocial".*?</select>', self._inicio(), re.S)
        if not lista:
            raise FormatoInesperado("La SMV no devolvió la lista de empresas")
        return [(c, html.unescape(n)) for c, n in re.findall(r'<option[^>]*value="(\d+)"[^>]*>([^<]*)', lista[0])]

    def periodos(self, codigo, frecuencia, base):
        for intento in range(3):    # a veces responde "sin registros" aunque los haya
            time.sleep(self.cfg["espera_vacio"] if intento else self.cfg["pausa_smv"])
            self._visita()
            _, paginas = self.smv._consultar(self._inicio(), {"cod_smv": codigo}, -1, frecuencia, base)
            hay = set()
            for texto in paginas:
                i = texto.find('id="MainContent_grdInfoFinanciera"')
                for fila in re.findall(r"<tr[^>]*>(.*?)</tr>", texto[i:] if i >= 0 else "", re.S):
                    c = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", fila, re.S)]
                    if "Estados Financieros" in c:
                        hay.add(periodo_smv(c, frecuencia))
            if hay:
                break
        return hay - {None}


def _codigos_smv():
    with open(RAIZ / "config" / "seleccion_inicial.csv", encoding="utf-8-sig") as f:
        return {r["ticker"]: r["cod_smv"] for r in csv.DictReader(f)} | {e["ticker"]: e["cod_smv"] for e in universo()["empresa"]}


def _cobertura_en_base(con, id_empresa, base):
    return {base: {f: {x[0] for x in con.execute("SELECT DISTINCT id_periodo FROM smv_presentaciones WHERE id_empresa=? AND base=? AND frecuencia=?", (id_empresa, base, f))} for f in FRECUENCIAS}}


def _situacion(ultima, corte, dias):
    if ultima is None:
        return "SIN NEGOCIACIÓN EN 12 MESES"
    return "ACTIVA" if (date.fromisoformat(corte) - date.fromisoformat(ultima)).days <= dias else "SIN NEGOCIACIÓN RECIENTE"


def _liquidez(bolsa, muestra, cfg, avisos):
    """Mide el último año de todas las acciones. Devuelve (mediciones, última rueda)."""
    desde, medidas, series, fallidas = (date.today() - timedelta(days=365)).isoformat(), [], {}, []
    emisores = bolsa.emisores()
    for n, x in enumerate(emisores, 1):
        if n % 50 == 0:
            log.info("BVL | liquidez de %s de %s emisores", n, len(emisores))
        if x["sectorDescription"].strip() in cfg["sectores_excluidos"]:
            continue
        for t in x["stock"]:
            indices = " ".join(x.get("index") or [])
            m = dict.fromkeys(COLUMNAS) | dict(ticker=t, empresa=x["companyName"].strip(), sector=x["sectorDescription"].strip(), cod_bvl=x["companyCode"], en_muestra=int(t in muestra),
                                               indice="Select" if "Select" in indices else "Total" if indices else None, estado=SIN_VERIFICAR)
            medidas.append(m)
            try:
                series[t], _ = bolsa.negociacion(t, desde)
            except ERRORES as e:
                fallidas.append(t)
                m["motivo"] = f"No se obtuvieron cotizaciones: {e}"[:200]
    if len(fallidas) > cfg["fallos_max"] * len(medidas):
        raise FuenteNoDisponible(f"La BVL falló en {len(fallidas)} de {len(medidas)} acciones: no se puede evaluar la muestra")
    if fallidas:
        avisos.append("Sin cotizaciones de la BVL: " + ", ".join(fallidas))
    ruedas = {f for s in series.values() for f in s}
    corte = max(ruedas)
    for m in medidas:
        if m["ticker"] in series:
            s = series[m["ticker"]]
            m.update(liquidez_anual(s, ruedas), ultima_negociacion=max(s, default=None), situacion=_situacion(max(s, default=None), corte, cfg["dias_sin_negociar"]))
    return medidas, corte


def _historia(bolsa, m, reglas, inicio):
    """Frecuencia desde 2015 y datos del valor."""
    try:
        s, ruedas = bolsa.negociacion(m["ticker"], inicio)
        m["pct_historico"] = 100 * len(s) / ruedas if ruedas else 0.0
        m.update(bolsa.valor(m["cod_bvl"], m["ticker"]))
    except ERRORES as e:
        m["motivo"] = f"No se obtuvo la historia de la BVL: {e}"[:200]
        return False
    if m["pct_historico"] < reglas["frecuencia_historica_min"]:
        m.update(estado=NO_CUMPLE, motivo=f"Negoció en {m['pct_historico']:.1f} % de las ruedas desde 2015 o su listado; se exige {reglas['frecuencia_historica_min']:.0f} %")
        return False
    return True


def _verificar_estados(con, smv, m, empresa, codigos, reglas, exigibles, cfg):
    atraso = cfg["trimestres_atraso_max"]
    anota = lambda cob, base: m.update(anuales=len(cob[base]["ANUAL"] & set(exigibles[0])), trimestres=len(cob[base]["TRIMESTRAL"] & set(exigibles[1])))
    m["cod_smv"] = codigos.get(m["ticker"])
    if empresa:                     # ya descargados de la SMV: no hace falta volver a preguntar
        base = empresa["base_principal"]
        cob = _cobertura_en_base(con, empresa["id"], base)
        if estados(cob, exigibles, reglas, atraso)[0] == CUMPLE:
            anota(cob, base)
            m.update(estado=CUMPLE, motivo=None, base=base)
            return
    try:
        if not m["cod_smv"]:
            m["cod_smv"], parecidos = buscar_codigo(m["empresa"], smv.opciones())
            if not m["cod_smv"]:
                m["motivo"] = "No se halló su nombre exacto en la SMV" + (f"; parecidos: {', '.join(parecidos)}" if parecidos else "")
                return
        cob = {}
        for base in [empresa["base_principal"]] if empresa else ("CONSOLIDADA", "INDIVIDUAL"):
            cob[base] = {f: smv.periodos(m["cod_smv"], f, base) for f in FRECUENCIAS}
            if estados({base: cob[base]}, exigibles, reglas, atraso)[0] == CUMPLE:
                break
        m["estado"], m["motivo"], m["base"] = estados(cob, exigibles, reglas, atraso)
        anota(cob, m["base"] or max(cob, key=lambda b: len(cob[b]["TRIMESTRAL"])))
        vacias = [f"{b.lower()} {f.lower()}" for b, c in cob.items() for f, p in c.items() if not p]
        if m["estado"] != CUMPLE and vacias:        # la SMV también responde así cuando falla: no prueba que falten
            m["estado"], m["motivo"] = SIN_VERIFICAR, f"La SMV respondió sin registros ({', '.join(vacias)}): puede no presentarlos o ser una falla temporal"
    except ERRORES as e:
        m["motivo"] = f"No se pudo consultar la SMV: {e}"[:200]


def evaluar(con, bolsa=None, smv=None):
    """Devuelve (evaluadas, corte, avisos)."""
    cfg = universo()
    reglas, rev = cfg["reglas"], cfg["revision"]
    bolsa, smv, codigos, avisos = bolsa or Bolsa(), smv or Estados(), _codigos_smv(), []
    muestra = {e["ticker"]: e for e in cfg["empresa"] if e["en_muestra"]}
    medidas, corte = _liquidez(bolsa, muestra, rev, avisos)
    ausentes = set(muestra) - {m["ticker"] for m in medidas}
    for t in sorted(ausentes):
        e = muestra[t]
        medidas.append(dict.fromkeys(COLUMNAS) | dict(ticker=t, empresa=e["razon_social"], sector=e["sector"], cod_bvl=e["cod_bvl"], en_muestra=1, mediana_miles_pen=0.0, estado=NO_CUMPLE,
                                                      situacion="NO FIGURA EN LA BVL", motivo="No figura entre los emisores de la BVL: posible deslistada o cambio de código"))
    # Solo se profundiza en las que pasan el filtro anual y en las de la muestra.
    evaluadas = []
    for m in medidas:
        if m["pct_12m"] is None:
            m["mediana_miles_pen"] = m["mediana_miles_pen"] or 0.0
            if m["en_muestra"] and m["ticker"] not in ausentes:
                evaluadas.append(m)
        elif m["pct_12m"] >= reglas["frecuencia_12m_min"] or m["en_muestra"]:
            evaluadas.append(m)
    evaluadas += [m for m in medidas if m["ticker"] in ausentes]
    exigibles, elegibles = periodos_exigibles(), []
    for m in evaluadas:
        if m["ticker"] in ausentes or m["pct_12m"] is None:
            continue
        paso = _historia(bolsa, m, reglas, f"{exigibles[0][0][:4]}-01-01")
        if m["pct_12m"] < reglas["frecuencia_12m_min"]:
            m.update(estado=NO_CUMPLE, motivo=f"Negoció en {m['pct_12m']:.1f} % de las ruedas de 12 meses; se exige {reglas['frecuencia_12m_min']:.0f} %")
        elif paso and m["ticker"] in rev["filiales"]:
            m.update(estado=NO_CUMPLE, motivo=f"Filial de {rev['filiales'][m['ticker']]}: duplicaría al mismo grupo")
        elif paso:
            elegibles.append(m)
    # Un valor por emisor: el más líquido.
    for m in sorted(elegibles, key=lambda m: -m["mediana_miles_pen"]):
        otro = next((o for o in elegibles if o is not m and o["cod_bvl"] == m["cod_bvl"] and o["mediana_miles_pen"] > m["mediana_miles_pen"]), None)
        if otro:
            m.update(estado=NO_CUMPLE, motivo=f"El emisor ya se evalúa con {otro['ticker']}, más líquida")
            continue
        log.info("SMV | %s", m["ticker"])
        try:
            _verificar_estados(con, smv, m, muestra.get(m["ticker"]), codigos, reglas, exigibles, rev)
        except IntervencionRequerida as e:
            avisos.append(f"La SMV requiere intervención: {e}. Las empresas restantes quedan sin verificar.")
            break
    proponer(evaluadas, reglas)
    for m in evaluadas:
        if m["en_muestra"] and m["ticker"] not in ausentes and (muestra[m["ticker"]]["indice_sp_peru"] or None) != m["indice"]:
            avisos.append(f"{m['ticker']}: su índice S&P Perú pasó de {muestra[m['ticker']]['indice_sp_peru'] or 'ninguno'} a {m['indice'] or 'ninguno'}")
    if any(m["estado"] == SIN_VERIFICAR for m in evaluadas):
        avisos.append("Quedaron empresas sin verificar: la propuesta puede cambiar cuando se verifiquen")
    orden = ("INCORPORAR", "RETIRAR", "MANTENER", "RESERVA", "POR VERIFICAR", "NO ELEGIBLE")
    return sorted(evaluadas, key=lambda m: (orden.index(m["propuesta"]), -m["mediana_miles_pen"], m["ticker"])), corte, avisos


def _bloque(m):
    """Borrador para universe.toml. Lo que no se verificó queda como COMPLETAR, nunca supuesto."""
    t = lambda k, v: f"{k} = {json.dumps(v, ensure_ascii=False)}"
    f = "COMPLETAR"
    return "\n".join(["[[empresa]]", t("id", f), t("razon_social", m["empresa"]), t("nombre_comercial", f), t("ruc", f), t("cod_bvl", m["cod_bvl"]), t("cod_smv", m["cod_smv"]), t("rpj", f), t("sector", m["sector"]),
                      t("subsector_bvl", f), t("plan_cuentas", f), t("base_principal", m["base"]), t("moneda_eeff", f), t("ticker", m["ticker"]), t("isin", m["isin"] or f), t("tipo_accion", f), t("moneda_cotizacion", f),
                      t("indice_sp_peru", m["indice"] or ""), t("fecha_incorporacion", f), "en_muestra = true", t("estado_mercado", "ACTIVA"), ""])


def ejecutar(con, bolsa=None, smv=None, carpeta=None):
    """Evalúa y registra la propuesta del día. Repetirla el mismo día la reemplaza."""
    evaluadas, corte, avisos = evaluar(con, bolsa, smv)
    version, hoy, reglas = universo()["version"], date.today().isoformat(), json.dumps(universo()["reglas"] | universo()["revision"], ensure_ascii=False)
    with transaccion(con):
        con.execute("DELETE FROM revision_muestra WHERE fecha=?", (hoy,))
        con.executemany(f"INSERT INTO revision_muestra (fecha,version_muestra,corte,reglas_json,registrado,{','.join(COLUMNAS)}) VALUES ({','.join('?' * (5 + len(COLUMNAS)))})",
                        [(hoy, version, corte, reglas, ahora(), *[m[c] for c in COLUMNAS]) for m in evaluadas])
    carpeta = carpeta or RAIZ / "reports"
    carpeta.mkdir(exist_ok=True)
    ruta = carpeta / f"revision_muestra_{hoy.replace('-', '')}.csv"
    with open(ruta, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLUMNAS)
        w.writeheader()
        w.writerows(evaluadas)
    entran, borrador = [m for m in evaluadas if m["propuesta"] == "INCORPORAR"], ruta.with_suffix(".toml")
    borrador.unlink(missing_ok=True)
    if entran:
        borrador.write_text("# Borrador: NO está aplicado. Complete los datos marcados y copie el bloque en config/universe.toml.\n\n" + "\n".join(map(_bloque, entran)), encoding="utf-8")
    return dict(evaluadas=evaluadas, corte=corte, avisos=avisos, reporte=ruta, borrador=borrador if entran else None)


def texto(r):
    cambios = [m for m in r["evaluadas"] if m["propuesta"] in ("INCORPORAR", "RETIRAR")]
    L = [f"REVISIÓN DE LA MUESTRA | última rueda {r['corte']}", "", f"{'Propuesta':<15}{'Ticker':<10}{'Sector':<24}{'12 m %':>7}{'Hist. %':>9}{'Mediana miles S/':>18}  Motivo"]
    n = lambda v: "-" if v is None else f"{v:.1f}"
    L += [f"{m['propuesta']:<15}{m['ticker']:<10}{m['sector'][:22]:<24}{n(m['pct_12m']):>7}{n(m['pct_historico']):>9}{n(m['mediana_miles_pen']):>18}  {m['motivo'] or ''}" for m in r["evaluadas"]]
    L += ["", *[f"AVISO: {a}" for a in r["avisos"]]]
    L.append(f"\nSe proponen {len(cambios)} cambios. " + ("NO se aplicaron: decida y edite config/universe.toml." if cambios else "La muestra sigue vigente."))
    return "\n".join([*L, f"Detalle: {r['reporte']}", *([f"Borrador de altas: {r['borrador']}"] if r["borrador"] else [])])
