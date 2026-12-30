"""Lo que ejecuta el botón ACTUALIZAR.bat: actualiza todo, revisa la calidad y resume el resultado en palabras simples."""
import ctypes
import json
import msvcrt
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
EXCEL = RAIZ / "exports"
PASOS = {"BCRP": "Banco Central (inflación, dólar, tasas)", "SUNAT": "SUNAT (datos de las empresas)", "BVL": "Bolsa de Valores (precios y dividendos)", "SMV": "SMV (estados financieros)"}


def abiertos(carpeta=EXCEL):
    """Libros que Excel tiene abiertos: Windows no permite reemplazarlos."""
    salida = []
    for f in carpeta.rglob("*.xlsx"):
        if f.name.startswith("~"):
            continue
        try:
            with open(f, "r+b"):
                pass
        except PermissionError:
            salida.append(f.name)
    return sorted(salida)


def paso(linea):
    """Texto simple para una línea del registro, o None si no interesa al usuario."""
    m = re.search(r"INFO MOTOR \| (.+)", linea)
    if m:
        return f"Calculando: {m[1].strip()}"
    m = re.search(r"INFO (BCRP|SUNAT|BVL|SMV) \|", linea)
    return f"Descargando: {PASOS[m[1]]}" if m else None


def correr(comando):
    """Ejecuta main.py mostrando cada paso una sola vez. Devuelve el código de salida y el texto completo."""
    p = subprocess.Popen([sys.executable, "-u", str(RAIZ / "main.py"), *comando], cwd=RAIZ, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", env=os.environ | {"PYTHONIOENCODING": "utf-8"})
    vistos, lineas = set(), []
    for linea in p.stdout:
        lineas.append(linea)
        t = paso(linea)
        if t and t not in vistos:
            vistos.add(t)
            print(f"  {time.strftime('%H:%M')}  {t}", flush=True)
    return p.wait(), "".join(lineas)


def resumen(r):
    """Líneas finales a partir del resumen guardado por la actualización."""
    L = []
    for f in r["fuentes"]:
        nombre, cambios = PASOS.get(f["fuente"], f["fuente"]), f["nuevos"] + f["modificados"]
        if f["estado"] == "FALLIDO":
            L.append(f"[X]  {nombre}: no respondió. Se conservan los datos anteriores.")
        elif "INTERVENCI" in f["estado"]:
            L.append(f"[!]  {nombre}: la página pide una acción tuya. Mira el reporte.")
        else:
            L.append(f"[OK] {nombre}: " + (f"{cambios:,} datos nuevos o corregidos".replace(",", " ") if cambios else "sin novedades")
                     + (f" ({f['errores']} avisos en el reporte)" if f["errores"] else ""))
    fallidos = [m for m in r["motores"] if m["estado"] != "EXITOSO"]
    L += [f"[X]  {m['motor']}: {m['resumen']}" for m in fallidos] or ["[OK] Cálculos, la base maestra, los Excel de detalle y la página web actualizados"]
    return L


def _ultima():
    import sqlite3
    from config import ajustes
    con = sqlite3.connect(RAIZ / ajustes()["general"]["base_datos"])
    try:
        return con.execute("SELECT id_ejecucion, resumen_json FROM log_actualizacion ORDER BY id_ejecucion DESC LIMIT 1").fetchone() or (0, None)
    finally:
        con.close()


def mi_presupuesto():
    """Compara la plantilla del usuario. Un error en ella no afecta al resto de la actualización."""
    from database import db
    from export.presupuesto import exportar_propio
    con = db.conectar()
    try:
        archivos, avisos = exportar_propio(con)
    except Exception as e:
        archivos, avisos = [], [str(e)]
    finally:
        con.close()
    return (["[OK] Tu presupuesto comparado (carpeta mi_presupuesto, resultados)"] if archivos else []) + [f"[!]  Tu presupuesto: {x}" for x in avisos]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    print("\n  ACTUALIZACIÓN DE LA PLATAFORMA FINANCIERA\n  " + "=" * 45)
    (RAIZ / "logs").mkdir(exist_ok=True)
    candado = open(RAIZ / "logs" / "actualizar.lock", "w")
    try:
        msvcrt.locking(candado.fileno(), msvcrt.LK_NBLCK, 1)      # se libera solo al cerrar la ventana
    except OSError:
        print("\n  Ya hay una actualización en curso en otra ventana. Espera a que termine.")
        return 1
    while libros := abiertos():
        input(f"\n  Cierra estos archivos en Excel o Power BI y presiona Enter:\n    " + "\n    ".join(libros) + "\n")
    print("\n  Suele tardar entre 15 y 30 minutos. Puedes seguir usando la computadora,\n  pero no cierres esta ventana ni abras los Excel.\n")
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)    # evita que Windows se suspenda mientras corre
    anterior = _ultima()[0] if (RAIZ / "data" / "financial.db").exists() else 0
    codigo, texto = correr(["--update", "all"])
    ejecucion, datos = _ultima()
    if ejecucion == anterior or not datos:
        print("\n  [X] La actualización no terminó. Los datos anteriores se conservan.\n      Últimas líneas:\n" + "\n".join("      " + x for x in texto.splitlines()[-6:]))
        return 1
    r = json.loads(datos)
    print("\n  RESULTADO\n  " + "-" * 45 + "\n" + "\n".join("  " + x for x in resumen(r)))
    if correr(["--validate"])[0]:
        print("  [!]  La revisión de calidad encontró errores: mira el archivo calidad más reciente en la carpeta reports.")
    else:
        print("  [OK] Revisión de calidad sin errores")
    for x in mi_presupuesto():
        print("  " + x)
    reporte = re.search(r"Reporte: (.+)", texto)
    print(f"\n  Duró {r['segundos'] / 60:.0f} minutos." + (f" Reporte: {Path(reporte[1].strip()).name} (carpeta reports)" if reporte else ""))
    if "--sin-abrir" not in sys.argv:
        os.startfile(EXCEL)
    return codigo


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n  Interrumpido. Lo descargado se conserva; vuelve a presionar el botón para continuar.")
        sys.exit(130)
