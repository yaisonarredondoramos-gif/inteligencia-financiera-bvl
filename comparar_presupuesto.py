"""Lo que ejecuta PRESUPUESTO.bat: compara presupuesto y real en segundos, sin internet, y abre el resultado."""
import os
import sys

from config import RAIZ
from engines.budget.propio import CARPETA, PLANTILLA
from export.presupuesto import TABLERO
from main import main

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n  PRESUPUESTO CONTRA REAL\n")
    sys.argv = ["main.py", "--budget"]
    propio = CARPETA / "resultados" / "Tablero_mi_presupuesto.html"
    antes = propio.stat().st_mtime if propio.exists() else 0
    codigo = main()
    tablero = RAIZ / "exports" / "detalle" / TABLERO
    if tablero.exists():
        os.startfile(tablero)
    if propio.exists() and propio.stat().st_mtime > antes:
        os.startfile(propio)
    else:
        print(f"\n  Para comparar tu presupuesto, llena {PLANTILLA}, guárdalo, ciérralo y repite.")
        os.startfile(CARPETA)
    sys.exit(codigo)
