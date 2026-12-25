"""SUNAT: padrones públicos del RUC. Solo se conservan las filas de las empresas de la muestra."""
import csv
import hashlib
import io
import re
import zipfile
from datetime import date, timedelta

from config import RAIZ, ajustes
from database.universo import empresas
from extraction.http import Cliente, FuenteNoDisponible
from transformation.eeff import FormatoInesperado
from .base import Conector, Documento

REDUCIDO = "https://www2.sunat.gob.pe/padron_reducido_ruc.zip"
CATALOGO = ("https://www.datosabiertos.gob.pe/dataset/padr%C3%B3n-ruc-superintendencia-nacional-de-aduanas-y-de-"
            "administraci%C3%B3n-tributaria-sunat")


class SUNAT(Conector):
    fuente, metodo = "SUNAT", "Descarga directa (ZIP)"

    def __init__(self):
        self.http = Cliente(self.fuente)

    def entidades(self, con):
        return [("padron ampliado", "AMPLIADO"), ("padron reducido", "REDUCIDO")]

    def extraer(self, con, padron, historico):
        rucs = {e["ruc"] for e in empresas(con) if e["ruc"]}
        previos = {r["ruc"]: r["p"] for r in con.execute(
            "SELECT ruc, max(periodo) AS p FROM sunat_contribuyentes WHERE padron=? GROUP BY ruc", (padron,))}
        completos = rucs <= previos.keys()
        limite = date.today() - timedelta(days=ajustes()["sunat"]["dias_minimos"])
        if padron == "REDUCIDO":
            if completos and not historico and min(previos[r] for r in rucs) > limite.isoformat():
                return
            url, periodo = REDUCIDO, date.today().isoformat()
        else:
            enlaces = re.findall(r"https://www\.datosabiertos\.gob\.pe/sites/default/files/PadronRUC_(\d{6})(?:_\d+)?\.zip", (t := self.http.pedir("GET", CATALOGO).text))
            if not enlaces:
                raise FormatoInesperado("No se encontraron enlaces del padrón en datosabiertos.gob.pe")
            mes = max(enlaces)
            if completos and not historico and min(previos[r] for r in rucs) >= mes:
                return
            url, periodo = re.search(rf"https://[^\"]*PadronRUC_{mes}[^\"]*\.zip", t)[0], mes
        contenido, info = self._filtrar(url, rucs, padron)
        yield Documento(padron.lower(), f"padron_{padron.lower()}_{periodo}", url, contenido, "csv",
                        {"padron": padron, "periodo": periodo, "rucs_pedidos": sorted(rucs), **info})

    def _filtrar(self, url, rucs, padron):
        """Descarga el ZIP a un temporal, extrae las filas de interés tal como vienen y lo borra."""
        temporal = RAIZ / "data" / f"tmp_{padron.lower()}.zip"
        temporal.parent.mkdir(parents=True, exist_ok=True)
        sha, tamano = hashlib.sha256(), 0
        try:
            with self.http.pedir("GET", url, stream=True) as r, open(temporal, "wb") as f:
                for bloque in r.iter_content(1 << 20):
                    f.write(bloque)
                    sha.update(bloque)
                    tamano += len(bloque)
                esperado = int(r.headers.get("Content-Length") or 0)
            if esperado and tamano != esperado:
                raise FuenteNoDisponible(f"Descarga incompleta de SUNAT: {tamano} de {esperado} bytes")
            buscados = {x.encode() for x in rucs}
            with zipfile.ZipFile(temporal) as z, z.open(z.infolist()[0]) as f:
                lineas = [f.readline()]
                lineas += [l for l in f if l[:11] in buscados]
        except zipfile.BadZipFile as e:
            raise FuenteNoDisponible("SUNAT entregó un ZIP dañado") from e
        finally:
            temporal.unlink(missing_ok=True)
        return b"".join(lineas), {"zip_sha256": sha.hexdigest(), "zip_bytes": tamano}

    def interpretar(self, tipo, p, contenido):
        lineas = list(csv.reader(io.StringIO(contenido.decode("latin-1")), delimiter="|" if p["padron"] == "REDUCIDO" else ",",
                                 quoting=csv.QUOTE_NONE if p["padron"] == "REDUCIDO" else csv.QUOTE_MINIMAL))
        vacio = lambda x: None if x.strip() in ("", "-", "NO DISPONIBLE") else x.strip()
        filas = []
        for l in lineas[1:]:
            f = dict(ruc=l[0], padron=p["padron"], periodo=p["periodo"])
            if p["padron"] == "REDUCIDO":
                f |= dict(razon_social=vacio(l[1]), estado=vacio(l[2]), condicion=vacio(l[3]), ubigeo=vacio(l[4]))
            else:
                d = dict(zip(lineas[0], l))
                f |= dict(estado=vacio(d["Estado"]), condicion=vacio(d["Condicion"]), ubigeo=vacio(d["UBIGEO"]),
                          ciiu_rev3=vacio(d["Actividad_Economica_CIIU_revision3_Principal"]),
                          ciiu_rev3_secundaria=vacio(d["Actividad_Economica_CIIU_revision3_Secundaria"]),
                          ciiu_rev4=vacio(d["Actividad_Economica_CIIU_revision4_Principal"]))
            filas.append(("sunat_contribuyentes", f))
        if not filas:
            raise FormatoInesperado("Ninguna empresa de la muestra apareció en el padrón")
        return filas

    def al_terminar(self, con):
        ultimo = "(SELECT {} FROM sunat_contribuyentes s WHERE s.ruc=dim_empresa.ruc AND padron='{}' ORDER BY periodo DESC LIMIT 1)"
        con.execute(f"UPDATE dim_empresa SET ciiu_rev4={ultimo.format('ciiu_rev4', 'AMPLIADO')}, "
                    f"estado_sunat={ultimo.format('estado', 'REDUCIDO')}, condicion_sunat={ultimo.format('condicion', 'REDUCIDO')} "
                    "WHERE ruc IS NOT NULL")
