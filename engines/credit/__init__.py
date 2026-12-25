"""Nivel crediticio estimado con el puntaje Z'' de Altman para mercados emergentes. No es la calificación de una agencia."""

CONSTANTE = 3.25
# clave: (peso, nombre, qué mide)
FACTORES = {"x1": (6.56, "Capital de trabajo / Activo", "liquidez"), "x2": (3.26, "Resultados acumulados / Activo", "utilidades retenidas"),
            "x3": (6.72, "Utilidad operativa / Activo", "rentabilidad"), "x4": (1.05, "Patrimonio / Pasivo", "respaldo propio")}
# Límite inferior de cada nivel (Altman, 2005). Por debajo de 1.75: D.
NIVELES = [(8.15, "AAA"), (7.60, "AA+"), (7.30, "AA"), (7.00, "AA-"), (6.85, "A+"), (6.65, "A"), (6.40, "A-"), (6.25, "BBB+"), (5.85, "BBB"), (5.65, "BBB-"), (5.25, "BB+"),
           (4.95, "BB"), (4.75, "BB-"), (4.50, "B+"), (4.15, "B"), (3.75, "B-"), (3.20, "CCC+"), (2.50, "CCC"), (1.75, "CCC-")]
SEGURA, GRIS, RIESGO, NO_APLICA = "SEGURA", "GRIS", "RIESGO", "NO APLICA"
FUENTE = "Altman, E. (2005), An emerging market credit scoring system for corporate bonds, Emerging Markets Review 6(4)"


def puntaje(x1, x2, x3, x4):
    return CONSTANTE + sum(p * x for (p, *_), x in zip(FACTORES.values(), (x1, x2, x3, x4)))


def nivel(z):
    return next((n for limite, n in NIVELES if z >= limite), "D")


def zona(z):
    return SEGURA if z >= 5.85 else GRIS if z >= 4.50 else RIESGO
