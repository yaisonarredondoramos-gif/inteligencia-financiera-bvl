"""Acceso a la base central: conexión, respaldo, staging y publicación con UPSERT."""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

from config import RAIZ, ajustes

CLAVES = {
    "fact_balance": ("id_empresa", "id_periodo", "base", "frecuencia", "expediente", "estado_financiero", "tipo_monto", "orden"),
    "fact_precios": ("id_activo", "fecha"),
    "fact_volumen": ("id_activo", "fecha"),
    "fact_capitalizacion": ("id_activo", "fecha"),
    "fact_dividendos": ("id_activo", "clave"),
    "fact_eventos_corporativos": ("id_empresa", "clave"),
    "fact_macro": ("id_serie", "fecha"),
    "fact_tasas": ("id_serie", "fecha"),
    "fact_tipo_cambio": ("id_serie", "fecha"),
    "sunat_contribuyentes": ("ruc", "padron", "periodo"),
    "smv_presentaciones": ("expediente", "id_empresa", "base", "frecuencia"),
}
CLAVES["fact_resultados"] = CLAVES["fact_flujo_efectivo"] = CLAVES["fact_balance"]
# Cambiar solo estas columnas no cuenta como modificación del dato.
AUDITORIA = {"id_extraccion", "id_fuente"}


def ahora():
    return datetime.now().isoformat(timespec="seconds")


def ruta_base():
    return RAIZ / ajustes()["general"]["base_datos"]


def conectar(ruta=None):
    ruta = Path(ruta) if ruta else ruta_base()
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ruta, timeout=60, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    return con


class transaccion:
    """with transaccion(con): confirma todo o no guarda nada."""

    def __init__(self, con):
        self.con = con

    def __enter__(self):
        self.con.execute("BEGIN IMMEDIATE")
        return self.con

    def __exit__(self, tipo, *_):
        self.con.execute("ROLLBACK" if tipo else "COMMIT")
        return False


def crear_esquema(con):
    con.executescript((RAIZ / "database" / "schema.sql").read_text(encoding="utf-8"))
    with transaccion(con):
        con.executemany("INSERT OR IGNORE INTO dim_fuente VALUES (?,?,?)", [
            ("BCRP", "Banco Central de Reserva del Perú", "https://estadisticas.bcrp.gob.pe"),
            ("BVL", "Bolsa de Valores de Lima", "https://www.bvl.com.pe"),
            ("SMV", "Superintendencia del Mercado de Valores", "https://www.smv.gob.pe"),
            ("SUNAT", "SUNAT", "https://www.sunat.gob.pe")])
        con.executemany("INSERT OR IGNORE INTO dim_moneda VALUES (?,?)", [
            ("PEN", "Sol peruano"), ("USD", "Dólar estadounidense")])
        fin = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}
        ini = {1: "01-01", 2: "04-01", 3: "07-01", 4: "10-01"}
        filas = []
        for a in range(1999, 2036):
            filas.append((f"{a}A", a, "ANUAL", None, f"{a}-01-01", f"{a}-12-31"))
            filas += [(f"{a}T{t}", a, "TRIMESTRAL", t, f"{a}-{ini[t]}", f"{a}-{fin[t]}") for t in fin]
        con.executemany("INSERT OR IGNORE INTO dim_periodo VALUES (?,?,?,?,?,?)", filas)


def respaldar(con):
    """Copia consistente de la base; conserva solo las más recientes."""
    if not con.execute("SELECT 1 FROM log_extraccion LIMIT 1").fetchone():
        return None
    carpeta = RAIZ / "data" / "backups"
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"financial_{datetime.now():%Y%m%d_%H%M%S}.db"
    copia = sqlite3.connect(destino)
    try:
        con.backup(copia)
    finally:
        copia.close()
    for viejo in sorted(carpeta.glob("financial_*.db"))[:-ajustes()["general"]["respaldos_a_conservar"]]:
        viejo.unlink()
    return destino


def _upsert(con, tabla, filas, id_ejecucion):
    """Inserta o actualiza. Devuelve [nuevos, modificados, iguales]."""
    clave = CLAVES[tabla]
    donde = " AND ".join(f"{c}=?" for c in clave)
    n = [0, 0, 0]
    for fila in filas:
        k = [fila[c] for c in clave]
        previo = con.execute(f"SELECT * FROM {tabla} WHERE {donde}", k).fetchone()
        if previo is None:
            con.execute(f"INSERT INTO {tabla} ({','.join(fila)}) VALUES ({','.join('?' * len(fila))})", list(fila.values()))
            n[0] += 1
            continue
        # Un dato vacío nunca reemplaza a uno válido.
        cambios = {c: v for c, v in fila.items()
                   if c not in clave and c not in AUDITORIA and v is not None and v != previo[c]}
        if not cambios:
            n[2] += 1
            continue
        con.execute("INSERT INTO historial_cambios (id_ejecucion,tabla,clave_json,antes_json,despues_json,fecha) VALUES (?,?,?,?,?,?)",
                    (id_ejecucion, tabla, json.dumps(k), json.dumps({c: previo[c] for c in cambios}, ensure_ascii=False),
                     json.dumps(cambios, ensure_ascii=False), ahora()))
        cambios["id_extraccion"] = fila.get("id_extraccion")
        con.execute(f"UPDATE {tabla} SET {','.join(f'{c}=?' for c in cambios)} WHERE {donde}", list(cambios.values()) + k)
        n[1] += 1
    return n


def publicar_lote(con, id_ejecucion, fuente, entidad, registros, validar):
    """Staging -> validación -> publicación. Debe llamarse dentro de una transacción.

    registros: lista de (tabla, dict). validar(tabla, dict) -> (dict | None, motivo).
    """
    con.executemany(
        "INSERT INTO stg_registros (id_ejecucion,id_fuente,entidad,tabla,payload_json) VALUES (?,?,?,?,?)",
        [(id_ejecucion, fuente, entidad, t, json.dumps(r, ensure_ascii=False)) for t, r in registros])
    aprobados, rechazados = {}, 0
    for s in con.execute("SELECT id,tabla,payload_json FROM stg_registros WHERE estado='PENDIENTE' AND id_ejecucion IS ? "
                         "AND id_fuente=? AND entidad=? ORDER BY id", (id_ejecucion, fuente, entidad)).fetchall():
        fila, motivo = validar(s["tabla"], json.loads(s["payload_json"]))
        if fila is None:
            con.execute("UPDATE stg_registros SET estado='RECHAZADO', motivo=? WHERE id=?", (motivo, s["id"]))
            rechazados += 1
        else:
            aprobados.setdefault(s["tabla"], []).append(fila)
    total = [0, 0, 0]
    for tabla, filas in aprobados.items():
        total = [a + b for a, b in zip(total, _upsert(con, tabla, filas, id_ejecucion))]
    con.execute("DELETE FROM stg_registros WHERE estado='PENDIENTE' AND id_ejecucion IS ? AND id_fuente=? AND entidad=?",
                (id_ejecucion, fuente, entidad))
    return {"nuevos": total[0], "modificados": total[1], "iguales": total[2], "rechazados": rechazados}
