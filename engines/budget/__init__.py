"""Presupuesto contra resultado real: referencia calculada (motor) y presupuesto cargado por el usuario (propio)."""
FAVORABLE, DESFAVORABLE, EN_LINEA = "FAVORABLE", "DESFAVORABLE", "EN LÍNEA"

# Líneas del estado de resultados, en orden. Los costos y gastos son negativos: cada utilidad es la suma de lo anterior.
LINEAS = {"ventas": "Ventas", "costo": "Costo de ventas", "utilidad_bruta": "Utilidad bruta", "gastos_ventas": "Gastos de ventas", "gastos_administracion": "Gastos de administración",
          "otros_operativos": "Otros operativos", "utilidad_operativa": "Utilidad operativa", "financieros_otros": "Resultado financiero y otros",
          "utilidad_antes_impuestos": "Utilidad antes de impuestos", "impuestos_otros": "Impuestos y otros", "utilidad_neta": "Utilidad neta",
          "depreciacion": "Depreciación y amortización", "ebitda": "EBITDA"}
LINEAS_BANCO = {**LINEAS, "ventas": "Ingresos", "costo": "Intereses y otros costos", "utilidad_bruta": "Margen bruto", "gastos_ventas": "Provisión para créditos"}
UTILIDADES = ("utilidad_bruta", "utilidad_operativa", "utilidad_antes_impuestos", "utilidad_neta", "ebitda")
# Datos adicionales, fuera de la suma: EBITDA = utilidad operativa + depreciación y amortización. Vacíos si la empresa no la informa.
ADICIONALES = ("depreciacion", "ebitda")
INFORMATIVO = "INFORMATIVO"     # la depreciación no se califica: ya está dentro de los costos y gastos


def nombres(plan):
    return LINEAS_BANCO if plan == "FINANCIERO" else LINEAS


def comparar(presupuesto, real, tolerancia, gasto=False, utilidad=False):
    """(diferencia, diferencia %, estado). `gasto`: importe positivo que conviene que sea menor.

    El % queda vacío si el presupuesto es cero, o si es una utilidad presupuestada como pérdida: no tendría sentido.
    """
    if presupuesto is None or real is None:
        return None, None, None
    d = real - presupuesto
    pct = None if presupuesto == 0 or (utilidad and presupuesto < 0) else d / abs(presupuesto)
    if d == 0 or (pct is not None and abs(pct) <= tolerancia):
        return d, pct, EN_LINEA
    return d, pct, FAVORABLE if (d < 0) == gasto else DESFAVORABLE
