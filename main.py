"""Consola de la plataforma. Ayuda: python main.py --help"""
import argparse
import logging
import sys
from collections import Counter
from logging.handlers import RotatingFileHandler

from config import RAIZ
from connectors import CONECTORES
from database import db, universo

PENDIENTES = {"record_flow": "grabación de flujos web (Fase 3)",
              "run_flow": "ejecución de flujos web (Fase 3)"}


def argumentos():
    p = argparse.ArgumentParser(description="Plataforma local de inteligencia financiera y bursátil (BVL)")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--update", choices=["all", *CONECTORES], help="actualiza una fuente o todas")
    g.add_argument("--process", action="store_true", help="reinterpreta los originales y recalcula los motores, sin internet")
    g.add_argument("--validate", action="store_true", help="ejecuta los controles de calidad")
    g.add_argument("--status", action="store_true", help="estado de fuentes y base de datos")
    g.add_argument("--universe", action="store_true", help="muestra las empresas, criterios y cobertura")
    g.add_argument("--forecast", action="store_true", help="actualiza modelos, proyecciones y escenarios, sin internet")
    g.add_argument("--export", action="store_true", help="genera los Excel, la base maestra, el tablero y la página web desde la base")
    g.add_argument("--budget", action="store_true", help="compara presupuesto y real: la referencia y tu plantilla de mi_presupuesto, sin internet")
    g.add_argument("--universe-refresh", action="store_true", help="revisa la muestra con datos actuales y propone cambios, sin aplicarlos")
    g.add_argument("--record-flow", action="store_true", help="(pendiente)")
    g.add_argument("--run-flow", metavar="FUENTE", help="(pendiente)")
    p.add_argument("--historico", action="store_true", help="con --update: vuelve a pedir toda la historia desde 2015")
    return p.parse_args()


def preparar_logs():
    (RAIZ / "logs").mkdir(exist_ok=True)
    archivo = RotatingFileHandler(RAIZ / "logs" / "plataforma.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[archivo, logging.StreamHandler(sys.stdout)])


def mostrar_estado(con):
    print("FUENTES")
    for f in con.execute("SELECT f.id_fuente, m.* FROM dim_fuente f LEFT JOIN metadata_fuentes m USING (id_fuente)"):
        print(f"  {f['id_fuente']:<7}{f['ultimo_estado'] or 'SIN EJECUTAR':<28}último éxito: {(f['ultimo_exito'] or '-').replace('T', ' ')}")
    print("\nBASE DE DATOS", db.ruta_base())
    for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND (name LIKE 'fact_%' OR name IN ('smv_presentaciones','sunat_contribuyentes')) ORDER BY 1").fetchall():
        n = con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
        print(f"  {t:<28}{n:>10,}".replace(",", " "))
    u = con.execute("SELECT * FROM log_actualizacion ORDER BY id_ejecucion DESC LIMIT 1").fetchone()
    if u:
        print(f"\nÚLTIMA EJECUCIÓN  {u['comando']} | {u['inicio'].replace('T', ' ')} | {u['estado'] or 'en curso o interrumpida'}")
    n = con.execute("SELECT count(valor), count(*) - count(valor), max(id_periodo) FROM fact_ratios_financieros").fetchone()
    print(f"\nMOTORES\n  Finanzas corporativas   {n[0]} indicadores, {n[1]} vacíos, hasta {n[2] or '-'}")
    n = con.execute("SELECT count(valor), count(*) - count(valor), max(fecha) FROM fact_riesgo").fetchone()
    print(f"  Inversión y riesgo      {n[0]} medidas, {n[1]} vacías, hasta {n[2] or '-'}")
    n = con.execute("SELECT count(*), sum(estado='EJECUTADO'), max(fecha_corte) FROM fact_modelos WHERE tipo NOT IN ('REGRESION_MULTIPLE','BACKTEST_VAR')").fetchone()
    print(f"  Modelos y proyecciones  {n[1] or 0} ejecutados, {n[0] - (n[1] or 0)} no ejecutados, hasta {n[2] or '-'}")


def mostrar_universo(con):
    from validation.cobertura import resumen_cobertura
    cfg = universo.universo()
    r = cfg["reglas"]
    print(f"MUESTRA versión {cfg['version']}")
    print(f"Criterios: negocia >= {r['frecuencia_12m_min']} % de las ruedas (12 meses) y >= {r['frecuencia_historica_min']} % desde 2015; "
          f"{r['anios_eeff_min']} años y {r['trimestres_eeff_min']} trimestres en la SMV; máximo {r['maximo_por_sector']} por sector.\n")
    cobertura = {c["ticker"]: c for c in resumen_cobertura(con)}
    print(f"{'ID':<8}{'Ticker':<10}{'Empresa':<21}{'Sector':<22}{'Base':<13}{'Precios desde':<15}{'Anual':<8}{'Trim.':<8}Pendiente")
    for e in con.execute("SELECT e.*, a.ticker, s.nombre sector FROM dim_muestra_empresas m JOIN dim_empresa e USING (id_empresa) JOIN dim_activo_financiero a ON a.id_activo=m.id_activo JOIN dim_sector s USING (id_sector) WHERE en_muestra=1 ORDER BY 1"):
        c = cobertura.get(e["ticker"], {})
        print(f"{e['id_empresa']:<8}{e['ticker']:<10}{e['nombre_comercial']:<21}{e['sector']:<22}{e['base_principal']:<13}"
              f"{c.get('precios_desde') or '-':<15}{c.get('anual', '-'):<8}{c.get('trimestral', '-'):<8}{c.get('pendiente') or ''}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    a = argumentos()
    for nombre, que in PENDIENTES.items():
        if getattr(a, nombre):
            print(f"Todavía no disponible: {que}.")
            return 3
    preparar_logs()
    con = db.conectar()
    db.crear_esquema(con)
    if a.update:
        import orchestrator
        r = orchestrator.actualizar(con, list(CONECTORES) if a.update == "all" else [a.update], a.historico)
        ruta = orchestrator.guardar_reporte(r)
        print("\n" + orchestrator.texto_reporte(r) + f"\n\nReporte: {ruta}")
        return 1 if r["estado"] == "FALLIDO" else 0
    universo.sincronizar(con)
    if a.process:
        import orchestrator
        r = orchestrator.reprocesar(con)
        print(f"Originales reinterpretados: {r['nuevos']} nuevos, {r['modificados']} modificados, {r['rechazados']} rechazados, {r['errores']} errores")
        print("\n".join(orchestrator.lineas_motores(r["motores"])))
        return 1 if r["errores"] or any(m["estado"] != "EXITOSO" for m in r["motores"]) else 0
    elif a.forecast:
        import orchestrator
        motores = orchestrator.pronosticar(con)
        print("\n".join(orchestrator.lineas_motores(motores)))
        return 1 if any(m["estado"] != "EXITOSO" for m in motores) else 0
    elif a.budget:
        import orchestrator
        from export import presupuesto
        motores = orchestrator.presupuestar(con)
        print("\n".join(orchestrator.lineas_motores(motores)))
        archivos, avisos = presupuesto.exportar_propio(con)
        print("\n".join([f"Mi presupuesto: {x}" for x in archivos] + [f"Revisar: {x}" for x in avisos]) or "Mi presupuesto: la plantilla está vacía (carpeta mi_presupuesto)")
        return 1 if avisos or any(m["estado"] != "EXITOSO" for m in motores) else 0
    elif a.export:
        from export import base_maestra, corporativo, empresas, macro, mercado, presupuesto, web
        fallos = 0
        for libro in (corporativo, mercado, macro, empresas, presupuesto, base_maestra, web):
            try:
                print("Generado:", libro.exportar(con))
            except RuntimeError as e:
                print(e)
                fallos = 1
        return fallos
    elif a.validate:
        from validation import calidad
        filas, ruta = calidad.ejecutar(con)
        for (control, nivel), n in sorted(Counter((f[0], f[1]) for f in filas).items()):
            print(f"  {nivel:<7}{control:<26}{n:>5}")
        for f in [f for f in filas if f[1] == "ERROR"][:20]:
            print("  ERROR", *f[2:])
        print(f"\nDetalle: {ruta}")
        return 1 if any(f[1] == "ERROR" for f in filas) else 0
    elif a.status:
        mostrar_estado(con)
    elif a.universe:
        mostrar_universo(con)
    elif a.universe_refresh:
        from export import empresas
        from extraction.http import FuenteNoDisponible, IntervencionRequerida
        from selection import revision
        try:
            print("\n" + revision.texto(revision.ejecutar(con)))
        except (FuenteNoDisponible, IntervencionRequerida) as e:
            print(f"No se pudo revisar la muestra; no se registró ninguna propuesta. {e}")
            return 1
        try:
            print("Excel:", empresas.exportar(con))
        except (RuntimeError, OSError) as e:
            print(f"La propuesta quedó registrada, pero no se actualizó el Excel: {e}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrumpido. Lo ya publicado se conserva; al repetir el comando continúa donde quedó.")
        sys.exit(130)
