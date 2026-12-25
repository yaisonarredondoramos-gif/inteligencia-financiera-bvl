"""Lectura de la configuración (archivos .toml de esta carpeta)."""
import tomllib
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def _leer(nombre):
    with open(RAIZ / "config" / nombre, "rb") as f:
        return tomllib.load(f)


def ajustes():
    return _leer("settings.toml")


def universo():
    return _leer("universe.toml")


def series_bcrp():
    return _leer("series_bcrp.toml")["serie"]


def plan_cuentas():
    return _leer("plan_cuentas.toml")


def riesgo():
    return _leer("riesgo.toml")


def modelos():
    return _leer("modelos.toml")


def presupuesto():
    return _leer("presupuesto.toml")
