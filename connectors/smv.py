"""SMV: formulario público de información financiera, consultado por HTTP (sin navegador)."""
import html
import json
import re
import time
from datetime import date

from config import ajustes, universo
from database.db import ahora
from database.universo import empresas
from extraction.http import Cliente, FuenteNoDisponible, IntervencionRequerida
from transformation.comun import fecha_hora_smv
from transformation.eeff import FormatoInesperado, interpretar
from validation.cobertura import periodos_exigibles
from validation.reglas import cuadra
from .base import Conector, Documento, Fallo

SITIO = "https://www.smv.gob.pe/SIMV/"
FORMULARIO = SITIO + "Frm_InformacionFinanciera?data=A70181B60967D74090DCD93C4920AA1D769614EC12"
C = "ctl00$MainContent$"
FRECUENCIAS = {"ANUAL": "A", "TRIMESTRAL": "T"}


def _ocultos(texto):
    campos = {}
    for m in re.findall(r'<input[^>]*type="hidden"[^>]*>', texto):
        n, v = re.search(r'name="([^"]*)"', m), re.search(r'value="([^"]*)"', m)
        if n:
            campos[n[1]] = html.unescape(v[1]) if v else ""
    return campos


def _filas(texto):
    """[(boton, documento, expediente, fecha)] de la tabla de resultados."""
    i = texto.find('id="MainContent_grdInfoFinanciera"')
    salida = []
    for m in re.findall(r"<tr[^>]*>(.*?)</tr>", texto[i:] if i >= 0 else "", re.S):
        boton = re.search(r"grdInfoFinanciera\$ctl\d+\$ImageButton1", m)
        if boton:
            c = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", m, re.S)]
            c = [x for x in c if x]
            salida.append((C + boton[0], c[-3], c[-2], c[-1]))
    return salida


class SMV(Conector):
    fuente, metodo = "SMV", "Formulario web por HTTP"

    def __init__(self):
        self.http, self._pagina = Cliente(self.fuente), None

    def entidades(self, con):
        return [(e["ticker"], e) for e in empresas(con)]

    def _consultar(self, pagina, e, anio, frecuencia, base):
        campos = {C + "TextBox1": "Ingrese nombre de la empresa", C + "cboTipo": base[0], C + "cboPeriodo": FRECUENCIAS[frecuencia],
                  C + "cboAnio": str(anio), C + "cboTrimestre": "-1", C + "cboDenominacionSocial": e["cod_smv"]}
        texto = self.http.pedir("POST", FORMULARIO, data={**_ocultos(pagina), **campos, C + "cbBuscar": "Buscar"}).text
        if 'id="MainContent_cboAnio"' not in texto:
            raise FormatoInesperado("La SMV no devolvió el formulario esperado")
        paginas, n = [texto], 1
        while f"Page${n + 1}" in paginas[-1]:
            n += 1
            paginas.append(self.http.pedir("POST", FORMULARIO, data={
                **_ocultos(paginas[-1]), **campos, "__EVENTTARGET": C + "grdInfoFinanciera", "__EVENTARGUMENT": f"Page${n}"}).text)
        return campos, paginas

    def _listar(self, e, anio, frecuencia, base):
        """{expediente: [(texto, campos, boton, fecha)]}. A veces la SMV responde vacío sin avisar: se insiste."""
        debe_haber = f"{anio}{'A' if frecuencia == 'ANUAL' else 'T1'}" in sum(periodos_exigibles(), [])
        for intento in range(3 if debe_haber and base == e["base_principal"] else 1):
            if intento:
                time.sleep(10 * intento)
                self.http = Cliente(self.fuente)            # la misma sesión suele seguir respondiendo vacío
                self._pagina = self.http.pedir("GET", FORMULARIO).text
            campos, paginas = self._consultar(self._pagina, e, anio, frecuencia, base)
            grupos = {}
            for texto in paginas:
                for boton, documento, expediente, fecha in _filas(texto):
                    if documento == "Estados Financieros":
                        grupos.setdefault(expediente, []).append((texto, campos, boton, fecha))
            if grupos:
                break
        return grupos, debe_haber and base == e["base_principal"]

    def _completo(self, con, e, anio):
        n = con.execute("SELECT count(DISTINCT id_periodo) FROM smv_presentaciones WHERE id_empresa=? AND base=? AND substr(id_periodo,1,4)=?",
                        (e["id_empresa"], e["base_principal"], str(anio))).fetchone()[0]
        return n >= 5            # anual + 4 trimestres

    def extraer(self, con, e, historico):
        cfg, hoy = ajustes(), date.today().year
        primero = int(cfg["general"]["fecha_inicio"][:4])
        anios = [a for a in range(primero, hoy + 1)
                 if historico or a >= hoy - cfg["smv"]["anios_relectura"] or not self._completo(con, e, a)]
        bases = ["CONSOLIDADA", "INDIVIDUAL"] if cfg["smv"]["bases"] == "ambas" else [e["base_principal"]]
        # Toda consulta parte del formulario inicial: desde una página de resultados la SMV responde vacío.
        self._pagina = self.http.pedir("GET", FORMULARIO).text
        for anio in anios:
            for frecuencia in FRECUENCIAS:
                for base in bases:
                    grupos, debe_haber = self._listar(e, anio, frecuencia, base)
                    if not grupos and debe_haber:
                        yield Fallo(f"{e['ticker']} {anio} {frecuencia} {base}: la SMV devolvió un listado vacío")
                    for expediente, versiones in grupos.items():
                        guardada = con.execute("SELECT fecha_publicacion FROM smv_presentaciones WHERE expediente=? AND id_empresa=? AND base=? AND frecuencia=?",
                                               (expediente, e["id_empresa"], base, frecuencia)).fetchone()
                        doc = self._mejor_version(versiones, e, expediente, frecuencia, base, anio, guardada[0] if guardada else "")
                        if doc:
                            yield doc

    def _mejor_version(self, versiones, e, expediente, frecuencia, base, anio, guardada=""):
        """Un expediente puede tener varias versiones (correcciones o envíos sin balance).

        Devuelve la completa más reciente, o None si ya está guardada."""
        motivo = None
        for texto, campos, boton, fecha in sorted(versiones, key=lambda v: fecha_hora_smv(v[3]), reverse=True):
            if fecha_hora_smv(fecha) <= guardada:
                return None
            try:
                doc = self._descargar(texto, campos, boton, e, expediente, fecha, frecuencia, base)
                self.interpretar(doc.tipo, doc.parametros, doc.contenido)
                return doc
            except (FuenteNoDisponible, FormatoInesperado) as error:
                motivo = error
        return Fallo(f"{e['ticker']} {anio} {frecuencia} {base} exp. {expediente}: {motivo}")

    def _descargar(self, texto, campos, boton, e, expediente, fecha, frecuencia, base):
        r = self.http.pedir("POST", FORMULARIO, data={**_ocultos(texto), **campos, boton + ".x": "5", boton + ".y": "5"})
        enlace = re.search(r"window\.open\('(Frm_DetalleInfoFinanciera[^']+)'", r.text)
        if not enlace:
            raise FormatoInesperado("La SMV no entregó el enlace del informe")
        url = SITIO + enlace[1]
        return Documento("eeff", f"{e['ticker']}_{base}_{frecuencia}_{expediente}", url, self.http.pedir("GET", url).content, "html", {
            "id_empresa": e["id_empresa"], "ticker": e["ticker"], "expediente": expediente, "base": base, "frecuencia": frecuencia,
            "fecha_publicacion": fecha_hora_smv(fecha)})

    def antes_de_publicar(self, con, doc):
        """Una versión corregida sustituye por completo a la anterior, cuyo original se conserva."""
        p = doc.parametros
        clave = (p["expediente"], p["id_empresa"], p["base"], p["frecuencia"])
        donde = "expediente=? AND id_empresa=? AND base=? AND frecuencia=?"
        previa = con.execute(f"SELECT * FROM smv_presentaciones WHERE {donde}", clave).fetchone()
        if previa is None:
            return
        con.execute("INSERT INTO historial_cambios (tabla,clave_json,antes_json,despues_json,fecha) VALUES ('smv_presentaciones',?,?,?,?)",
                    (json.dumps(clave), json.dumps(dict(previa)), json.dumps(p, ensure_ascii=False), ahora()))
        for tabla in ("fact_balance", "fact_resultados", "fact_flujo_efectivo", "smv_presentaciones"):
            con.execute(f"DELETE FROM {tabla} WHERE {donde}", clave)
        con.execute("UPDATE log_extraccion SET tipo='eeff_descartado' WHERE id_extraccion=?", (previa["id_extraccion"],))

    def interpretar(self, tipo, p, contenido):
        if b"captcha" in contenido.lower() and b"grdBalanceGeneral" not in contenido:
            raise IntervencionRequerida("La SMV pidió un CAPTCHA")
        r = interpretar(contenido)
        if (r["base"], r["frecuencia"]) != (p["base"], p["frecuencia"]):
            raise FormatoInesperado(f"Se pidió {p['base']}/{p['frecuencia']} y llegó {r['base']}/{r['frecuencia']}")
        comun = {k: p[k] for k in ("id_empresa", "base", "frecuencia", "expediente", "fecha_publicacion")}
        # Una moneda distinta de la habitual puede ser un error del emisor: se publica tal cual, pero observada.
        esperada = {x["id"]: x["moneda_eeff"] for x in universo()["empresa"]}.get(p["id_empresa"], r["moneda"])
        estado = "VALIDO" if cuadra(r["total_activo"], r["total_pasivo_patrimonio"]) and r["moneda"] == esperada else "OBSERVADO"
        filas = [("smv_presentaciones", {**comun, "id_periodo": r["id_periodo"], "moneda": r["moneda"], "escala": 1000,
                                         "total_activo": r["total_activo"], "total_pasivo_patrimonio": r["total_pasivo_patrimonio"],
                                         "estado_validacion": estado})]
        return filas + [(t, {**comun, **f, "moneda": r["moneda"], "estado_validacion": estado}) for t, f in r["filas"]]
