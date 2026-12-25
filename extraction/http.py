"""Cliente HTTP común: pausas, reintentos y archivo de los documentos originales."""
import gzip
import hashlib
import json
import re
import time
from pathlib import Path

import requests

from config import RAIZ, ajustes


class FuenteNoDisponible(Exception):
    """La fuente no respondió o devolvió algo que no se puede usar."""


class IntervencionRequerida(Exception):
    """La fuente exige una acción humana (CAPTCHA, inicio de sesión, acceso denegado)."""


class Cliente:
    def __init__(self, fuente):
        cfg = ajustes()
        self.fuente = fuente
        self.http = cfg["http"]
        self.pausa = cfg["pausa"][fuente.lower()]
        self.sesion = requests.Session()
        self.sesion.headers["User-Agent"] = self.http["user_agent"]
        self._ultima = 0.0

    def pedir(self, metodo, url, **kw):
        kw.setdefault("timeout", self.http["timeout"])
        for intento in range(self.http["reintentos"]):
            time.sleep(max(0.0, self.pausa - (time.monotonic() - self._ultima)))
            try:
                r = self.sesion.request(metodo, url, **kw)
                if r.status_code in (401, 403):
                    raise IntervencionRequerida(f"{self.fuente} denegó el acceso ({r.status_code}): {url[:150]}")
                if r.status_code == 429 or r.status_code >= 500:
                    error = FuenteNoDisponible(f"HTTP {r.status_code}: {url[:150]}")
                elif r.status_code != 200:
                    raise FuenteNoDisponible(f"HTTP {r.status_code}: {url[:150]}")
                else:
                    return r
            except requests.RequestException as e:
                error = FuenteNoDisponible(f"{type(e).__name__}: {url[:150]}")
            finally:
                self._ultima = time.monotonic()
            time.sleep(2 * 2 ** intento)
        raise error


def archivar(fuente, nombre, contenido, extension):
    """Guarda el original comprimido, sin modificarlo. Mismo contenido = mismo archivo."""
    sha = hashlib.sha256(contenido).hexdigest()
    carpeta = RAIZ / "data" / "raw" / fuente.lower()
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', nombre)}_{sha[:10]}.{extension}.gz"
    if not ruta.exists():
        temporal = ruta.with_suffix(".tmp")
        temporal.write_bytes(gzip.compress(contenido, 6))
        temporal.replace(ruta)
    return ruta.relative_to(RAIZ).as_posix(), sha


def leer_original(ruta):
    return gzip.decompress((RAIZ / Path(ruta)).read_bytes())


def registrar(con, id_ejecucion, fuente, tipo, url, parametros, ruta, sha, tamano, fecha):
    return con.execute(
        "INSERT INTO log_extraccion (id_ejecucion,id_fuente,tipo,url,parametros_json,archivo_original,sha256,bytes,fecha_extraccion) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (id_ejecucion, fuente, tipo, url, json.dumps(parametros, ensure_ascii=False, sort_keys=True), ruta, sha, tamano, fecha)).lastrowid
