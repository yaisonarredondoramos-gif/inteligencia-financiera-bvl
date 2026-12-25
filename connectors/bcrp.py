"""BCRP: API oficial de series estadísticas."""
import json
from datetime import date, timedelta

from config import ajustes, series_bcrp
from extraction.http import Cliente, IntervencionRequerida
from transformation.comun import fecha_bcrp
from transformation.eeff import FormatoInesperado
from .base import Conector, Documento

URL = "https://estadisticas.bcrp.gob.pe/estadisticas/series/api/{}/json/{}/{}"


def _periodo(d, frecuencia):
    return {"D": f"{d.year}-{d.month}-{d.day}", "M": f"{d.year}-{d.month}", "T": f"{d.year}-{(d.month - 1) // 3 + 1}"}[frecuencia]


class BCRP(Conector):
    fuente, metodo = "BCRP", "API oficial"

    def __init__(self):
        self.http = Cliente(self.fuente)

    def entidades(self, con):
        return [(s["codigo"], s) for s in series_bcrp()]

    def extraer(self, con, s, historico):
        cfg = ajustes()
        inicio = date.fromisoformat(cfg["general"]["fecha_inicio"])
        ultimo = con.execute(f"SELECT max(fecha) FROM {s['tabla']} WHERE id_serie=?", (s["codigo"],)).fetchone()[0]
        if ultimo and not historico:
            inicio = max(inicio, date.fromisoformat(ultimo) - timedelta(days=30 * cfg["bcrp"]["meses_relectura"]))
        # Una serie por consulta: si se piden varias, la API las devuelve en otro orden.
        url = URL.format(s["codigo"], _periodo(inicio, s["frecuencia"]), _periodo(date.today(), s["frecuencia"]))
        r = self.http.pedir("GET", url)
        yield Documento("serie", s["codigo"], url, r.content, "json", {"codigo": s["codigo"], "tabla": s["tabla"]})

    def interpretar(self, tipo, p, contenido):
        texto = contenido.decode("utf-8", errors="replace")
        if "Incapsula" in texto:
            raise IntervencionRequerida("El BCRP mostró una página de control de acceso")
        try:
            datos = json.loads(texto, strict=False)
            periodos = datos["periods"]
        except (ValueError, KeyError) as e:
            raise FormatoInesperado(f"Respuesta del BCRP no reconocida: {texto[:120]!r}") from e
        filas = []
        for x in periodos:
            valor = x["values"][0]
            if valor in ("n.d.", "", None):      # sin dato: no se inventa ni se guarda
                continue
            try:
                valor = float(valor)
            except ValueError:
                pass            # dato corrupto en la fuente: la validación lo rechaza y conserva el texto
            filas.append((p["tabla"], dict(id_serie=p["codigo"], fecha=fecha_bcrp(x["name"]), valor=valor)))
        return filas
