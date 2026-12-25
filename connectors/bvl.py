"""BVL: servicio JSON público que alimenta su propia web (sin documentación oficial)."""
import hashlib
import json
from datetime import date, timedelta

from config import ajustes
from database.universo import empresas
from extraction.http import Cliente
from transformation.eeff import FormatoInesperado
from .base import Conector, Documento

BASE = "https://dataondemand.bvl.com.pe/v1"


def _moneda(texto):
    t = (texto or "").replace(" ", "").upper()
    return "PEN" if t.startswith("S/") else "USD" if t.startswith("US") else None


def _dia(texto):
    return texto[:10] if texto else None


def _num(x):
    return None if x in (None, "") else float(x)


class BVL(Conector):
    fuente, metodo = "BVL", "JSON público de la web"

    def __init__(self):
        self.http = Cliente(self.fuente)

    def entidades(self, con):
        return [(e["ticker"], e) for e in empresas(con)]

    def extraer(self, con, e, historico):
        cfg = ajustes()
        hoy, inicio = date.today(), cfg["general"]["fecha_inicio"]
        comun = {"id_empresa": e["id_empresa"], "id_activo": e["id_activo"], "ticker": e["ticker"], "moneda": e["moneda_cotizacion"]}

        def desde(consulta, clave, dias):
            u = con.execute(consulta, (clave,)).fetchone()[0]
            return inicio if historico or not u else max(inicio, (date.fromisoformat(u[:10]) - timedelta(days=dias)).isoformat())

        d = desde("SELECT max(fecha) FROM fact_precios WHERE id_activo=?", e["id_activo"], cfg["bvl"]["dias_relectura"])
        url = f"{BASE}/issuers/stock/{e['ticker']}?startDate={d}&endDate={hoy}"
        yield Documento("precios", f"precios_{e['ticker']}", url, self.http.pedir("GET", url).content, "json", comun)

        url = f"{BASE}/issuers/{e['cod_bvl']}/value"
        yield Documento("valores", f"valores_{e['ticker']}", url, self.http.pedir("GET", url).content, "json", comun)

        d = desde("SELECT max(fecha_publicacion) FROM fact_eventos_corporativos WHERE id_empresa=?", e["id_empresa"],
                  cfg["bvl"]["dias_relectura_hechos"])
        url, pagina = f"{BASE}/corporate-actions", 1
        while True:
            cuerpo = {"rpjCode": e["rpj"], "page": pagina, "size": 500, "search": "", "startDate": d, "endDate": str(hoy)}
            r = self.http.pedir("POST", url, json=cuerpo)
            yield Documento("hechos", f"hechos_{e['ticker']}_p{pagina}", url, r.content, "json", comun)
            if r.json().get("last", True):
                break
            pagina += 1

    def interpretar(self, tipo, p, contenido):
        try:
            datos = json.loads(contenido.decode("utf-8"))
            return getattr(self, f"_{tipo}")(p, datos)
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise FormatoInesperado(f"BVL {tipo} {p['ticker']}: {type(e).__name__} {e}") from e

    def _precios(self, p, datos):
        if not isinstance(datos, list) or not datos:
            raise FormatoInesperado(f"La BVL no devolvió cotizaciones de {p['ticker']}")
        filas, hoy = [], date.today().isoformat()
        for x in datos:
            if x["nemonico"] != p["ticker"]:
                raise FormatoInesperado(f"Se pidió {p['ticker']} y llegó {x['nemonico']}")
            if x["date"] >= hoy:            # rueda en curso: todavía no es un cierre
                continue
            cantidad = _num(x["quantityNegotiated"]) or 0.0
            hubo = cantidad > 0
            # La BVL informa 0 los días sin negociación: se guarda NULL, nunca un precio cero.
            # También hay días con operaciones pequeñas y solo precio promedio: hubo negociación, pero sin cierre.
            v = lambda c: (_num(x.get(c)) or None) if hubo else None
            filas.append(("fact_precios", dict(
                id_activo=p["id_activo"], fecha=x["date"], apertura=v("open"), maximo=v("high"), minimo=v("low"),
                cierre=v("close"), promedio=v("average"), cierre_anterior=_num(x.get("yesterdayClose")) or None,
                fecha_cierre_anterior=x.get("yesterday"), hubo_negociacion=int(hubo), moneda=p["moneda"])))
            filas.append(("fact_volumen", dict(id_activo=p["id_activo"], fecha=x["date"], cantidad=cantidad,
                                               monto_pen=_num(x.get("solAmountNegotiated")), monto_usd=_num(x.get("dollarAmountNegotiated")))))
        return filas

    def _valores(self, p, datos):
        valor = next((v for v in datos if v["nemonico"] == p["ticker"]), None)
        if valor is None:
            raise FormatoInesperado(f"{p['ticker']} no figura entre los valores del emisor")
        filas = []
        for s in valor.get("listStock") or []:
            filas.append(("fact_capitalizacion", dict(id_activo=p["id_activo"], fecha=s["date"], acciones=_num(s["quantity"]),
                                                      capitalizacion=_num(s["capital"]), moneda=_moneda(s["coin"]))))
        for b in valor.get("listBenefit") or []:
            if b["benefitValue"] in (None, ""):
                continue
            partes = [b["benefitType"], b["benefitValue"], b["coin"], b["dateAgreement"], b["dateCut"], b["dateRegistry"], b["dateDelivery"], b.get("secMovDi"), b.get("secMovBe")]
            notas = " ".join(str(b[c]) for c in ("notesValue", "notesLaw", "notesAgreement", "notesCut", "notesRegistry", "notesDelivery") if b.get(c))
            filas.append(("fact_dividendos", dict(
                id_activo=p["id_activo"], clave=hashlib.sha1(json.dumps(partes).encode()).hexdigest()[:16], tipo=b["benefitType"],
                valor=float(b["benefitValue"]), unidad="MONTO_POR_ACCION" if b["benefitType"] == "DE" else "PORCENTAJE_ACCIONES",
                moneda=_moneda(b["coin"]), fecha_acuerdo=_dia(b["dateAgreement"]), fecha_corte=_dia(b["dateCut"]),
                fecha_registro=_dia(b["dateRegistry"]), fecha_entrega=_dia(b["dateDelivery"]), notas=notas or None)))
        return filas

    def _hechos(self, p, datos):
        filas = []
        for x in datos["content"]:
            docs = [d["path"] for d in x.get("documents") or [] if d.get("path")]
            codigos = x.get("codes") or []
            fecha = x["registerDate"][:19].replace(" ", "T")
            sesion = (x.get("sessionDate") or "").split("/")
            clave = hashlib.sha1(json.dumps([fecha, x.get("observation"), docs, [c["codeHHII"] for c in codigos]]).encode()).hexdigest()[:16]
            filas.append(("fact_eventos_corporativos", dict(
                id_empresa=p["id_empresa"], clave=clave, fecha_publicacion=fecha,
                fecha_sesion="-".join(reversed(sesion)) if len(sesion) == 3 else None,
                codigos=";".join(c["codeHHII"] for c in codigos), asunto="; ".join(c["descCodeHHII"] or "" for c in codigos),
                observacion=x.get("observation"), documentos=json.dumps(["https://documents.bvl.com.pe" + d for d in docs]))))
        return filas
