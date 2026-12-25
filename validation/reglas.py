"""Reglas que se aplican a cada registro antes de publicarlo."""
from datetime import date

from config import ajustes


def cuadra(activo, pasivo_patrimonio):
    if not activo or not pasivo_patrimonio:
        return False
    return abs(activo - pasivo_patrimonio) <= max(2.0, abs(activo) * ajustes()["validacion"]["tolerancia_balance"])


def validar(tabla, f, _salto=ajustes()["validacion"]["salto_precio"]):
    """Devuelve (fila, None) si se publica o (None, motivo) si se rechaza."""
    f.setdefault("naturaleza_dato", "OBSERVADO")
    f.setdefault("estado_validacion", "VALIDO")
    hoy = date.today().isoformat()
    fecha = f.get("fecha")
    if "fecha" in f and (not fecha or not "1990-01-01" <= fecha <= hoy):
        return None, f"Fecha inválida: {fecha}"
    if f.get("fecha_publicacion") and f["fecha_publicacion"][:10] > hoy:
        return None, f"Fecha de publicación futura: {f['fecha_publicacion']}"

    if "valor" in f and not isinstance(f["valor"], (int, float)):
        return None, f"Valor no numérico en la fuente: {f['valor']!r}"

    if tabla == "fact_precios" and f["hubo_negociacion"]:
        c, mx, mn = f["cierre"], f["maximo"], f["minimo"]
        if c is None:
            if f["promedio"] is None:
                return None, "Hubo negociación pero no hay ningún precio"
            return f, None          # la BVL no fijó cierre ese día; no se sustituye por el promedio
        if (mx and mn and mx < mn) or (mx and c > mx * 1.0001) or (mn and c < mn * 0.9999):
            f["estado_validacion"] = "OBSERVADO"
        previo = f["cierre_anterior"]
        if previo and abs(c / previo - 1) > _salto:
            f["estado_validacion"] = "OBSERVADO"
    elif tabla == "fact_volumen" and f["cantidad"] < 0:
        return None, "Volumen negativo"
    elif tabla == "fact_dividendos":
        if f["valor"] <= 0:
            return None, "Beneficio con valor no positivo"
        if not f["fecha_corte"]:
            f["estado_validacion"] = "OBSERVADO"
    elif tabla == "fact_tipo_cambio" and not 1 < f["valor"] < 10:
        return None, f"Tipo de cambio fuera de rango: {f['valor']}"
    return f, None
