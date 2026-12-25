"""Conversión de números, textos y fechas en español."""
import calendar
import re
import unicodedata
from datetime import date

MESES = {m: i for i, m in enumerate(
    "ene feb mar abr may jun jul ago sep oct nov dic".split(), 1)} | {"set": 9}


def mes(texto):
    m = MESES.get(texto.strip().lower()[:3])
    if not m:
        raise ValueError(f"Mes no reconocido: {texto!r}")
    return m


def fin_de_mes(anio, m):
    return date(anio, m, calendar.monthrange(anio, m)[1]).isoformat()


def numero(texto):
    """'1,234' -> 1234.0; '(1,234)' -> -1234.0; '' -> None."""
    t = (texto or "").replace("\xa0", "").replace(" ", "").replace(",", "")
    if t in ("", "-"):
        return None
    negativo = t.startswith("(") and t.endswith(")")
    v = float(t.strip("()"))
    return -v if negativo else v


def normalizar(texto):
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", t).strip("_")


def fecha_bcrp(texto):
    """'16.Dic.26' | 'Ene.2015' | 'T4.25' | '2015' -> fecha ISO (fin de periodo)."""
    p = texto.strip().split(".")
    if len(p) == 3:
        return date(2000 + int(p[2]) if len(p[2]) == 2 else int(p[2]), mes(p[1]), int(p[0])).isoformat()
    if len(p) == 2:
        anio = int(p[1]) + (2000 if len(p[1]) == 2 else 0)
        if re.fullmatch(r"T[1-4]", p[0]):
            return fin_de_mes(anio, int(p[0][1]) * 3)
        return fin_de_mes(anio, mes(p[0]))
    if re.fullmatch(r"\d{4}", texto.strip()):
        return f"{texto.strip()}-12-31"
    raise ValueError(f"Periodo del BCRP no reconocido: {texto!r}")


def fecha_hora_smv(texto):
    """'30/10/2025 06:27:13 p.m.' -> '2025-10-30T18:27:13'."""
    m = re.search(r"(\d{2})/(\d{2})/(\d{4}) (\d{1,2}):(\d{2}):(\d{2}) ?([ap])?", texto)
    if not m:
        raise ValueError(f"Fecha de la SMV no reconocida: {texto!r}")
    d, me, a, h, mi, s, ap = m.groups()
    h = int(h) % 12 + (12 if ap == "p" else 0) if ap else int(h)
    return f"{a}-{me}-{d}T{h:02d}:{mi}:{s}"
