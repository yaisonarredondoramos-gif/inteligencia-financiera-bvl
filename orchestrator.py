"""Orquestador: ejecuta los conectores, publica en la base y arma el reporte de cada corrida."""
import json
import logging
import time
import traceback
from datetime import datetime

from config import RAIZ
from connectors import CONECTORES
from connectors.base import Fallo
from database import db, universo
from extraction.http import FuenteNoDisponible, IntervencionRequerida, archivar, leer_original, registrar
from transformation.eeff import FormatoInesperado
from validation.cobertura import actualizar_cobertura, resumen_cobertura
from validation.reglas import validar

log = logging.getLogger("actualizacion")
FALLOS_SEGUIDOS_MAX = 3
CONTADORES = ("nuevos", "modificados", "iguales", "rechazados")


def _error(con, ejec, fuente, entidad, mensaje, detalle=None):
    log.error("%s | %s | %s", fuente, entidad, mensaje)
    con.execute("INSERT INTO log_errores (id_ejecucion,id_fuente,entidad,mensaje,detalle,fecha) VALUES (?,?,?,?,?,?)",
                (ejec, fuente, entidad, mensaje, detalle, db.ahora()))


def _publicar(con, ejec, conector, entidad, doc):
    """Archiva el original y publica su contenido en una sola transacción."""
    ruta, sha = archivar(conector.fuente, doc.nombre, doc.contenido, doc.extension)
    registros = conector.interpretar(doc.tipo, doc.parametros, doc.contenido)
    with db.transaccion(con):
        conector.antes_de_publicar(con, doc)
        ext = registrar(con, ejec, conector.fuente, doc.tipo, doc.url, doc.parametros, ruta, sha, len(doc.contenido), db.ahora())
        for _, f in registros:
            f["id_fuente"], f["id_extraccion"] = conector.fuente, ext
        return db.publicar_lote(con, ejec, conector.fuente, entidad, registros, validar)


def ejecutar_fuente(con, ejec, nombre, historico=False, conector=None):
    inicio, conector = time.monotonic(), conector or CONECTORES[nombre]()
    r = dict(fuente=conector.fuente, documentos=0, errores=0, **dict.fromkeys(CONTADORES, 0), detalle=[])
    seguidos, estado, sin_error = 0, None, 0
    entidades = conector.entidades(con)
    for i, (entidad, objeto) in enumerate(entidades, 1):
        log.info("%s | %d/%d %s", conector.fuente, i, len(entidades), entidad)
        errores_antes = r["errores"]
        try:
            for doc in conector.extraer(con, objeto, historico):
                if isinstance(doc, Fallo):
                    r["errores"] += 1
                    r["detalle"].append(doc.mensaje)
                    _error(con, ejec, conector.fuente, entidad, doc.mensaje)
                    continue
                try:
                    n = _publicar(con, ejec, conector, entidad, doc)
                except FormatoInesperado as e:
                    r["errores"] += 1
                    r["detalle"].append(f"{doc.nombre}: {e}")
                    _error(con, ejec, conector.fuente, entidad, f"{doc.nombre}: {e}")
                    continue
                r["documentos"] += 1
                for c in CONTADORES:
                    r[c] += n[c]
            seguidos = 0
            sin_error += r["errores"] == errores_antes
        except IntervencionRequerida as e:
            r["errores"] += 1
            r["detalle"].append(str(e))
            _error(con, ejec, conector.fuente, entidad, str(e))
            estado = "PENDIENTE DE INTERVENCIÓN"
            break
        except Exception as e:      # el fallo de una entidad no detiene a las demás
            r["errores"] += 1
            r["detalle"].append(f"{entidad}: {e}")
            _error(con, ejec, conector.fuente, entidad, f"{type(e).__name__}: {e}", traceback.format_exc())
            seguidos += 1
            if isinstance(e, FuenteNoDisponible) and seguidos >= FALLOS_SEGUIDOS_MAX:
                r["detalle"].append(f"Se detuvo la fuente tras {seguidos} fallos seguidos")
                estado = "FALLIDO" if r["documentos"] == 0 else "EXITOSO CON OBSERVACIONES"
                break
    if r["documentos"]:
        with db.transaccion(con):
            conector.al_terminar(con)
    if estado is None:
        if r["errores"] and not r["documentos"] and not sin_error:
            estado = "FALLIDO"
        else:
            estado = "EXITOSO CON OBSERVACIONES" if r["errores"] or r["rechazados"] else "EXITOSO"
    r["estado"], r["segundos"] = estado, round(time.monotonic() - inicio, 1)
    ok = db.ahora() if estado.startswith("EXITOSO") else None
    con.execute("INSERT INTO metadata_fuentes VALUES (?,?,?,?,?,?) ON CONFLICT(id_fuente) DO UPDATE SET ultima_consulta=excluded.ultima_consulta, "
                "ultimo_exito=coalesce(excluded.ultimo_exito, ultimo_exito), ultimo_estado=excluded.ultimo_estado, observaciones=excluded.observaciones",
                (conector.fuente, conector.metodo, db.ahora(), ok, estado, "; ".join(r["detalle"][:5]) or None))
    return r


def _corporativo(con):
    from engines.corporate import motor
    _, calculados, vacios = motor.calcular(con)
    return f"{calculados} indicadores y {vacios} vacíos con su motivo"


def _mercado(con):
    from engines.market import motor
    r = motor.calcular(con)
    texto = f"{r['metricas']} medidas de riesgo, {r['vacias']} vacías con su motivo y {r['rendimientos']} rendimientos hasta {r['corte']}"
    if r["puntos_errados_indice"]:
        texto += f"; puntos errados del índice excluidos: {', '.join(r['puntos_errados_indice'])}"
    return texto


def _modelos(con):
    from forecasting import motor
    r = motor.calcular(con)
    return f"{r['ejecutados']} modelos ejecutados, {r['no_ejecutados']} no ejecutados con su motivo, {r['proyecciones']} proyecciones y {r['escenarios']} resultados de escenarios"


def _presupuesto(con):
    from engines.budget import motor
    r = motor.calcular(con)
    return f"{r['calculados']} presupuestos de referencia (empresa y año), de {r['desde']} a {r['hasta']}; {r['sin_base']} sin datos suficientes"


# Los modelos van después de los dos motores: usan sus resultados.
def _credito(con):
    from engines.credit.motor import calcular
    r = calcular(con)
    return f"{r['empresas']} empresas y {r['periodos']} informes con nivel estimado; {r['no_aplica']} entidades financieras fuera del modelo"


MOTORES = {"Finanzas corporativas": _corporativo, "Inversión y riesgo": _mercado, "Modelos y proyecciones": _modelos, "Presupuesto de referencia": _presupuesto, "Nivel crediticio estimado": _credito}
LIBROS = {"Excel de finanzas corporativas": "corporativo", "Excel de inversión y riesgo": "mercado", "Excel macroeconómico": "macro", "Excel de las empresas": "empresas", "Excel y tablero de presupuesto": "presupuesto", "Base maestra": "base_maestra", "Página web": "web"}


def exportar_libro(con, modulo):
    from importlib import import_module
    return str(import_module(f"export.{modulo}").exportar(con))


def procesar_motores(con, ejec, motores=tuple(MOTORES), libros=tuple(LIBROS)):
    """Calcula y exporta paso a paso: el fallo de uno no detiene a los demás ni afecta a los datos extraídos."""
    resultados = []
    for nombre in (*motores, *libros):
        log.info("MOTOR | %s", nombre)
        r = dict(motor=nombre, estado="EXITOSO", resumen="", excel=None)
        try:
            if nombre in MOTORES:
                r["resumen"] = MOTORES[nombre](con)
            else:
                r["excel"] = exportar_libro(con, LIBROS[nombre])
        except Exception as e:
            r["estado"], r["resumen"] = "FALLIDO", str(e)
            _error(con, ejec, "MOTOR", nombre, f"{type(e).__name__}: {e}", traceback.format_exc())
        resultados.append(r)
    return resultados


def lineas_motores(motores):
    return [f"{m['motor']}: {m['estado']} | {m['excel'] or m['resumen']}" for m in motores]


def actualizar(con, fuentes, historico=False):
    inicio, t0 = db.ahora(), time.monotonic()
    respaldo = db.respaldar(con)
    if respaldo:
        log.info("Respaldo: %s", respaldo.name)
    universo.sincronizar(con)
    ejec = con.execute("INSERT INTO log_actualizacion (comando,inicio) VALUES (?,?)",
                       (f"update {' '.join(fuentes)}{' --historico' if historico else ''}", inicio)).lastrowid
    resultados = []
    try:
        for f in fuentes:
            try:
                resultados.append(ejecutar_fuente(con, ejec, f, historico))
            except Exception as e:
                _error(con, ejec, f.upper(), "-", f"{type(e).__name__}: {e}", traceback.format_exc())
                resultados.append(dict(fuente=f.upper(), documentos=0, errores=1, **dict.fromkeys(CONTADORES, 0),
                                       detalle=[str(e)], estado="FALLIDO", segundos=0))
        actualizar_cobertura(con)
        motores = procesar_motores(con, ejec)
    except KeyboardInterrupt:
        con.execute("UPDATE log_actualizacion SET fin=?, estado='INTERRUMPIDA' WHERE id_ejecucion=?", (db.ahora(), ejec))
        raise
    estados = {r["estado"] for r in resultados} | ({"EXITOSO CON OBSERVACIONES"} if any(m["estado"] != "EXITOSO" for m in motores) else set())
    general = ("EXITOSO" if estados == {"EXITOSO"} else "FALLIDO" if estados == {"FALLIDO"} else "EXITOSO CON OBSERVACIONES")
    resumen = dict(id_ejecucion=ejec, inicio=inicio, estado=general, segundos=round(time.monotonic() - t0, 1), fuentes=resultados, motores=motores,
                   cobertura=resumen_cobertura(con))
    con.execute("UPDATE log_actualizacion SET fin=?, estado=?, resumen_json=? WHERE id_ejecucion=?",
                (db.ahora(), general, json.dumps(resumen, ensure_ascii=False), ejec))
    return resumen


def pronosticar(con):
    """Actualiza modelos y proyecciones con los datos y resultados que ya están en la base, y los tres Excel que los contienen."""
    ejec = con.execute("INSERT INTO log_actualizacion (comando,inicio) VALUES ('forecast',?)", (db.ahora(),)).lastrowid
    motores = procesar_motores(con, ejec, ["Modelos y proyecciones"], [*list(LIBROS)[:3], "Página web"])
    estado = "FALLIDO" if motores[0]["estado"] != "EXITOSO" else "EXITOSO" if all(m["estado"] == "EXITOSO" for m in motores) else "PARCIAL"
    con.execute("UPDATE log_actualizacion SET fin=?, estado=?, resumen_json=? WHERE id_ejecucion=?", (db.ahora(), estado, json.dumps(motores, ensure_ascii=False), ejec))
    return motores


def presupuestar(con):
    """Recalcula solo el presupuesto de referencia, su Excel y su tablero. Tarda segundos y no usa internet."""
    ejec = con.execute("INSERT INTO log_actualizacion (comando,inicio) VALUES ('budget',?)", (db.ahora(),)).lastrowid
    motores = procesar_motores(con, ejec, ["Presupuesto de referencia", "Nivel crediticio estimado"], ["Excel y tablero de presupuesto"])
    estado = "EXITOSO" if all(m["estado"] == "EXITOSO" for m in motores) else "FALLIDO"
    con.execute("UPDATE log_actualizacion SET fin=?, estado=?, resumen_json=? WHERE id_ejecucion=?", (db.ahora(), estado, json.dumps(motores, ensure_ascii=False), ejec))
    return motores


def reprocesar(con):
    """Vuelve a interpretar los originales guardados, sin internet. Útil al corregir un intérprete."""
    db.respaldar(con)
    universo.sincronizar(con)
    ejec = con.execute("INSERT INTO log_actualizacion (comando,inicio) VALUES ('process',?)", (db.ahora(),)).lastrowid
    con.execute("DELETE FROM stg_registros WHERE estado='RECHAZADO'")      # se vuelven a evaluar todos
    total, errores, vistos = dict.fromkeys(CONTADORES, 0), 0, set()
    conectores = {c.fuente: c() for c in CONECTORES.values()}
    # Del más reciente al más antiguo: una versión vieja no pisa a una nueva.
    for x in con.execute("SELECT * FROM log_extraccion WHERE tipo NOT LIKE '%_descartado' ORDER BY id_extraccion DESC").fetchall():
        c = conectores[x["id_fuente"]]
        try:
            filas = []
            for tabla, f in c.interpretar(x["tipo"], json.loads(x["parametros_json"]), leer_original(x["archivo_original"])):
                k = (tabla, *(f[i] for i in db.CLAVES[tabla]))
                if k not in vistos:
                    vistos.add(k)
                    filas.append((tabla, {**f, "id_fuente": x["id_fuente"], "id_extraccion": x["id_extraccion"]}))
            with db.transaccion(con):
                n = db.publicar_lote(con, ejec, x["id_fuente"], f"extraccion {x['id_extraccion']}", filas, validar)
            for i in CONTADORES:
                total[i] += n[i]
        except (FormatoInesperado, OSError) as e:
            errores += 1
            _error(con, ejec, x["id_fuente"], x["archivo_original"], str(e))
    for c in conectores.values():
        with db.transaccion(con):
            c.al_terminar(con)
    actualizar_cobertura(con)
    estado = "EXITOSO CON OBSERVACIONES" if errores else "EXITOSO"
    con.execute("UPDATE log_actualizacion SET fin=?, estado=?, resumen_json=? WHERE id_ejecucion=?",
                (db.ahora(), estado, json.dumps(total), ejec))
    motores = procesar_motores(con, ejec)
    return {**total, "errores": errores, "estado": estado, "motores": motores}


def texto_reporte(r):
    n = lambda v: f"{v:,}".replace(",", " ")
    s = lambda c: sum(f[c] for f in r["fuentes"])
    L = ["ACTUALIZACIÓN GENERAL", "=" * 78, f"Inicio: {r['inicio'].replace('T', ' ')}    Duración: {r['segundos'] / 60:.1f} min    Estado: {r['estado']}", "",
         f"{'Fuente':<8}{'Estado':<28}{'Docs':>6}{'Nuevos':>10}{'Modif.':>8}{'Rechaz.':>9}{'Errores':>9}"]
    for f in r["fuentes"]:
        L.append(f"{f['fuente']:<8}{f['estado']:<28}{n(f['documentos']):>6}{n(f['nuevos']):>10}{n(f['modificados']):>8}{n(f['rechazados']):>9}{f['errores']:>9}")
    L += [f"{'Total':<36}{n(s('documentos')):>6}{n(s('nuevos')):>10}{n(s('modificados')):>8}{n(s('rechazados')):>9}{s('errores'):>9}", ""]
    detalles = [(f["fuente"], d) for f in r["fuentes"] for d in f["detalle"]]
    if detalles:
        L += ["Errores y observaciones:"] + [f"  - {a}: {b[:200]}" for a, b in detalles[:25]]
        if len(detalles) > 25:
            L.append(f"  ... y {len(detalles) - 25} más (tabla log_errores)")
        L.append("")
    L += ["Cobertura por empresa", f"{'Ticker':<10}{'Precios hasta':<15}{'EEFF anual':<13}{'EEFF trim.':<13}{'Último trim.':<14}{'Pendiente'}"]
    for c in r["cobertura"]:
        L.append(f"{c['ticker']:<10}{c['precios_hasta'] or '-':<15}{c['anual']:<13}{c['trimestral']:<13}{c['ultimo_trimestre'] or '-':<14}{c['pendiente'] or 'nada'}")
    L += ["", "Motores y Excel"]
    L += [f"  {x}" for x in lineas_motores(r["motores"])]
    return "\n".join(L)


def guardar_reporte(r):
    ruta = RAIZ / "reports" / f"actualizacion_{datetime.now():%Y%m%d_%H%M%S}.txt"
    ruta.parent.mkdir(exist_ok=True)
    ruta.write_text(texto_reporte(r).replace(f"{RAIZ}\\", ""), encoding="utf-8")
    return ruta
