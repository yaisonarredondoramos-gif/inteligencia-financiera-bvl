# Manual de la plataforma

Descarga información pública de la SMV, la BVL, el BCRP y la SUNAT para 15 empresas, la valida y la guarda en una base SQLite local. No usa inteligencia artificial para actualizarse.

**Estado:** funcionan la extracción, la base de datos, la validación, los dos motores, los modelos y proyecciones, la base maestra, los Excel de detalle y los tableros de presupuesto e indicadores. También la revisión de la muestra. Todavía **no** están los flujos con navegador.

## Instalación (Windows)

Requiere Python 3.11 o superior.

```powershell
cd financial_intelligence
python -m pip install -r requirements.txt
python main.py --status
```

## Contenido del repositorio

Código, configuración, pruebas y la página web de resultados. No incluye la base, los Excel, los precios diarios ni los documentos descargados: se generan en su PC con `python main.py --update all --historico`. Trabajo académico; no es una recomendación de inversión.

## Página web

`docs/index.html` muestra los dos tableros: presupuesto contra real e indicadores. No incluye el nivel crediticio estimado, que queda solo en los archivos locales. La página se abre con doble clic. Cada actualización la regenera. Es un solo archivo que GitHub Pages puede publicar (rama `main`, carpeta `/docs`). Solo contiene estados resumidos, indicadores calculados, un índice semanal y escenarios: no incluye la base, los precios diarios ni los documentos originales.

## Uso diario

**Con un botón:** doble clic en `Actualizar datos BVL`, en el escritorio (o en `ACTUALIZAR.bat`, en esta carpeta). Descarga lo nuevo, recalcula, genera la base maestra, los Excel de detalle, el tablero y la página web, revisa la calidad y abre la carpeta `exports`. Pide cerrar los Excel si están abiertos y no permite dos actualizaciones a la vez. Si mueve la carpeta del proyecto, vuelva a crear el acceso directo desde `ACTUALIZAR.bat`.

**Con comandos:**

```powershell
python main.py --update all
```

Pide solo lo nuevo, valida, publica, recalcula los dos motores, regenera los Excel y deja un reporte en `reports/`. Se puede repetir sin duplicar datos. Si se corta, al repetirlo continúa donde quedó.

| Comando | Qué hace |
|---|---|
| `--update all` | Actualiza BCRP, SUNAT, BVL y SMV |
| `--update smv` (o `bvl`, `bcrp`, `sunat`) | Actualiza una sola fuente |
| `--update smv --historico` | Vuelve a revisar toda la historia desde 2015 |
| `--process` | Reinterpreta los originales guardados y recalcula los motores, sin internet (unos 6 minutos) |
| `--budget` | Compara presupuesto y real: la referencia y su plantilla, sin internet (segundos) |
| `--export` | Genera la base maestra, los Excel de detalle, el tablero y la página web desde la base (unos 4 minutos) |
| `--validate` | Controles de calidad; detalle en `reports/calidad_*.csv` |
| `--status` | Estado de las fuentes y cantidad de datos |
| `--universe` | Empresas, criterios y cobertura |
| `--forecast` | Actualiza modelos, proyecciones y escenarios y sus tres Excel, sin internet (unos 4 minutos) |
| `--universe-refresh` | Revisa la muestra con datos actuales y propone cambios, sin aplicarlos (unos 40 minutos) |
| `--record-flow`, `--run-flow` | Pendientes: lo avisan y terminan con código 3 |

Códigos de salida: 0 correcto, 1 fallo o errores de calidad, 3 función pendiente, 130 interrumpido.

## Estados de cada fuente

- **EXITOSO**: todo se obtuvo y se publicó.
- **EXITOSO CON OBSERVACIONES**: algo falló o se rechazó; el resto se publicó.
- **PENDIENTE DE INTERVENCIÓN**: la fuente pide una acción humana (CAPTCHA, acceso). El programa no intenta evadirla.
- **FALLIDO**: no se obtuvo nada. Los datos anteriores se conservan.

## Cómo se protege la información

1. El documento original se guarda comprimido en `data/raw/`, con su huella SHA-256.
2. Los registros pasan por una zona temporal y se validan. Los rechazados quedan en `stg_registros` con el motivo.
3. Cada documento se publica completo o no se publica.
4. Un dato vacío nunca reemplaza a uno válido. Cada cambio guarda el valor anterior en `historial_cambios`.
5. Antes de cada actualización se respalda la base en `data/backups/` (se conservan 5 copias).

Para restaurar: cierre el programa, borre `data/financial.db-wal` y `data/financial.db-shm` si existen, y copie el respaldo elegido sobre `data/financial.db`.

Cada dato lleva `id_extraccion`, que apunta a la URL, la fecha y el archivo original en `log_extraccion`.

## Cómo leer los datos

- **Estados financieros:** use la vista `v_eeff_vigente` (última presentación de cada periodo). Los importes están en **miles**, en la moneda de la columna `moneda`; las filas con `unidad = 'POR_ACCION'` no están en miles.
- `tipo_monto`: `SALDO` (balance), `ESPECIFICO` (solo ese trimestre), `ACUMULADO` (desde enero). No los sume entre sí.
- `es_comparativo = 1`: cifra del año anterior incluida en ese informe. La vista ya la excluye; si consulta las tablas `fact_*`, fíltrela para no duplicar.
- Las cuentas en cero no se guardan: la SMV no distingue entre cero y no informado.
- **Precios:** `cierre` vacío significa que la BVL no fijó cierre ese día. `fact_precios` guarda el precio observado; el ajustado está en `fact_precios_ajustados`.
- `estado_validacion = 'OBSERVADO'`: dato publicado que conviene revisar.

## Motor de finanzas corporativas

Calcula 45 indicadores: 32 para empresas y 13 para bancos (los identificados con `fin_`). Las fórmulas están en la hoja `Indicadores` y en `engines/corporate/indicadores.py`.

- **Periodos anuales:** usan el informe auditado y su propio comparativo.
- **Trimestres:** los flujos cubren los últimos 12 meses (acumulado del año + cierre del año anterior - acumulado del mismo trimestre anterior). Por eso empiezan en 2015T4.
- **Promedios:** saldo al cierre y saldo de un año antes.
- **ROIC:** usa la tasa general del impuesto a la renta (`config/plan_cuentas.toml`), no la efectiva de cada empresa.
- **Deuda financiera:** es la cuenta «Otros pasivos financieros»; puede incluir arrendamientos y derivados.
- **Valor vacío:** `motivo_vacio` explica por qué. El EBITDA solo existe en Cerro Verde, Pacasmayo y Backus, las únicas que publican la depreciación en su flujo de efectivo.
- **Días de cobro:** quedan vacíos cuando la empresa vende sobre todo a empresas relacionadas.
- **`OBSERVADO`:** los 12 meses unen cifras de antes y después de una reclasificación, o el informe tiene una observación. Prefiera el dato anual.
- El cuarto trimestre no está auditado y puede diferir del anual.

### Excel para Power BI

`exports/detalle/Corporate_Financial_Intelligence.xlsx` tiene una tabla por hoja. En Power BI Desktop: Obtener datos > Excel, y marque las tablas `t_...`. Relaciones: `t_Empresas[id_empresa]`, `t_Periodos[id_periodo]` y `t_Indicadores[id_indicador]` con las demás.

- En `t_Ratios`, los porcentajes son fracciones (0.10 = 10 %). Filtre siempre por `id_indicador`.
- En `t_Cuentas_Clave`, compare empresas con `valor_pen`: saldos al tipo de cambio de cierre y flujos al promedio de 12 meses.
- Los importes están en miles. Cierre el archivo antes de actualizar.
- `posicion` solo se calcula en indicadores donde más (o menos) es claramente mejor. Los bancos se comparan entre sí.

### Los otros dos libros

`exports/detalle/Macroeconomic_Database.xlsx`: 19 series del BCRP en las hojas `PBI`, `Inflacion`, `Tasas`, `Tipo_Cambio` y `Series_Macro`.

- `Series` indica unidad, periodo y si la serie está al día. El EMBIG no tiene datos después del 03/09/2026.
- `variacion_12m` es una fracción (0.03 = 3 %) y se usa en niveles e índices. `cambio_12m` es una diferencia en la unidad de la serie y se usa en tasas.
- `Mensual` y `Matriz_Mensual` promedian las series diarias. La matriz deja vacíos los meses incompletos.
- `Calendario` sirve como tabla de fechas en Power BI.

`exports/detalle/BVL_15_Companies.xlsx`: maestro, selección y criterios, cobertura, cotizaciones, cuentas principales e indicadores comparativos.

- Los indicadores contables y los bursátiles van en hojas separadas. `Definiciones` explica ambos.
- `capitalizacion_clase` cubre solo la clase de acción de la muestra, no a toda la empresa. No la use para calcular PER o valor de empresa en compañías con varias clases, como Volcan, Minsur o Backus.
- `Seleccion` guarda los datos del 23/12/2026, cuando se formó la muestra; no se recalcula. `Revision_Muestra` guarda cada revisión posterior.
- El informe anual 2021 de Engie figura en soles en la SMV, aunque la empresa reporta en dólares: queda como `OBSERVADO` y sin conversión.

## Motor de inversión y riesgo

Todo se calcula en soles, con rendimientos que incluyen dividendos. Parámetros en `config/riesgo.toml`.

- **Precio ajustado:** descuenta dividendos y acciones liberadas en la primera rueda tras la fecha de corte. Entre 2015 y abril de 2026 difiere en más de 0,6 puntos porcentuales de la referencia de la BVL en 9 de 33 641 rendimientos diarios (tres son del 16/01/2018). Desde abril de 2026 la BVL ya no publica esa referencia ajustada.
- **Casos especiales documentados:** la escisión de Volcan (2024) y tres reducciones de capital de Orygen.
- **Beta:** rendimientos semanales en exceso de la tasa interbancaria, a 104 y 260 semanas, frente al Índice General BVL (S&P hasta agosto de 2025 y MSCI nuam después). No se verificó si ese índice incluye dividendos.
- **VaR y CVaR:** históricos, a un día, con 756 ruedas. La hoja `Prueba_VaR` dice si el VaR habría acertado en el pasado.
- **Portafolios:** solo compras y máximo 25 % por acción. El backtesting rebalancea cada 3 meses con datos anteriores a cada fecha y descuenta 0,5 % por operación. El límite y el costo son supuestos: cámbielos en `riesgo.toml`.
- **Sesgo:** la muestra se eligió con empresas que hoy cotizan, así que el backtesting sale mejor de lo que habría sido.
- **Sensibilidad:** regresión múltiple semanal con errores de Newey-West. Mide asociación, no causa.
- **Casa Grande** queda fuera de beta, VaR, sensibilidad y portafolios. Para incluirla, borre su bloque `[[excluir]]`.
- El índice del BCRP trae un dato errado el 21/06/2024, que se excluye y se menciona en cada reporte.

`exports/detalle/Investment_Market_Risk.xlsx` tiene 15 hojas; la hoja `Metricas` define cada medida. Relacione por `ticker` o `id_activo`, y con el otro libro por `id_empresa`. Los valores son fracciones (0.02 = 2 %).

## Revisión de la muestra

`python main.py --universe-refresh` mide en la BVL la negociación de todas las acciones, cuenta en la SMV los estados de las que pasan el filtro y aplica las reglas de `universe.toml`. Conviene ejecutarlo una o dos veces al año, después de `--update all`.

- **Nunca cambia la muestra.** Guarda la propuesta en la tabla `revision_muestra`, en `reports/revision_muestra_<fecha>.csv` y en la hoja `Revision_Muestra` de `BVL_15_Companies.xlsx`.
- **Propuestas:** `MANTENER`, `INCORPORAR`, `RETIRAR`, `RESERVA` (elegible, con menor liquidez o sector al tope), `POR VERIFICAR` y `NO ELEGIBLE`, con su motivo.
- **Una falla no retira a nadie.** Si una fuente no responde, la empresa de la muestra conserva su lugar.
- **La SMV a veces responde «sin registros» aunque los haya.** Por eso ese resultado queda `POR VERIFICAR`, no como incumplimiento. Repita la revisión otro día.
- **Para aplicar un cambio:** en `universe.toml` ponga `en_muestra = false` en la que sale. Para la que entra, complete el borrador `reports/revision_muestra_<fecha>.toml` y cópielo. Luego ejecute `--update all`; el cambio queda en el historial. Agregue también la nueva empresa a un grupo de `modelos.toml`.
- **Límites:** las filiales solo se detectan si están en `[revision.filiales]`. La capitalización se informa, pero no decide.

## Modelos y proyecciones

Sus resultados son **estimados**, no observados. Parámetros en `config/modelos.toml`. Un modelo que no cumple sus requisitos queda como `NO EJECUTADO` con el motivo, en la hoja `Modelos` de cada libro.

- **Proyecciones de empresas** (`Proyecciones`, libro corporativo): ventas, utilidad operativa y utilidad neta por trimestre y por año. Cada importe se proyecta por separado con su propia historia, así que no forman un estado financiero cuadrado ni consideran planes de la empresa.
- **Proyecciones macroeconómicas** (`Proyecciones_Macro`): inflación, PBI, dólar, tasa de referencia y cobre, a 12 meses.
- **Cómo se elige el método:** varios compiten sobre el pasado. La mitad más antigua de los orígenes elige y la más reciente comprueba. Si el elegido no supera a repetir el último dato (o el mismo trimestre del año anterior), se usa esa regla simple y `supera_referencia` vale 0.
- **`error_relativo`:** error en la comprobación frente a la regla simple; menos de 1 es mejor. **`cobertura_prueba`:** parte de los datos que habría caído dentro del intervalo; lo buscado es 0.80. Con pocos trimestres puede quedar por debajo.
- **Escenarios de empresas** (`Escenarios`): `TENSION` combina PBI y metales bajos con inflación, dólar y tasas altos (percentil 10 de cada variable, sin contar la pandemia); `ALIVIO` es lo contrario. Los importes son nominales: con más inflación, un dólar más caro o tasas más altas, las ventas de bancos y empresas en soles **suben** en `TENSION`. No lo lea como mejora real.
- **Escenarios de mercado** (`Escenarios_Mercado`): aplican las sensibilidades semanales de cada acción a dos periodos reales y tres choques hipotéticos. `impacto_solo_significativos` descarta los coeficientes no significativos.
- **GARCH(1,1)** (`Volatilidad_GARCH`): solo con 1 000 rendimientos seguidos, agrupamiento de volatilidad y residuos limpios. `mejor_metodo` indica si superó a métodos simples.
- **Granger:** indica si una variable ayuda a anticipar a otra, no que la cause. Use `p_ajustado`, que corrige por hacer muchas pruebas.
- **VAR y VECM:** se intentan en cada corrida. Hoy no se ejecutan: el VAR deja residuos autocorrelacionados y las series no están cointegradas.
- Cada fecha de corte se conserva en `fact_forecast`, para comparar después lo proyectado con lo ocurrido.
- Los datos macro usados son los vigentes hoy, ya revisados; en su momento pudieron ser otros.

## Presupuesto contra real

Doble clic en `PRESUPUESTO.bat` (o `python main.py --budget`). También se actualiza con el botón principal.

**1. Referencia de las 15 empresas**, en `exports/`: `Tablero_Presupuesto.html` se abre con doble clic, y `detalle/Presupuesto_vs_Real.xlsx` sirve para Excel o Power BI.

- **Es una estimación, no el presupuesto oficial de las empresas.** Ventas: mismo trimestre del año anterior por el crecimiento medio de tres años. Demás líneas: ventas presupuestadas por su peso habitual en ese trimestre.
- Cada año usa solo informes de años anteriores. El de un año nuevo aparece cuando se publica el cuarto trimestre anterior.
- La hoja `Precision` la compara con repetir el año anterior. No acierta más: úsela para comparar, no para predecir.
- Costos y gastos van en negativo: una diferencia positiva favorece a la utilidad. `EN LÍNEA` es hasta 5 % de diferencia.
- **EBITDA (solo en el Excel; el tablero termina en la utilidad neta):** utilidad operativa más depreciación y amortización. Solo Cerro Verde, Pacasmayo y Backus publican la depreciación en su flujo de efectivo de la SMV; las demás quedan como `NO INFORMADO`. En bancos no se calcula.
- **Hoja 2 del tablero, "Indicadores y riesgo":** ROE, margen, beta, volatilidad, VaR, escenarios y un nivel crediticio **estimado** (AAA a D) con el puntaje Z'' de Altman (2005) para mercados emergentes (`engines/credit`, tabla `fact_credito`). No es la calificación de una agencia: solo usa cuatro razones contables. No se aplica a Credicorp ni BBVA.
- La nota avisa si la empresa cambió la presentación de cuentas o si los trimestres no suman el informe anual.

**2. Presupuesto propio**, en `mi_presupuesto/`: llene `Plantilla_presupuesto.xlsx`, guárdela, ciérrela y ejecute `PRESUPUESTO.bat`. El resultado queda en `mi_presupuesto/resultados/`. Para otra empresa o año, haga una copia de la plantilla en la misma carpeta. Si escribe una de las 15 empresas y deja vacío lo real, se toma de la SMV.

Esa carpeta **no se sube a GitHub** y sus datos no entran a la base. Haga sus propias copias de respaldo.

## Configuración (`config/`)

- `presupuesto.toml`: años de base y tolerancia de la comparación.
- `settings.toml`: fechas, pausas, reintentos y tolerancias.
- `universe.toml`: empresas. Para retirar una, `en_muestra = false`; su historia se conserva. Para agregar una, copie un bloque con un `id` nuevo.
- `plan_cuentas.toml`: equivalencia entre conceptos y cuentas de la SMV.
- `modelos.toml`: requisitos, horizontes, grupos y escenarios de los modelos.
- `riesgo.toml`: ventanas, mínimos, exclusiones y supuestos del motor de riesgo.
- `series_bcrp.toml`: series económicas. Para agregar una, copie un bloque con su código del BCRP.

Para agregar una fuente: cree una clase en `connectors/` con los métodos de `connectors/base.py`, regístrela en `connectors/__init__.py` y añádala a `dim_fuente` (en `database/db.py`) y a `[pausa]` en `settings.toml`.

No se necesitan contraseñas: las cuatro fuentes son públicas.

## Pruebas

```powershell
python -m unittest discover -s tests -t .
```

No usan internet ni tocan la base real.

## Límites conocidos

- La BVL no documenta el servicio que usa su web: puede cambiar sin aviso. Revise sus condiciones de uso antes de redistribuir los datos.
- Solo se carga la base principal de cada empresa (consolidada o individual); ver `[smv] bases` en `settings.toml`.
- La SMV a veces devuelve listados vacíos sin avisar. El programa insiste tres veces y, si sigue vacío, lo reporta; basta repetir la actualización.
- Si un expediente tiene varias versiones, se usa la completa más reciente. La sustituida queda en `log_extraccion` como `eeff_descartado`.
- BBVA 2022 anual no está: la SMV lo publica sin balance. Sus cifras figuran como comparativo (`es_comparativo = 1`) en el informe anual 2023. Cada actualización lo vuelve a intentar y lo reporta como error.
- Engie 2021 anual figura en soles en la SMV, pero sus cifras parecen estar en dólares. Está marcado `OBSERVADO`.
- La primera carga de la SMV tarda entre una y dos horas; las siguientes, unos minutos.
- Credicorp e InRetail no tienen RUC en la muestra, por lo que no hay datos de SUNAT.
- La muestra se eligió con empresas que hoy cotizan y tienen historia larga: tiene sesgo de supervivencia.
- No se verificó la composición del índice MSCI de Perú (su lista no es pública).
