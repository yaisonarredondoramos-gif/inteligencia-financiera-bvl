"""Reglas de selección. Funciones puras: reciben mediciones y no consultan nada."""
import re
import unicodedata
from difflib import get_close_matches
from statistics import median

CUMPLE, NO_CUMPLE, SIN_VERIFICAR = "CUMPLE", "NO CUMPLE", "SIN VERIFICAR"
ROMANOS = {"I": 1, "II": 2, "III": 3, "IV": 4}
SOCIETARIO = re.compile(r"\b(SOCIEDAD ANONIMA ABIERTA|SOCIEDAD ANONIMA|S A A|S A|SAA|SA|INC|CORP|LTD|LIMITED)\b")


def normalizar(nombre):
    """Nombre comparable: sin tildes, puntuación, forma societaria ni aclaraciones entre paréntesis."""
    t = unicodedata.normalize("NFKD", nombre.upper()).encode("ascii", "ignore").decode()
    t = re.sub(r"\([^)]*\)?", " ", t)
    t = " ".join(re.sub(r"[^A-Z0-9]+", " ", t).split())
    return " ".join(SOCIETARIO.sub(" ", t).split()) or t


def buscar_codigo(nombre, opciones):
    """(código, parecidos). Solo acepta coincidencia exacta y única del nombre normalizado: no adivina."""
    n = normalizar(nombre)
    exactos = {c for c, o in opciones if normalizar(o) == n}
    if len(exactos) == 1:
        return exactos.pop(), []
    nombres = {normalizar(o): f"{o.strip()} [{c}]" for c, o in opciones}
    return None, [nombres[x] for x in get_close_matches(n, nombres, 3, .6)]


def liquidez_anual(filas, ruedas):
    """Frecuencia y monto sobre las ruedas del último año. filas: {fecha: monto en soles} de los días con negociación."""
    montos = [m for f, m in filas.items() if f in ruedas]
    return dict(ruedas_negociadas_12m=len(montos), pct_12m=100 * len(montos) / len(ruedas) if ruedas else 0.0, mediana_miles_pen=median(montos) / 1000 if montos else 0.0)


def periodo_smv(celdas, frecuencia):
    """'2026A' o '2026T3' según la fila de la SMV; None si la fila no tiene esa forma."""
    if not re.fullmatch(r"\d{4}", celdas[0]):
        return None
    if frecuencia == "ANUAL":
        return celdas[0] + "A"
    return f"{celdas[0]}T{ROMANOS[celdas[1]]}" if celdas[1] in ROMANOS else None


def estados(cobertura, exigibles, reglas, atraso):
    """(estado, motivo, base). cobertura: {base: {frecuencia: set de periodos}}; exigibles: (anuales, trimestres)."""
    motivos = []
    for base, c in cobertura.items():
        a, t = c["ANUAL"] & set(exigibles[0]), c["TRIMESTRAL"] & set(exigibles[1])
        if len(a) < reglas["anios_eeff_min"] or len(t) < reglas["trimestres_eeff_min"]:
            motivos.append(f"{base.lower()}: {len(a)} años y {len(t)} trimestres")
        elif not t & set(exigibles[1][-1 - atraso:]):
            motivos.append(f"{base.lower()}: último trimestre {max(t)}")
        else:
            return CUMPLE, None, base
    return NO_CUMPLE, f"Estados incompletos en la SMV ({'; '.join(motivos)})", None


def elegir(candidatas, reglas):
    """Tickers elegidos: primero la más líquida de cada sector, luego por liquidez con tope por sector."""
    orden = sorted(candidatas, key=lambda c: (-c["mediana_miles_pen"], c["ticker"]))
    elegidas, por_sector = [], {}
    for limite in (reglas["minimo_por_sector"], reglas["maximo_por_sector"]):
        for c in orden:
            if len(elegidas) < reglas["tamano"] and c["ticker"] not in elegidas and por_sector.get(c["sector"], 0) < limite:
                elegidas.append(c["ticker"])
                por_sector[c["sector"]] = por_sector.get(c["sector"], 0) + 1
    return elegidas


def proponer(evaluadas, reglas):
    """Completa cada evaluada con 'propuesta' y su motivo. Una empresa de la muestra sin verificar conserva su lugar."""
    elegibles = [c for c in evaluadas if c["estado"] == CUMPLE or (c["en_muestra"] and c["estado"] == SIN_VERIFICAR)]
    elegidas = set(elegir(elegibles, reglas))
    # Una fuente caída no puede sacar a nadie: la no verificada desplaza a la última que entraría.
    fijas = {c["ticker"] for c in evaluadas if c["en_muestra"] and c["estado"] == SIN_VERIFICAR} - elegidas
    for t in fijas:
        entran = [c for c in elegibles if c["ticker"] in elegidas and not c["en_muestra"]]
        if entran:
            elegidas.remove(min(entran, key=lambda c: c["mediana_miles_pen"])["ticker"])
        elegidas.add(t)
    for c in evaluadas:
        dentro = c["ticker"] in elegidas
        if c["en_muestra"]:
            c["propuesta"] = "MANTENER" if dentro else "RETIRAR"
            if dentro and c["estado"] == SIN_VERIFICAR:
                c["motivo"] = f"Se mantiene hasta poder verificarla. {c['motivo'] or ''}".strip()
            elif not dentro and c["estado"] == CUMPLE:
                c["motivo"] = "Cumple los requisitos, pero hay empresas más líquidas o su sector llegó al tope"
        else:
            c["propuesta"] = "INCORPORAR" if dentro else "RESERVA" if c["estado"] == CUMPLE else "NO ELEGIBLE" if c["estado"] == NO_CUMPLE else "POR VERIFICAR"
            if c["propuesta"] == "RESERVA":
                c["motivo"] = "Elegible; menor liquidez o tope por sector"
    return evaluadas
