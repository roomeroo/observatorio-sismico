"""Rutas del panel: KPIs públicos, gráfica publicada y administración de la gráfica."""

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any, Optional

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from observatorio import auth
from observatorio.grafica import datos, ia, render
from observatorio.grafica.spec import DEFAULT_SPEC, ChartSpec

logger = logging.getLogger(__name__)
router = APIRouter()
limiter = auth.LoginLimiter()

PUBLIC_CACHE_SECONDS = 300
_png_cache: dict[tuple, tuple[float, bytes]] = {}
_render_lock = asyncio.Lock()

# Umbrales de los KPIs (los mismos que el cuaderno de Colab).
FRESH_OK, FRESH_CRIT = 2, 15
RATIO_ATT, RATIO_CRIT = 1.5, 2.0
MAG_ATT, MAG_CRIT = 5.0, 6.0
POLLS_OK, POLLS_CRIT = 99.0, 95.0
HIST_MIN_MAG = 4.0
HIST_YEAR, HIST_DAYS = 2025, 365


async def get_connection(request: Request):
    async with request.app.state.pool.connection() as conn:
        yield conn


Conn = Annotated[psycopg.AsyncConnection, Depends(get_connection)]
Admin = Annotated[str, Depends(auth.require_admin)]


def _iso(value: Optional[datetime]) -> Optional[str]:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if value else None


def _status(value: Optional[float], ok, crit, higher_is_better=False) -> str:
    if value is None:
        return "nd"
    if higher_is_better:
        return "ok" if value >= ok else ("atencion" if value >= crit else "critico")
    return "ok" if value < ok else ("atencion" if value < crit else "critico")


# --- KPIs -------------------------------------------------------------------------
@router.get("/api/kpis")
async def kpis(conn: Conn, horas: int = Query(24, ge=1, le=168), min_mag: Optional[float] = Query(4.0, ge=0, le=9.5)):
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=horas)
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT max(polled_at) FILTER (WHERE status = 'ok'), count(*), count(*) FILTER (WHERE status = 'ok') "
            "FROM observatorio.poll_log WHERE polled_at >= %s",
            [start],
        )
        last_ok, polls, polls_ok = await cur.fetchone()
        if last_ok is None:
            await cur.execute("SELECT max(polled_at) FROM observatorio.poll_log WHERE status = 'ok'")
            last_ok = (await cur.fetchone())[0]
        await cur.execute(
            "SELECT count(*) FROM observatorio.current_events WHERE mode = 'live' AND time_utc >= %s "
            "AND (%s::float8 IS NULL OR mag >= %s)",
            [start, min_mag, min_mag],
        )
        events = (await cur.fetchone())[0]
        await cur.execute(
            "SELECT e.mag, e.place, e.time_utc, c.name FROM observatorio.current_events e "
            "LEFT JOIN observatorio.dim_country c ON c.country_id = e.country_id "
            "WHERE e.mode = 'live' AND e.time_utc >= %s AND e.mag IS NOT NULL ORDER BY e.mag DESC LIMIT 1",
            [start],
        )
        strongest = await cur.fetchone()
        hist_min = max(min_mag or 0.0, HIST_MIN_MAG) if min_mag is not None else None
        hist_count = None
        if hist_min is not None:
            await cur.execute(
                "SELECT count(*) FROM observatorio.historical_events WHERE mag >= %s AND time_utc >= %s AND time_utc < %s",
                [hist_min, datetime(HIST_YEAR, 1, 1, tzinfo=timezone.utc), datetime(HIST_YEAR + 1, 1, 1, tzinfo=timezone.utc)],
            )
            hist_count = (await cur.fetchone())[0]
        await cur.execute("SELECT count(*) FROM observatorio.quarantine_records WHERE quarantined_at >= %s", [start])
        quarantined = (await cur.fetchone())[0]

    fresh_min = (now - last_ok).total_seconds() / 60 if last_ok else None
    expected = hist_count / HIST_DAYS * horas / 24 if hist_count is not None and min_mag is not None and min_mag >= HIST_MIN_MAG else None
    ratio = events / expected if expected else None
    polls_pct = polls_ok * 100 / polls if polls else None
    return {
        "generated": _iso(now),
        "period": {"start": _iso(start), "end": _iso(now), "hours": horas, "min_mag": min_mag},
        "freshness": {
            "minutes": round(fresh_min, 1) if fresh_min is not None else None,
            "last_ok_poll": _iso(last_ok),
            "target": f"< {FRESH_OK} min",
            "status": _status(fresh_min, FRESH_OK, FRESH_CRIT),
        },
        "activity": {
            "events": events,
            "expected_2025": round(expected, 1) if expected is not None else None,
            "ratio": round(ratio, 2) if ratio is not None else None,
            "note": None if expected is not None else "Sin referencia: el histórico 2025 solo tiene M≥4",
            "status": _status(ratio, RATIO_ATT, RATIO_CRIT),
        },
        "max_magnitude": {
            "mag": strongest[0] if strongest else None,
            "place": strongest[1] if strongest else None,
            "time": _iso(strongest[2]) if strongest else None,
            "country": strongest[3] if strongest else None,
            "status": _status(strongest[0] if strongest else None, MAG_ATT, MAG_CRIT),
        },
        "polls": {
            "total": polls,
            "ok": polls_ok,
            "pct_ok": round(polls_pct, 2) if polls_pct is not None else None,
            "quarantined": quarantined,
            "target": f"≥ {POLLS_OK:g} %",
            "status": _status(polls_pct, POLLS_OK, POLLS_CRIT, higher_is_better=True),
        },
    }


# --- Gráfica ----------------------------------------------------------------------
async def _published(conn) -> tuple[Optional[int], ChartSpec, Optional[datetime]]:
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT id, spec, published_at FROM observatorio.chart_versions "
            "WHERE published_at IS NOT NULL ORDER BY published_at DESC LIMIT 1"
        )
        row = await cur.fetchone()
    if not row:
        return None, DEFAULT_SPEC, None
    try:
        return row[0], ChartSpec.model_validate(row[1]), row[2]
    except ValueError:
        logger.error("La versión publicada %s ya no es válida; se usa la gráfica por defecto", row[0])
        return None, DEFAULT_SPEC, None


async def _render(conn, spec: ChartSpec) -> bytes:
    data, meta = await datos.load(conn, spec)
    # matplotlib no es seguro entre hilos: un dibujo cada vez, fuera del bucle de eventos.
    async with _render_lock:
        return await asyncio.to_thread(render.draw, data, spec, meta)


def _png(content: bytes, max_age: int) -> Response:
    return Response(content, media_type="image/png", headers={"Cache-Control": f"public, max-age={max_age}"})


def _describe(version_id: Optional[int], spec: ChartSpec, published_at: Optional[datetime]) -> dict[str, Any]:
    return {
        "version": version_id,
        "published_at": _iso(published_at),
        "title": spec.title(),
        "subtitle": spec.subtitle(),
        "spec": spec.model_dump(mode="json", exclude_none=True),
    }


@router.get("/api/grafica")
async def grafica(conn: Conn):
    return _describe(*(await _published(conn)))


@router.get("/api/grafica.png")
async def grafica_png(conn: Conn):
    version_id, spec, _ = await _published(conn)
    key = ("pub", version_id)
    cached = _png_cache.get(key)
    if cached and time.monotonic() - cached[0] < PUBLIC_CACHE_SECONDS:
        return _png(cached[1], 60)
    content = await _render(conn, spec)
    _png_cache[key] = (time.monotonic(), content)
    return _png(content, 60)


# --- Administración ---------------------------------------------------------------
class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class Propuesta(BaseModel):
    prompt: str = Field(min_length=1, max_length=ia.MAX_PROMPT_CHARS)


@router.post("/api/admin/login")
async def login(body: Login, request: Request, response: Response):
    if not auth.configured():
        raise HTTPException(503, "Administración no configurada")
    ip = auth.client_ip(request)
    if limiter.blocked(ip):
        raise HTTPException(429, "Demasiados intentos fallidos. Espera 15 minutos.")
    if not auth.check_credentials(body.email, body.password):
        limiter.fail(ip)
        logger.warning("Inicio de sesión fallido desde %s", ip)
        raise HTTPException(401, "Usuario o contraseña incorrectos")
    limiter.reset(ip)
    response.set_cookie(
        auth.COOKIE,
        auth.issue_token(body.email.strip().lower()),
        max_age=auth.SESSION_SECONDS,
        httponly=True,
        secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https",
        samesite="strict",
        path="/api/admin",
    )
    return {"user": body.email.strip().lower(), "expires_in": auth.SESSION_SECONDS}


@router.post("/api/admin/logout")
async def logout(_: Admin, response: Response):
    response.delete_cookie(auth.COOKIE, path="/api/admin")
    return {"ok": True}


@router.get("/api/admin/sesion")
async def sesion(user: Admin):
    return {"user": user}


@router.post("/api/admin/grafica/propuestas")
async def proponer(_: Admin, body: Propuesta, conn: Conn):
    _, current, _ = await _published(conn)
    try:
        spec, info = await ia.propose(body.prompt, current)
    except ia.IAError as exc:
        raise HTTPException(422, str(exc)) from exc
    async with conn.cursor() as cur:
        await cur.execute(
            "INSERT INTO observatorio.chart_versions (prompt, spec, model, latency_ms) VALUES (%s, %s, %s, %s) "
            "RETURNING id, created_at",
            [body.prompt.strip(), json.dumps(spec.model_dump(mode="json")), info["model"], info["latency_ms"]],
        )
        version_id, created_at = await cur.fetchone()
    return {**_describe(version_id, spec, None), "created_at": _iso(created_at), "latency_ms": info["latency_ms"]}


async def _version(conn, version_id: int) -> tuple[ChartSpec, Optional[datetime]]:
    async with conn.cursor() as cur:
        await cur.execute("SELECT spec, published_at FROM observatorio.chart_versions WHERE id = %s", [version_id])
        row = await cur.fetchone()
    if not row:
        raise HTTPException(404, "Versión no encontrada")
    return ChartSpec.model_validate(row[0]), row[1]


@router.get("/api/admin/grafica/{version_id}.png")
async def vista_previa(_: Admin, version_id: int, conn: Conn):
    spec, _ = await _version(conn, version_id)
    return _png(await _render(conn, spec), 0)


@router.post("/api/admin/grafica/{version_id}/publicar")
async def publicar(_: Admin, version_id: int, conn: Conn):
    spec, _ = await _version(conn, version_id)
    async with conn.cursor() as cur:
        await cur.execute(
            "UPDATE observatorio.chart_versions SET published_at = clock_timestamp() WHERE id = %s RETURNING published_at",
            [version_id],
        )
        published_at = (await cur.fetchone())[0]
    _png_cache.clear()
    return _describe(version_id, spec, published_at)


@router.get("/api/admin/grafica/historial")
async def historial(_: Admin, conn: Conn, limit: int = Query(30, ge=1, le=100)):
    current_id, _, _ = await _published(conn)
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT id, created_at, prompt, spec, model, latency_ms, published_at FROM observatorio.chart_versions "
            "ORDER BY id DESC LIMIT %s",
            [limit],
        )
        rows = await cur.fetchall()
    items = []
    for r in rows:
        try:
            spec = ChartSpec.model_validate(r[3])
            title, subtitle = spec.title(), spec.subtitle()
        except ValueError:
            title, subtitle = "Versión no válida", ""
        items.append({
            "id": r[0], "created_at": _iso(r[1]), "prompt": r[2], "title": title, "subtitle": subtitle,
            "model": r[4], "latency_ms": r[5], "published_at": _iso(r[6]), "current": r[0] == current_id,
        })
    return {"items": items, "current": current_id}
