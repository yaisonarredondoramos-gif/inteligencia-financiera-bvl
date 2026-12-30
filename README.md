# Inteligencia financiera de la Bolsa de Lima

Un programa en Python que descarga información pública de 15 empresas, la ordena y entrega **una base consolidada, lista para Power Query, Power Pivot o Power BI**. No usa IA para funcionar.

**[Ver los tableros](https://yaisonarredondoramos-gif.github.io/inteligencia-financiera-bvl/)**

## Cómo funciona

```mermaid
flowchart LR
    F["4 fuentes públicas<br/>SMV · BVL · BCRP · SUNAT"] --> E["Extrae y valida"]
    E --> D[("Base de datos<br/>SQLite")]
    D --> M["Motores de cálculo"]
    M --> B["Base_Maestra.xlsx"]
    B --> T["Power Query · Power Pivot<br/>Power BI"]
```

| Motor | Qué hace |
|---|---|
| **Extracción** | Descarga solo lo nuevo, guarda el original y rechaza datos inválidos |
| **Finanzas corporativas** | Liquidez, deuda, márgenes y ROE por empresa |
| **Inversión y riesgo** | Precios ajustados, rendimientos, beta, volatilidad y VaR |
| **Modelos y proyecciones** | Proyecciones y escenarios, comprobados contra el pasado |
| **Presupuesto** | Budget de referencia, estimado con el historial. No es el oficial de cada empresa |

## Qué entrega

`exports/Base_Maestra.xlsx`: siete tablas que se relacionan entre sí, una hoja que explica cómo se obtuvo cada una y un diccionario.

| Tabla | Contenido | Se une por |
|---|---|---|
| `t_Resultados` | Budget y real por trimestre | `id_empresa`, `fecha`, `id_linea` |
| `t_Balance` | Activo, pasivo, patrimonio y ROE | `id_empresa`, `fecha` |
| `t_Precios` | Precio y rendimiento diario | `id_empresa`, `fecha` |
| `t_Macro` | Dólar, tasas, inflación, PBI y metales | `fecha` |
| `t_Empresas`, `t_Calendario`, `t_Lineas` | Tablas de apoyo | |

`exports/Tablero_Presupuesto.html` es un tablero que se abre con doble clic. El detalle completo queda en `exports/detalle/`.

## Uso

Windows y Python 3.11 o superior.

```powershell
python -m pip install -r requirements.txt
python main.py --update all --historico
```

Después, doble clic en `ACTUALIZAR.bat`. En Excel: **Datos > Obtener datos > De un libro**, elige `Base_Maestra.xlsx` y carga las tablas al modelo de datos.

## Carpetas

| Carpeta | Contenido |
|---|---|
| `connectors`, `extraction` | Conexión con cada fuente |
| `transformation`, `validation` | Limpieza y control de calidad |
| `database` | Estructura de la base |
| `engines`, `forecasting` | Motores de cálculo y modelos |
| `export` | Creación de los Excel y la página |
| `config` | Empresas, fechas y supuestos |
| `selection` | Criterios para elegir las 15 empresas |
| `tests` | Pruebas automáticas |
| `docs` | Página web |
| `documentacion` | [Manual completo](documentacion/MANUAL.md) |

Este repositorio no incluye los datos: se generan en tu computadora. Trabajo académico; no es una recomendación de inversión.
