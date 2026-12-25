"""Catálogo de indicadores del motor de finanzas corporativas.

Cada fórmula recibe v(concepto) = valor del periodo, m(concepto) = promedio entre inicio y fin de los 12 meses,
y a(concepto) = valor de un año antes. Los flujos cubren siempre 12 meses.
"""
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Indicador:
    id: str
    nombre: str
    grupo: str
    unidad: str          # PORCENTAJE (0.10 = 10 %), VECES, DIAS o MILES
    plan: str
    formula: str
    calcular: Callable


class SinDato(Exception):
    """No se puede calcular; el texto es el motivo que se guarda."""


def div(numerador, denominador, que):
    if denominador <= 0:
        raise SinDato(f"{que} no es positivo")
    return numerador / denominador


def crecimiento(actual, anterior, que):
    return div(actual - anterior, anterior, f"{que} del año anterior")


def _deuda(x):
    return x("deuda_corriente") + x("deuda_no_corriente")


def _invertido(x):
    return _deuda(x) + x("patrimonio_total") - x("efectivo")


def _ebitda(v):
    return v("utilidad_operativa") + v("depreciacion")


def _fcl(v):
    return v("flujo_operacion") + v("compra_activo_fijo") + v("compra_intangibles")


def _dias_inventario(v, m):
    return 365 * div(m("inventarios"), -v("costo_ventas"), "El costo de ventas")


def _dias_cobro(v, m):
    if v("por_cobrar_relacionadas") > v("cuentas_por_cobrar"):
        raise SinDato("Vende sobre todo a empresas relacionadas: las cuentas comerciales no representan sus cobros")
    return 365 * div(m("cuentas_por_cobrar"), v("ventas"), "Las ventas")


def _dias_pago(v, m):
    return 365 * div(m("cuentas_por_pagar"), -v("costo_ventas"), "El costo de ventas")


def _ingreso_banco(v):
    return v("margen_bruto") + v("comisiones") + v("operaciones_financieras") + v("resultado_tecnico")


G, F = "GENERAL", "FINANCIERO"
P, X, D, M = "PORCENTAJE", "VECES", "DIAS", "MILES"


def _roe(v, m, a, t):
    return div(v("utilidad_atribuible"), m("patrimonio_atribuible"), "El patrimonio promedio")


INDICADORES = [Indicador(*i) for i in [
    ("razon_corriente", "Razón corriente", "Liquidez", X, G, "Activo corriente / Pasivo corriente", lambda v, m, a, t: div(v("activo_corriente"), v("pasivo_corriente"), "El pasivo corriente")),
    ("prueba_acida", "Prueba ácida", "Liquidez", X, G, "(Activo corriente - Inventarios) / Pasivo corriente", lambda v, m, a, t: div(v("activo_corriente") - v("inventarios"), v("pasivo_corriente"), "El pasivo corriente")),
    ("razon_efectivo", "Razón de efectivo", "Liquidez", X, G, "Efectivo / Pasivo corriente", lambda v, m, a, t: div(v("efectivo"), v("pasivo_corriente"), "El pasivo corriente")),
    ("capital_trabajo", "Capital de trabajo", "Liquidez", M, G, "Activo corriente - Pasivo corriente", lambda v, m, a, t: v("activo_corriente") - v("pasivo_corriente")),

    ("margen_bruto", "Margen bruto", "Rentabilidad", P, G, "Utilidad bruta / Ventas", lambda v, m, a, t: div(v("utilidad_bruta"), v("ventas"), "Las ventas")),
    ("margen_operativo", "Margen operativo", "Rentabilidad", P, G, "Utilidad operativa / Ventas", lambda v, m, a, t: div(v("utilidad_operativa"), v("ventas"), "Las ventas")),
    ("margen_ebitda", "Margen EBITDA", "Rentabilidad", P, G, "(Utilidad operativa + Depreciación y amortización) / Ventas", lambda v, m, a, t: div(_ebitda(v), v("ventas"), "Las ventas")),
    ("margen_neto", "Margen neto", "Rentabilidad", P, G, "Utilidad neta / Ventas", lambda v, m, a, t: div(v("utilidad_neta"), v("ventas"), "Las ventas")),
    ("roa", "ROA", "Rentabilidad", P, G, "Utilidad neta / Activo total promedio", lambda v, m, a, t: div(v("utilidad_neta"), m("activo_total"), "El activo")),
    ("roe", "ROE", "Rentabilidad", P, G, "Utilidad atribuible a la controladora / Patrimonio atribuible promedio", _roe),
    ("roic", "ROIC", "Rentabilidad", P, G, "Utilidad operativa x (1 - tasa general del impuesto) / (Deuda financiera + Patrimonio - Efectivo) promedio", lambda v, m, a, t: div(v("utilidad_operativa") * (1 - t), _invertido(m), "El capital invertido promedio")),

    ("pasivo_activo", "Pasivo / Activo", "Endeudamiento", P, G, "Pasivo total / Activo total", lambda v, m, a, t: div(v("pasivo_total"), v("activo_total"), "El activo")),
    ("pasivo_patrimonio", "Pasivo / Patrimonio", "Endeudamiento", X, G, "Pasivo total / Patrimonio total", lambda v, m, a, t: div(v("pasivo_total"), v("patrimonio_total"), "El patrimonio")),
    ("deuda_patrimonio", "Deuda financiera / Patrimonio", "Endeudamiento", X, G, "Otros pasivos financieros (corrientes y no corrientes) / Patrimonio total", lambda v, m, a, t: div(_deuda(v), v("patrimonio_total"), "El patrimonio")),
    ("deuda_corto_plazo", "Deuda de corto plazo", "Endeudamiento", P, G, "Deuda financiera corriente / Deuda financiera total", lambda v, m, a, t: div(v("deuda_corriente"), _deuda(v), "La deuda financiera")),
    ("deuda_neta", "Deuda financiera neta", "Endeudamiento", M, G, "Deuda financiera - Efectivo", lambda v, m, a, t: _deuda(v) - v("efectivo")),
    ("deuda_neta_ebitda", "Deuda neta / EBITDA", "Endeudamiento", X, G, "(Deuda financiera - Efectivo) / EBITDA", lambda v, m, a, t: div(_deuda(v) - v("efectivo"), _ebitda(v), "El EBITDA")),
    ("deuda_neta_ebit", "Deuda neta / Utilidad operativa", "Endeudamiento", X, G, "(Deuda financiera - Efectivo) / Utilidad operativa", lambda v, m, a, t: div(_deuda(v) - v("efectivo"), v("utilidad_operativa"), "La utilidad operativa")),
    ("cobertura_intereses", "Cobertura de intereses", "Endeudamiento", X, G, "Utilidad operativa / Gastos financieros", lambda v, m, a, t: div(v("utilidad_operativa"), -v("gastos_financieros"), "El gasto financiero")),

    ("rotacion_activos", "Rotación de activos", "Eficiencia", X, G, "Ventas / Activo total promedio", lambda v, m, a, t: div(v("ventas"), m("activo_total"), "El activo")),
    ("dias_inventario", "Días de inventario", "Eficiencia", D, G, "365 x Inventario promedio / Costo de ventas", lambda v, m, a, t: _dias_inventario(v, m)),
    ("dias_cobro", "Días de cobro", "Eficiencia", D, G, "365 x Cuentas por cobrar comerciales promedio / Ventas", lambda v, m, a, t: _dias_cobro(v, m)),
    ("dias_pago", "Días de pago", "Eficiencia", D, G, "365 x Cuentas por pagar comerciales promedio / Costo de ventas", lambda v, m, a, t: _dias_pago(v, m)),
    ("ciclo_efectivo", "Ciclo de conversión de efectivo", "Eficiencia", D, G, "Días de inventario + Días de cobro - Días de pago", lambda v, m, a, t: _dias_inventario(v, m) + _dias_cobro(v, m) - _dias_pago(v, m)),
    ("multiplicador_capital", "Multiplicador del capital (DuPont)", "Eficiencia", X, G, "Activo total promedio / Patrimonio total promedio", lambda v, m, a, t: div(m("activo_total"), m("patrimonio_total"), "El patrimonio promedio")),

    ("flujo_caja_libre", "Flujo de caja libre", "Flujo de caja", M, G, "Flujo de operación - Compras de activo fijo - Compras de intangibles", lambda v, m, a, t: _fcl(v)),
    ("flujo_operacion_ventas", "Flujo de operación / Ventas", "Flujo de caja", P, G, "Flujo de operación / Ventas", lambda v, m, a, t: div(v("flujo_operacion"), v("ventas"), "Las ventas")),
    ("calidad_utilidad", "Flujo de operación / Utilidad neta", "Flujo de caja", X, G, "Flujo de operación / Utilidad neta", lambda v, m, a, t: div(v("flujo_operacion"), v("utilidad_neta"), "La utilidad neta")),
    ("inversion_ventas", "Inversión / Ventas", "Flujo de caja", P, G, "(Compras de activo fijo + Compras de intangibles) / Ventas", lambda v, m, a, t: div(-v("compra_activo_fijo") - v("compra_intangibles"), v("ventas"), "Las ventas")),

    ("crecimiento_ventas", "Crecimiento de ventas", "Crecimiento", P, G, "Ventas / Ventas del año anterior - 1", lambda v, m, a, t: crecimiento(v("ventas"), a("ventas"), "Las ventas")),
    ("crecimiento_utilidad", "Crecimiento de la utilidad neta", "Crecimiento", P, G, "Utilidad neta / Utilidad neta del año anterior - 1", lambda v, m, a, t: crecimiento(v("utilidad_neta"), a("utilidad_neta"), "La utilidad neta")),
    ("crecimiento_activos", "Crecimiento de activos", "Crecimiento", P, G, "Activo total / Activo total del año anterior - 1", lambda v, m, a, t: crecimiento(v("activo_total"), a("activo_total"), "El activo")),

    ("fin_roa", "ROA", "Rentabilidad", P, F, "Utilidad neta / Activo total promedio", lambda v, m, a, t: div(v("utilidad_neta"), m("activo_total"), "El activo")),
    ("fin_roe", "ROE", "Rentabilidad", P, F, "Utilidad atribuible a la controladora / Patrimonio atribuible promedio", _roe),
    ("fin_margen_intereses", "Margen de intereses / Activo", "Rentabilidad", P, F, "(Ingresos - Gastos por intereses) / Activo total promedio", lambda v, m, a, t: div(v("ingresos_intereses") + v("gastos_intereses"), m("activo_total"), "El activo")),
    ("fin_margen_neto", "Margen neto", "Rentabilidad", P, F, "Utilidad neta / Ingresos de actividades ordinarias", lambda v, m, a, t: div(v("utilidad_neta"), v("ventas"), "Los ingresos")),
    ("fin_eficiencia", "Gastos de administración / Ingreso operativo", "Eficiencia", P, F, "Gastos de administración / (Margen bruto + Comisiones + Resultado técnico + Operaciones financieras)", lambda v, m, a, t: div(-v("gastos_administracion"), _ingreso_banco(v), "El ingreso operativo")),
    ("fin_costo_riesgo", "Costo del riesgo", "Riesgo de crédito", P, F, "Provisión para créditos / Cartera neta promedio", lambda v, m, a, t: div(-v("provision_creditos"), m("cartera_neta"), "La cartera")),
    ("fin_cartera_atrasada", "Cartera atrasada (aproximada)", "Riesgo de crédito", P, F, "(Vencida + En cobranza judicial) / Cartera neta. Aproxima la morosidad, no es la cifra de la SBS", lambda v, m, a, t: div(v("cartera_vencida") + v("cartera_judicial"), v("cartera_neta"), "La cartera")),
    ("fin_cartera_depositos", "Cartera / Depósitos", "Liquidez", P, F, "Cartera neta / Obligaciones con el público", lambda v, m, a, t: div(v("cartera_neta"), v("depositos"), "Los depósitos")),
    ("fin_disponible_depositos", "Disponible / Depósitos", "Liquidez", P, F, "Disponible / Obligaciones con el público", lambda v, m, a, t: div(v("efectivo"), v("depositos"), "Los depósitos")),
    ("fin_patrimonio_activo", "Patrimonio / Activo", "Endeudamiento", P, F, "Patrimonio total / Activo total (no es el ratio de capital global)", lambda v, m, a, t: div(v("patrimonio_total"), v("activo_total"), "El activo")),
    ("fin_crecimiento_cartera", "Crecimiento de la cartera", "Crecimiento", P, F, "Cartera neta / Cartera neta del año anterior - 1", lambda v, m, a, t: crecimiento(v("cartera_neta"), a("cartera_neta"), "La cartera")),
    ("fin_crecimiento_utilidad", "Crecimiento de la utilidad neta", "Crecimiento", P, F, "Utilidad neta / Utilidad neta del año anterior - 1", lambda v, m, a, t: crecimiento(v("utilidad_neta"), a("utilidad_neta"), "La utilidad neta")),
    ("fin_crecimiento_activos", "Crecimiento de activos", "Crecimiento", P, F, "Activo total / Activo total del año anterior - 1", lambda v, m, a, t: crecimiento(v("activo_total"), a("activo_total"), "El activo")),
]]
