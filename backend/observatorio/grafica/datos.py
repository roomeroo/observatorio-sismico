"""Datos de la gráfica: consultas fijas y parametrizadas, en transacción de solo lectura.

La especificación ya validada solo aporta valores (fechas, magnitud, códigos de país);
el texto SQL no cambia nunca. La agregación se hace después en pandas.
"""

from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd

from observatorio.grafica.spec import CONTINENTS_ES, HISTORICAL_YEAR, ChartSpec

MAX_ROWS = 60_000
STATEMENT_TIMEOUT_MS = 8_000

LIVE_SQL = """
SELECT e.time_utc, e.mag, e.mag_type, e.depth, e.country_id,
       c.name AS pais, c.subregion, c.continent
FROM observatorio.current_events e
LEFT JOIN observatorio.dim_country c ON c.country_id = e.country_id
WHERE e.mode = 'live' AND e.time_utc >= %(start)s AND e.time_utc < %(end)s
  AND (%(min_mag)s::float8 IS NULL OR e.mag >= %(min_mag)s)
  AND (%(country)s::text IS NULL OR e.country_id = %(country)s)
  AND (%(subregion)s::text IS NULL OR c.subregion = %(subregion)s)
  AND (%(continent)s::text IS NULL OR c.continent = %(continent)s)
ORDER BY e.time_utc
LIMIT %(limit)s
"""

HISTORICAL_SQL = LIVE_SQL.replace("observatorio.current_events e", "observatorio.historical_events e").replace(
    "e.mode = 'live' AND ", ""
)

WEEKDAYS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
MAG_BINS = [-np.inf, 2, 3, 4, 5, 6, 7, np.inf]
MAG_LABELS = ["< 2", "2–3", "3–4", "4–5", "5–6", "6–7", "≥ 7"]
DEPTH_BINS = [-np.inf, 10, 35, 70, 300, np.inf]
DEPTH_LABELS = ["< 10 km", "10–35 km", "35–70 km", "70–300 km", "≥ 300 km"]
NO_COUNTRY = "Sin país asignado"


def shift_to_year(moment: datetime, year: int) -> datetime:
    try:
        return moment.replace(year=year)
    except ValueError:  # 29 de febrero
        return moment.replace(year=year, day=28)


async def _fetch(conn, sql: str, params: dict[str, Any]) -> pd.DataFrame:
    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute("SET TRANSACTION READ ONLY")
            await cur.execute(f"SET LOCAL statement_timeout = {STATEMENT_TIMEOUT_MS}")
            await cur.execute(sql, params)
            rows = await cur.fetchall()
            cols = [d.name for d in cur.description]
    return pd.DataFrame(rows, columns=cols)


async def load(conn, spec: ChartSpec, now: Optional[datetime] = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Filas de eventos para la especificación. Columna ``origen`` = Actual / 2025."""
    start, end = spec.window(now)
    params = {
        "start": start,
        "end": end,
        "min_mag": spec.magnitud_minima,
        "country": spec.pais,
        "subregion": spec.subregion,
        "continent": spec.continente,
        "limit": MAX_ROWS,
    }
    frames = []
    if spec.fuente == "historico_2025":
        df = await _fetch(conn, HISTORICAL_SQL, params)
        df["origen"] = "2025"
        frames.append(df)
    else:
        df = await _fetch(conn, LIVE_SQL, params)
        df["origen"] = "Actual"
        frames.append(df)
        if spec.comparar_2025:
            years = start.year - HISTORICAL_YEAR
            hist = await _fetch(
                conn,
                HISTORICAL_SQL,
                {**params, "start": shift_to_year(start, HISTORICAL_YEAR), "end": shift_to_year(end, end.year - years)},
            )
            # Se desplaza al año actual para dibujar las dos series sobre el mismo eje.
            hist["time_utc"] = pd.to_datetime(hist["time_utc"], utc=True) + pd.DateOffset(years=years)
            hist["origen"] = "2025"
            frames.append(hist)
    data = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]
    meta = {
        "start": start,
        "end": end,
        "rows": len(data),
        "truncated": any(len(f) >= MAX_ROWS for f in frames),
    }
    return prepare(data), meta


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """Columnas derivadas que puede usar cualquier dimensión."""
    df = df.copy()
    df["time_utc"] = pd.to_datetime(df["time_utc"], utc=True)
    for col in ("mag", "depth"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["magnitud"] = df["mag"]
    df["profundidad"] = df["depth"]
    df["hora"] = df["time_utc"].dt.floor("h")
    df["dia"] = df["time_utc"].dt.floor("D")
    df["hora_del_dia"] = pd.Categorical(df["time_utc"].dt.hour, categories=range(24), ordered=True)
    df["dia_semana"] = pd.Categorical(
        df["time_utc"].dt.day_of_week.map(lambda i: WEEKDAYS[int(i)] if pd.notna(i) else None),
        categories=WEEKDAYS,
        ordered=True,
    )
    df["pais"] = df["pais"].where(df["pais"].notna(), NO_COUNTRY)
    df["subregion"] = df["subregion"].where(df["subregion"].notna(), NO_COUNTRY)
    df["continente"] = df["continent"].map(lambda c: CONTINENTS_ES.get(c, c) if isinstance(c, str) else NO_COUNTRY)
    df["tramo_magnitud"] = pd.cut(df["mag"], MAG_BINS, labels=MAG_LABELS, right=False)
    df["tramo_profundidad"] = pd.cut(df["depth"], DEPTH_BINS, labels=DEPTH_LABELS, right=False)
    df["tipo_magnitud"] = df["mag_type"].fillna("ND").astype(str).str.lower()
    return df


def aggregate(df: pd.DataFrame, spec: ChartSpec, start: datetime, end: datetime) -> pd.DataFrame:
    """Tabla larga ``x, [grupo], valor`` para los tipos agregados (barras, líneas, área, mapa de calor)."""
    x = spec.eje_x
    hue = "origen" if spec.comparar_2025 else spec.grupo
    keys = [x] + ([hue] if hue else [])
    source = {"eventos": None, "magnitud_media": "mag", "magnitud_maxima": "mag", "profundidad_media": "depth"}[spec.metrica]
    how = {"eventos": "size", "magnitud_media": "mean", "magnitud_maxima": "max", "profundidad_media": "mean"}[spec.metrica]

    if df.empty:
        out = pd.DataFrame(columns=keys + ["valor"])
    elif source is None:
        out = df.groupby(keys, observed=True).size().reset_index(name="valor")
    else:
        out = df.groupby(keys, observed=True)[source].agg(how).reset_index(name="valor")

    # Huecos sin eventos: cuentan como 0 en recuentos (no en medias, que no existen).
    if x in ("hora", "dia"):
        freq = "h" if x == "hora" else "D"
        full = pd.date_range(
            pd.Timestamp(start).floor(freq), pd.Timestamp(end - pd.Timedelta(microseconds=1)).floor(freq), freq=freq, tz=timezone.utc
        )
        groups = sorted(out[hue].dropna().unique()) if hue else [None]
        if hue and spec.comparar_2025:
            groups = ["Actual", "2025"]
        index = pd.MultiIndex.from_product([full, groups], names=[x, hue]) if hue else pd.Index(full, name=x)
        out = out.set_index(keys)["valor"].reindex(index)
        if spec.metrica == "eventos":
            out = out.fillna(0)
        out = out.reset_index(name="valor")
    elif spec.metrica == "eventos" and x in ("hora_del_dia", "dia_semana", "tramo_magnitud", "tramo_profundidad"):
        cats = list(df[x].cat.categories) if not df.empty else []
        if cats:
            groups = ["Actual", "2025"] if spec.comparar_2025 else (sorted(out[hue].dropna().unique()) if hue else [None])
            index = pd.MultiIndex.from_product([cats, groups], names=[x, hue]) if hue else pd.Index(cats, name=x)
            out = out.set_index(keys)["valor"].reindex(index).fillna(0).reset_index(name="valor")

    # Categorías con muchos valores (países, subregiones): solo las N mayores.
    if x in ("pais", "subregion", "continente", "tipo_magnitud") and not out.empty:
        top = out.groupby(x)["valor"].sum().sort_values(ascending=False).head(spec.top).index
        out = out[out[x].isin(top)]
        order = list(top)
        out[x] = pd.Categorical(out[x], categories=order, ordered=True)
    if spec.grupo in ("pais", "subregion", "continente", "tipo_magnitud") and not out.empty:
        top = out.groupby(spec.grupo)["valor"].sum().sort_values(ascending=False).head(min(spec.top, 10)).index
        out = out[out[spec.grupo].isin(top)]
    if spec.ordenar_por_valor and x not in ("hora", "dia") and not out.empty:
        order = out.groupby(x, observed=True)["valor"].sum().sort_values(ascending=False).index
        out[x] = pd.Categorical(out[x].astype(str), categories=[str(o) for o in order], ordered=True)
    return out.sort_values(keys).reset_index(drop=True)
