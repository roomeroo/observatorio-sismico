"""Cliente del modelo local (Ollama). Convierte una petición en una ChartSpec validada.

Defensa frente a inyección de instrucciones:
- El modelo no tiene herramientas ni acceso a la base de datos.
- Ollama restringe la salida a un JSON con el esquema de ChartSpec.
- Pydantic vuelve a validar (enumeraciones, rangos, catálogo de países); si no cumple, se
  rechaza. Nada de lo que escribe el modelo se muestra tal cual en el panel.
"""

import json
import logging
import os
import time
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Optional

import httpx
from pydantic import ValidationError

from observatorio.grafica.spec import ChartSpec, catalog, json_schema_for_llm

logger = logging.getLogger(__name__)

SKILL_DIR = Path(__file__).parent / "skill"
MAX_PROMPT_CHARS = 500


class IAError(Exception):
    """La IA no ha podido producir una gráfica válida (mensaje apto para el administrador)."""


def ollama_url() -> str:
    return os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")


def ollama_model() -> str:
    return os.environ.get("OLLAMA_MODEL", "qwen2.5:3b")


@lru_cache(maxsize=1)
def _skill_template() -> tuple[str, str]:
    skill = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    examples = json.loads((SKILL_DIR / "ejemplos.json").read_text(encoding="utf-8"))
    lines = []
    for ex in examples:
        lines.append(f"Petición: {ex['peticion']}\nJSON: {json.dumps(ex['spec'], ensure_ascii=False)}")
    return skill, "\n\n".join(lines)


@lru_cache(maxsize=1)
def system_prompt() -> str:
    """Fijo: Ollama reutiliza su caché entre peticiones (en CPU, leerlo de nuevo tarda minutos)."""
    skill, examples = _skill_template()
    return skill.replace("{subregiones}", ", ".join(sorted(catalog().subregions))).replace("{ejemplos}", examples)


def user_message(prompt: str, current: ChartSpec, today: Optional[date] = None) -> str:
    current_json = current.model_dump_json(exclude_none=True)
    lines = [f"Hoy: {(today or date.today()).isoformat()}", f"Gráfica actual: {current_json}", f"Petición: {prompt}"]
    return "\n".join(lines)


def parse(raw: str) -> ChartSpec:
    """JSON del modelo → ChartSpec. Lanza IAError si no es una gráfica válida."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise IAError("La IA no ha devuelto un JSON válido.") from exc
    if not isinstance(data, dict):
        raise IAError("La IA no ha devuelto un objeto JSON.")
    if data.pop("peticion_valida", True) is False:
        raise IAError("La petición no describe una gráfica de terremotos; no se ha cambiado nada.")
    data = {k: v for k, v in data.items() if v is not None}
    return ChartSpec.model_validate(data)


def _errors(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'spec'}: {e['msg']}" for e in exc.errors()[:5])


async def warm_up() -> None:
    """Carga el modelo y deja la skill en la caché de Ollama (se llama al arrancar la API)."""
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5)) as client:
            await _chat(client, [{"role": "system", "content": system_prompt()},
                                 {"role": "user", "content": user_message("Terremotos por hora en las últimas 24 horas", ChartSpec())}])
        logger.info("Modelo %s preparado", ollama_model())
    except Exception as exc:  # noqa: BLE001 - el arranque de la API no depende de la IA
        logger.warning("No se pudo preparar el modelo de IA: %s", exc)


async def propose(prompt: str, current: ChartSpec, client: Optional[httpx.AsyncClient] = None) -> tuple[ChartSpec, dict]:
    prompt = prompt.strip()
    if not prompt:
        raise IAError("Escribe qué gráfica quieres.")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise IAError(f"La petición es demasiado larga (máximo {MAX_PROMPT_CHARS} caracteres).")

    messages = [
        {"role": "system", "content": system_prompt()},
        {"role": "user", "content": user_message(prompt, current)},
    ]
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(240, connect=5))
    started = time.monotonic()
    try:
        for attempt in range(2):
            raw = await _chat(client, messages)
            try:
                spec = parse(raw)
                return spec, {"model": ollama_model(), "latency_ms": int((time.monotonic() - started) * 1000), "attempts": attempt + 1}
            except ValidationError as exc:
                logger.info("Especificación rechazada (intento %d): %s", attempt + 1, _errors(exc))
                messages += [
                    {"role": "assistant", "content": raw},
                    {"role": "user", "content": f"Ese JSON no es válido: {_errors(exc)}. Corrígelo y devuelve solo el JSON."},
                ]
        raise IAError("La IA no ha conseguido una gráfica válida para esa petición. Prueba a reformularla.")
    finally:
        if own:
            await client.aclose()


async def _chat(client: httpx.AsyncClient, messages: list[dict]) -> str:
    try:
        response = await client.post(
            f"{ollama_url()}/api/chat",
            json={
                "model": ollama_model(),
                "messages": messages,
                "stream": False,
                "format": json_schema_for_llm(),
                "options": {"temperature": 0, "num_ctx": 6144},
                "keep_alive": "24h",
            },
        )
    except httpx.HTTPError as exc:
        logger.error("Ollama no responde: %s", type(exc).__name__)
        raise IAError("El servidor de IA no responde. Inténtalo de nuevo en un minuto.") from exc
    if response.status_code != 200:
        logger.error("Ollama respondió %s", response.status_code)
        raise IAError("El servidor de IA ha devuelto un error.")
    return response.json().get("message", {}).get("content", "")
