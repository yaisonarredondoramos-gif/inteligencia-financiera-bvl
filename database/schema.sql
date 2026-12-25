-- Esquema de la base central. Todas las sentencias son repetibles (IF NOT EXISTS).
-- Columnas de trazabilidad comunes en las tablas de hechos:
--   id_fuente, id_extraccion (-> log_extraccion: URL, archivo original, hash y fecha),
--   naturaleza_dato (OBSERVADO | CALCULADO | ESTIMADO), estado_validacion (VALIDO | OBSERVADO).

------------------------------------------------------------ control y trazabilidad
CREATE TABLE IF NOT EXISTS log_actualizacion (
    id_ejecucion INTEGER PRIMARY KEY AUTOINCREMENT,
    comando TEXT NOT NULL, inicio TEXT NOT NULL, fin TEXT, estado TEXT, resumen_json TEXT);
CREATE TABLE IF NOT EXISTS log_extraccion (
    id_extraccion INTEGER PRIMARY KEY AUTOINCREMENT,
    id_ejecucion INTEGER REFERENCES log_actualizacion, id_fuente TEXT NOT NULL REFERENCES dim_fuente,
    tipo TEXT NOT NULL, url TEXT NOT NULL, parametros_json TEXT, archivo_original TEXT,
    sha256 TEXT, bytes INTEGER, fecha_extraccion TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_ext_fuente ON log_extraccion(id_fuente, tipo);
CREATE TABLE IF NOT EXISTS log_errores (
    id_error INTEGER PRIMARY KEY AUTOINCREMENT, id_ejecucion INTEGER REFERENCES log_actualizacion,
    id_fuente TEXT, entidad TEXT, mensaje TEXT NOT NULL, detalle TEXT, fecha TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS metadata_fuentes (
    id_fuente TEXT PRIMARY KEY REFERENCES dim_fuente, metodo TEXT, ultima_consulta TEXT,
    ultimo_exito TEXT, ultimo_estado TEXT, observaciones TEXT);
CREATE TABLE IF NOT EXISTS historial_procedimientos (
    id_procedimiento INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, id_fuente TEXT,
    version INTEGER NOT NULL, archivo TEXT, fecha_registro TEXT, estado_validacion TEXT, observaciones TEXT,
    UNIQUE (nombre, version));
CREATE TABLE IF NOT EXISTS historial_cambios (
    id_cambio INTEGER PRIMARY KEY AUTOINCREMENT, id_ejecucion INTEGER, tabla TEXT NOT NULL,
    clave_json TEXT NOT NULL, antes_json TEXT NOT NULL, despues_json TEXT NOT NULL, fecha TEXT NOT NULL);
-- Todo registro pasa por aquí antes de publicarse; los rechazados se quedan con su motivo.
CREATE TABLE IF NOT EXISTS stg_registros (
    id INTEGER PRIMARY KEY AUTOINCREMENT, id_ejecucion INTEGER, id_fuente TEXT, entidad TEXT,
    tabla TEXT NOT NULL, payload_json TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'PENDIENTE', motivo TEXT);

------------------------------------------------------------ dimensiones
CREATE TABLE IF NOT EXISTS dim_fuente (id_fuente TEXT PRIMARY KEY, nombre TEXT NOT NULL, url TEXT);
CREATE TABLE IF NOT EXISTS dim_moneda (id_moneda TEXT PRIMARY KEY, nombre TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS dim_sector (id_sector INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS dim_indicador (
    id_indicador TEXT PRIMARY KEY, nombre TEXT NOT NULL, motor TEXT, unidad TEXT, formula TEXT, no_aplica_a TEXT);
CREATE TABLE IF NOT EXISTS dim_serie (
    id_serie TEXT PRIMARY KEY, nombre TEXT NOT NULL, id_fuente TEXT REFERENCES dim_fuente,
    tabla TEXT, frecuencia TEXT, unidad TEXT, dias_vigencia INTEGER);
CREATE TABLE IF NOT EXISTS dim_periodo (
    id_periodo TEXT PRIMARY KEY,              -- 2025A, 2025T3
    anio INTEGER NOT NULL, tipo TEXT NOT NULL, trimestre INTEGER, fecha_inicio TEXT, fecha_fin TEXT);
CREATE TABLE IF NOT EXISTS dim_empresa (
    id_empresa TEXT PRIMARY KEY, razon_social TEXT NOT NULL, nombre_comercial TEXT,
    ruc TEXT UNIQUE, cod_bvl TEXT UNIQUE, cod_smv TEXT UNIQUE, rpj TEXT,
    id_sector INTEGER REFERENCES dim_sector, subsector_bvl TEXT, plan_cuentas TEXT NOT NULL,
    base_principal TEXT NOT NULL, moneda_eeff TEXT REFERENCES dim_moneda, estado_mercado TEXT NOT NULL,
    ciiu_rev4 TEXT, estado_sunat TEXT, condicion_sunat TEXT);
CREATE TABLE IF NOT EXISTS dim_activo_financiero (
    id_activo INTEGER PRIMARY KEY AUTOINCREMENT, id_empresa TEXT NOT NULL REFERENCES dim_empresa,
    ticker TEXT NOT NULL, isin TEXT, tipo_accion TEXT, moneda TEXT REFERENCES dim_moneda,
    vigente_desde TEXT NOT NULL DEFAULT '', vigente_hasta TEXT, UNIQUE (ticker, vigente_desde));

------------------------------------------------------------ muestra de empresas
CREATE TABLE IF NOT EXISTS dim_muestra_empresas (
    id_empresa TEXT PRIMARY KEY REFERENCES dim_empresa, id_activo INTEGER REFERENCES dim_activo_financiero,
    en_muestra INTEGER NOT NULL, fecha_incorporacion TEXT, fecha_retiro TEXT, indice_sp_peru TEXT,
    indice_msci_nuam TEXT NOT NULL DEFAULT 'NO VERIFICADO', fuente_financiera TEXT, fuente_cotizaciones TEXT,
    criterios TEXT, observaciones TEXT);
CREATE TABLE IF NOT EXISTS historial_seleccion_empresas (
    id INTEGER PRIMARY KEY AUTOINCREMENT, fecha TEXT NOT NULL, ticker TEXT NOT NULL, empresa TEXT,
    accion TEXT NOT NULL, motivo TEXT, detalle_json TEXT, UNIQUE (fecha, ticker, accion));
CREATE TABLE IF NOT EXISTS fact_presupuesto (   -- presupuesto de referencia calculado; no es el oficial de la empresa
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, anio INTEGER NOT NULL, trimestre INTEGER NOT NULL, concepto TEXT NOT NULL,
    presupuesto REAL, "real" REAL, anio_anterior REAL, moneda TEXT NOT NULL, tipo_cambio REAL, datos_hasta TEXT NOT NULL,
    naturaleza_dato TEXT NOT NULL DEFAULT 'ESTIMADO', nota TEXT, PRIMARY KEY (id_empresa, anio, trimestre, concepto));
CREATE TABLE IF NOT EXISTS fact_credito (   -- nivel estimado con el Z'' de Altman (mercados emergentes); no es la calificación de una agencia
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, id_periodo TEXT NOT NULL,
    x1 REAL, x2 REAL, x3 REAL, x4 REAL, puntaje REAL, nivel TEXT, zona TEXT NOT NULL, naturaleza_dato TEXT NOT NULL, PRIMARY KEY (id_empresa, id_periodo));
CREATE TABLE IF NOT EXISTS revision_muestra (   -- propuestas de --universe-refresh; no cambian la muestra
    fecha TEXT NOT NULL, version_muestra TEXT, corte TEXT, reglas_json TEXT, registrado TEXT,
    ticker TEXT NOT NULL, empresa TEXT, sector TEXT, en_muestra INTEGER, propuesta TEXT, estado TEXT, motivo TEXT,
    situacion TEXT, ultima_negociacion TEXT, ruedas_negociadas_12m INTEGER, pct_12m REAL, pct_historico REAL,
    mediana_miles_pen REAL, capitalizacion REAL, moneda_capitalizacion TEXT, base TEXT, anuales INTEGER, trimestres INTEGER,
    indice TEXT, cod_bvl TEXT, cod_smv TEXT, isin TEXT, PRIMARY KEY (fecha, ticker));
CREATE TABLE IF NOT EXISTS cobertura_historica_empresas (
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, tipo_informacion TEXT NOT NULL,
    desde TEXT, hasta TEXT, registros INTEGER, faltantes TEXT, estado TEXT, actualizado TEXT,
    PRIMARY KEY (id_empresa, tipo_informacion));

------------------------------------------------------------ SMV
CREATE TABLE IF NOT EXISTS smv_presentaciones (
    expediente TEXT NOT NULL, id_empresa TEXT NOT NULL REFERENCES dim_empresa, base TEXT NOT NULL,
    frecuencia TEXT NOT NULL, id_periodo TEXT NOT NULL REFERENCES dim_periodo, fecha_publicacion TEXT NOT NULL,
    moneda TEXT, escala INTEGER, total_activo REAL, total_pasivo_patrimonio REAL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (expediente, id_empresa, base, frecuencia));

-- Una fila por cuenta con importe distinto de cero. La SMV muestra 0 tanto para "cero" como para
-- "no informado", por lo que la ausencia de fila significa "cero o no informado".
-- valor está en la unidad de la columna "unidad" (MILES o POR_ACCION), tal como fue presentado.
CREATE TABLE IF NOT EXISTS fact_balance (
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, id_periodo TEXT NOT NULL REFERENCES dim_periodo,
    base TEXT NOT NULL, frecuencia TEXT NOT NULL, expediente TEXT NOT NULL, estado_financiero TEXT NOT NULL,
    tipo_monto TEXT NOT NULL, orden INTEGER NOT NULL, seccion TEXT, cuenta TEXT NOT NULL, cuenta_norm TEXT NOT NULL,
    es_comparativo INTEGER NOT NULL, valor REAL NOT NULL, moneda TEXT NOT NULL REFERENCES dim_moneda,
    unidad TEXT NOT NULL, fecha_dato TEXT NOT NULL, fecha_publicacion TEXT NOT NULL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_empresa, id_periodo, base, frecuencia, expediente, estado_financiero, tipo_monto, orden));
CREATE TABLE IF NOT EXISTS fact_resultados (
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, id_periodo TEXT NOT NULL REFERENCES dim_periodo,
    base TEXT NOT NULL, frecuencia TEXT NOT NULL, expediente TEXT NOT NULL, estado_financiero TEXT NOT NULL,
    tipo_monto TEXT NOT NULL, orden INTEGER NOT NULL, seccion TEXT, cuenta TEXT NOT NULL, cuenta_norm TEXT NOT NULL,
    es_comparativo INTEGER NOT NULL, valor REAL NOT NULL, moneda TEXT NOT NULL REFERENCES dim_moneda,
    unidad TEXT NOT NULL, fecha_dato TEXT NOT NULL, fecha_publicacion TEXT NOT NULL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_empresa, id_periodo, base, frecuencia, expediente, estado_financiero, tipo_monto, orden));
CREATE TABLE IF NOT EXISTS fact_flujo_efectivo (
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, id_periodo TEXT NOT NULL REFERENCES dim_periodo,
    base TEXT NOT NULL, frecuencia TEXT NOT NULL, expediente TEXT NOT NULL, estado_financiero TEXT NOT NULL,
    tipo_monto TEXT NOT NULL, orden INTEGER NOT NULL, seccion TEXT, cuenta TEXT NOT NULL, cuenta_norm TEXT NOT NULL,
    es_comparativo INTEGER NOT NULL, valor REAL NOT NULL, moneda TEXT NOT NULL REFERENCES dim_moneda,
    unidad TEXT NOT NULL, fecha_dato TEXT NOT NULL, fecha_publicacion TEXT NOT NULL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_empresa, id_periodo, base, frecuencia, expediente, estado_financiero, tipo_monto, orden));

------------------------------------------------------------ mercado
CREATE TABLE IF NOT EXISTS fact_precios (
    id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero, fecha TEXT NOT NULL,
    apertura REAL, maximo REAL, minimo REAL, cierre REAL, promedio REAL,     -- NULL si la BVL no fijó precio ese día
    cierre_anterior REAL, fecha_cierre_anterior TEXT, hubo_negociacion INTEGER NOT NULL, moneda TEXT NOT NULL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_activo, fecha));
CREATE TABLE IF NOT EXISTS fact_volumen (
    id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero, fecha TEXT NOT NULL,
    cantidad REAL NOT NULL, monto_pen REAL, monto_usd REAL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_activo, fecha));
CREATE TABLE IF NOT EXISTS fact_capitalizacion (     -- la BVL solo da el valor vigente: la historia se acumula desde hoy
    id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero, fecha TEXT NOT NULL,
    acciones REAL, capitalizacion REAL, moneda TEXT,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_activo, fecha));
CREATE TABLE IF NOT EXISTS fact_rendimientos (
    id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero, fecha TEXT NOT NULL,
    frecuencia TEXT NOT NULL, tipo TEXT NOT NULL, valor REAL, dias_sin_negociar INTEGER,
    naturaleza_dato TEXT, estado_validacion TEXT, PRIMARY KEY (id_activo, fecha, frecuencia, tipo));
CREATE TABLE IF NOT EXISTS fact_dividendos (         -- DE: dinero en efectivo; AL: acciones liberadas, en % de acciones nuevas
    id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero, clave TEXT NOT NULL,
    tipo TEXT NOT NULL, valor REAL NOT NULL, unidad TEXT NOT NULL, moneda TEXT,
    fecha_acuerdo TEXT, fecha_corte TEXT, fecha_registro TEXT, fecha_entrega TEXT, notas TEXT,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_activo, clave));
CREATE TABLE IF NOT EXISTS fact_eventos_corporativos (
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, clave TEXT NOT NULL,
    fecha_publicacion TEXT NOT NULL, fecha_sesion TEXT, codigos TEXT, asunto TEXT, observacion TEXT, documentos TEXT,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_empresa, clave));

------------------------------------------------------------ macroeconomía
CREATE TABLE IF NOT EXISTS fact_macro (
    id_serie TEXT NOT NULL REFERENCES dim_serie, fecha TEXT NOT NULL, valor REAL NOT NULL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_serie, fecha));
CREATE TABLE IF NOT EXISTS fact_tasas (
    id_serie TEXT NOT NULL REFERENCES dim_serie, fecha TEXT NOT NULL, valor REAL NOT NULL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_serie, fecha));
CREATE TABLE IF NOT EXISTS fact_tipo_cambio (
    id_serie TEXT NOT NULL REFERENCES dim_serie, fecha TEXT NOT NULL, valor REAL NOT NULL,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_serie, fecha));

------------------------------------------------------------ SUNAT
CREATE TABLE IF NOT EXISTS sunat_contribuyentes (
    ruc TEXT NOT NULL, padron TEXT NOT NULL, periodo TEXT NOT NULL,     -- padron: REDUCIDO | AMPLIADO
    razon_social TEXT, estado TEXT, condicion TEXT, ciiu_rev3 TEXT, ciiu_rev3_secundaria TEXT, ciiu_rev4 TEXT,
    ubigeo TEXT,
    id_fuente TEXT, id_extraccion INTEGER REFERENCES log_extraccion, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (ruc, padron, periodo));

------------------------------------------------------------ analítica (la llenan los motores, Fase 5)
CREATE TABLE IF NOT EXISTS fact_ratios_financieros (
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, id_periodo TEXT NOT NULL REFERENCES dim_periodo,
    base TEXT NOT NULL, id_indicador TEXT NOT NULL REFERENCES dim_indicador, valor REAL, motivo_nulo TEXT,
    fecha_publicacion TEXT, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_empresa, id_periodo, base, id_indicador));
CREATE TABLE IF NOT EXISTS fact_riesgo (
    id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero, fecha TEXT NOT NULL, metrica TEXT NOT NULL,
    ventana TEXT NOT NULL, valor REAL, motivo_nulo TEXT, observaciones INTEGER, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_activo, fecha, metrica, ventana));
CREATE TABLE IF NOT EXISTS fact_correlaciones (
    variable_a TEXT NOT NULL, variable_b TEXT NOT NULL, fecha TEXT NOT NULL, ventana TEXT NOT NULL,
    metodo TEXT NOT NULL, frecuencia TEXT NOT NULL, rezago INTEGER NOT NULL DEFAULT 0, valor REAL,
    p_valor REAL, observaciones INTEGER, naturaleza_dato TEXT,
    PRIMARY KEY (variable_a, variable_b, fecha, ventana, metodo, frecuencia, rezago));
CREATE TABLE IF NOT EXISTS fact_modelos (
    id_modelo TEXT NOT NULL, version TEXT NOT NULL, fecha_corte TEXT NOT NULL, tipo TEXT, objetivo TEXT,
    frecuencia TEXT, rezagos TEXT, transformaciones TEXT, periodo_desde TEXT, periodo_hasta TEXT,
    observaciones INTEGER, estado TEXT, motivo TEXT, resultados_json TEXT,
    PRIMARY KEY (id_modelo, version, fecha_corte));
CREATE TABLE IF NOT EXISTS fact_forecast (
    id_modelo TEXT NOT NULL, version TEXT NOT NULL, fecha_corte TEXT NOT NULL, objetivo TEXT NOT NULL,
    fecha_objetivo TEXT NOT NULL, valor REAL, limite_inferior REAL, limite_superior REAL,
    naturaleza_dato TEXT NOT NULL DEFAULT 'ESTIMADO',
    PRIMARY KEY (id_modelo, version, fecha_corte, objetivo, fecha_objetivo));
CREATE TABLE IF NOT EXISTS fact_escenarios (
    id_escenario TEXT NOT NULL, objetivo TEXT NOT NULL, fecha_objetivo TEXT NOT NULL, supuestos_json TEXT,
    valor REAL, naturaleza_dato TEXT NOT NULL DEFAULT 'ESTIMADO',
    PRIMARY KEY (id_escenario, objetivo, fecha_objetivo));

------------------------------------------------------------ vistas
-- Última presentación conocida de cada periodo (las anteriores se conservan en las tablas).
DROP VIEW IF EXISTS v_presentacion_vigente;
CREATE VIEW v_presentacion_vigente AS
SELECT * FROM (SELECT p.*, ROW_NUMBER() OVER (
        PARTITION BY id_empresa, base, frecuencia, id_periodo ORDER BY fecha_publicacion DESC, expediente DESC) AS n
    FROM smv_presentaciones p) WHERE n = 1;
DROP VIEW IF EXISTS v_eeff_vigente;
CREATE VIEW v_eeff_vigente AS
SELECT f.* FROM (SELECT * FROM fact_balance UNION ALL SELECT * FROM fact_resultados
                 UNION ALL SELECT * FROM fact_flujo_efectivo) f
JOIN v_presentacion_vigente p ON p.expediente = f.expediente AND p.id_empresa = f.id_empresa
     AND p.base = f.base AND p.frecuencia = f.frecuencia AND p.id_periodo = f.id_periodo
WHERE f.es_comparativo = 0;
DROP VIEW IF EXISTS v_precios;
CREATE VIEW v_precios AS
SELECT a.ticker, e.id_empresa, e.nombre_comercial, p.fecha, p.apertura, p.maximo, p.minimo, p.cierre,
       p.hubo_negociacion, v.cantidad, v.monto_pen, p.moneda, p.estado_validacion
FROM fact_precios p JOIN dim_activo_financiero a USING (id_activo) JOIN dim_empresa e USING (id_empresa)
LEFT JOIN fact_volumen v ON v.id_activo = p.id_activo AND v.fecha = p.fecha;
------------------------------------------------------------- motor 1 (se recalcula completo)
CREATE TABLE IF NOT EXISTS fact_cuentas_clave (
    id_empresa TEXT NOT NULL REFERENCES dim_empresa, id_periodo TEXT NOT NULL REFERENCES dim_periodo,
    base TEXT NOT NULL, concepto TEXT NOT NULL, ventana TEXT NOT NULL, valor REAL NOT NULL, moneda TEXT NOT NULL,
    valor_pen REAL, tipo_cambio REAL, fecha_publicacion TEXT, naturaleza_dato TEXT, estado_validacion TEXT,
    PRIMARY KEY (id_empresa, id_periodo, base, concepto));
------------------------------------------------------------- motor 2 (se recalcula completo)
CREATE TABLE IF NOT EXISTS fact_precios_ajustados (  -- solo ruedas con precio de cierre
    id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero, fecha TEXT NOT NULL, cierre REAL NOT NULL,
    factor REAL NOT NULL, cierre_ajustado REAL NOT NULL, tipo_cambio REAL NOT NULL, cierre_ajustado_pen REAL NOT NULL,
    PRIMARY KEY (id_activo, fecha));
CREATE TABLE IF NOT EXISTS fact_portafolio_pesos (
    id_portafolio TEXT NOT NULL, fecha TEXT NOT NULL, id_activo INTEGER NOT NULL REFERENCES dim_activo_financiero,
    peso REAL NOT NULL, PRIMARY KEY (id_portafolio, fecha, id_activo));
CREATE TABLE IF NOT EXISTS fact_portafolio_serie (
    id_portafolio TEXT NOT NULL, fecha TEXT NOT NULL, retorno REAL NOT NULL, valor REAL NOT NULL, rotacion REAL,
    PRIMARY KEY (id_portafolio, fecha));
CREATE TABLE IF NOT EXISTS fact_portafolio_metricas (
    id_portafolio TEXT NOT NULL, tipo TEXT NOT NULL, metrica TEXT NOT NULL, valor REAL, periodo_desde TEXT, periodo_hasta TEXT,
    PRIMARY KEY (id_portafolio, tipo, metrica));
CREATE TABLE IF NOT EXISTS fact_frontera (
    punto INTEGER PRIMARY KEY, retorno REAL NOT NULL, volatilidad REAL NOT NULL, sharpe REAL);
