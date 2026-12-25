"""Sincroniza la tabla maestra (config/universe.toml) con la base, dejando historial de cambios."""
import csv
import json
from datetime import date

from config import RAIZ, series_bcrp, universo
from .db import transaccion


def ruc_valido(ruc):
    if len(ruc) != 11 or not ruc.isdigit():
        return False
    resto = 11 - sum(int(d) * p for d, p in zip(ruc, (5, 4, 3, 2, 7, 6, 5, 4, 3, 2))) % 11
    return int(ruc[-1]) == resto % 10


def _historial(con, fecha, ticker, empresa, accion, motivo, detalle=None):
    con.execute("INSERT OR IGNORE INTO historial_seleccion_empresas (fecha,ticker,empresa,accion,motivo,detalle_json) "
                "VALUES (?,?,?,?,?,?)", (fecha, ticker, empresa, accion, motivo,
                                         json.dumps(detalle, ensure_ascii=False) if detalle else None))


def sincronizar(con):
    cfg, hoy = universo(), date.today().isoformat()
    ids = [e["id"] for e in cfg["empresa"]]
    if len(set(ids)) != len(ids):
        raise ValueError("universe.toml: hay id de empresa repetidos")
    with transaccion(con):
        if not con.execute("SELECT 1 FROM historial_seleccion_empresas").fetchone():
            with open(RAIZ / "config" / "seleccion_inicial.csv", encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    _historial(con, "2026-12-23", r["ticker"], r["empresa"], r["estado"], r["motivo"], r)
        for e in cfg["empresa"]:
            if e["ruc"] and not ruc_valido(e["ruc"]):
                raise ValueError(f"universe.toml: RUC inválido en {e['id']}")
            con.execute("INSERT OR IGNORE INTO dim_sector (nombre) VALUES (?)", (e["sector"],))
            sector = con.execute("SELECT id_sector FROM dim_sector WHERE nombre=?", (e["sector"],)).fetchone()[0]
            datos = dict(id_empresa=e["id"], razon_social=e["razon_social"], nombre_comercial=e["nombre_comercial"],
                         ruc=e["ruc"] or None, cod_bvl=e["cod_bvl"], cod_smv=e["cod_smv"], rpj=e["rpj"], id_sector=sector,
                         subsector_bvl=e["subsector_bvl"], plan_cuentas=e["plan_cuentas"], base_principal=e["base_principal"],
                         moneda_eeff=e["moneda_eeff"], estado_mercado=e["estado_mercado"])
            _guardar(con, "dim_empresa", "id_empresa", datos)
            activo = con.execute("SELECT id_activo FROM dim_activo_financiero WHERE ticker=?", (e["ticker"],)).fetchone()
            if activo is None:
                activo = con.execute("INSERT INTO dim_activo_financiero (id_empresa,ticker,isin,tipo_accion,moneda) VALUES (?,?,?,?,?)",
                                     (e["id"], e["ticker"], e["isin"], e["tipo_accion"], e["moneda_cotizacion"])).lastrowid
            else:
                activo = activo[0]
            previo = con.execute("SELECT en_muestra FROM dim_muestra_empresas WHERE id_empresa=?", (e["id"],)).fetchone()
            nuevo = int(e["en_muestra"])
            if previo is not None and previo[0] != nuevo:
                _historial(con, hoy, e["ticker"], e["razon_social"], "REINCORPORADA" if nuevo else "RETIRADA",
                           "Cambio registrado en universe.toml")
            elif previo is None:
                _historial(con, hoy, e["ticker"], e["razon_social"], "ALTA EN BASE", f"Versión {cfg['version']} del universo")
            _guardar(con, "dim_muestra_empresas", "id_empresa", dict(
                id_empresa=e["id"], id_activo=activo, en_muestra=nuevo, fecha_incorporacion=e["fecha_incorporacion"],
                fecha_retiro=None if nuevo else hoy, indice_sp_peru=e["indice_sp_peru"], fuente_financiera="SMV",
                fuente_cotizaciones="BVL", criterios=json.dumps(cfg["reglas"])))
        for s in series_bcrp():
            _guardar(con, "dim_serie", "id_serie", dict(id_serie=s["codigo"], nombre=s["nombre"], id_fuente="BCRP", tabla=s["tabla"],
                                                        frecuencia=s["frecuencia"], unidad=s["unidad"], dias_vigencia=s["dias_vigencia"]))


def _guardar(con, tabla, clave, d):
    actualiza = ",".join(f"{c}=excluded.{c}" for c in d if c != clave)
    con.execute(f"INSERT INTO {tabla} ({','.join(d)}) VALUES ({','.join('?' * len(d))}) "
                f"ON CONFLICT({clave}) DO UPDATE SET {actualiza}", list(d.values()))


def empresas(con):
    """Empresas vigentes de la muestra con su activo."""
    return con.execute("""SELECT e.*, a.id_activo, a.ticker, a.moneda AS moneda_cotizacion
        FROM dim_muestra_empresas m JOIN dim_empresa e USING (id_empresa)
        JOIN dim_activo_financiero a ON a.id_activo = m.id_activo
        WHERE m.en_muestra = 1 ORDER BY e.id_empresa""").fetchall()
