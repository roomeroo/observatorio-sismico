"""Especificación de la gráfica: el único formato que se acepta del modelo de IA.

Todo son enumeraciones, números acotados, fechas o nombres que se resuelven contra el
catálogo de países. Cualquier campo desconocido o valor fuera de rango se rechaza.
"""

import json
import unicodedata
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CATALOG_PATH = Path(__file__).resolve().parent.parent / "data" / "paises.geojson"

HISTORICAL_YEAR = 2025
HISTORICAL_MIN_MAG = 4.0
FIRST_DAY = date(2020, 1, 1)
MAX_SPAN_DAYS = 400
PERIODOS = {"1h": 1, "3h": 3, "6h": 6, "12h": 12, "24h": 24, "48h": 48, "72h": 72, "7d": 168, "14d": 336, "30d": 720}

Tipo = Literal[
    "barras", "barras_horizontales", "lineas", "area", "mapa_calor",
    "histograma", "caja", "violin", "dispersion",
]
Metrica = Literal["eventos", "magnitud_media", "magnitud_maxima", "profundidad_media"]
Dimension = Literal[
    "hora", "dia", "hora_del_dia", "dia_semana", "pais", "subregion", "continente",
    "tramo_magnitud", "tramo_profundidad", "tipo_magnitud", "magnitud", "profundidad",
]
Grupo = Literal[
    "pais", "subregion", "continente", "tramo_magnitud", "tramo_profundidad",
    "tipo_magnitud", "dia_semana", "hora_del_dia",
]
Variable = Literal["magnitud", "profundidad"]
Fuente = Literal["en_vivo", "historico_2025"]
Periodo = Literal["1h", "3h", "6h", "12h", "24h", "48h", "72h", "7d", "14d", "30d"]
Paleta = Literal["azul", "viridis", "rocket", "mako", "crest", "flare", "categorica"]

AGGREGATED = {"barras", "barras_horizontales", "lineas", "area", "mapa_calor"}
DISTRIBUTION = {"histograma", "caja", "violin"}
TIME_DIMS = {"hora", "dia"}
CONTINUOUS_DIMS = {"magnitud", "profundidad"}
CATEGORY_DIMS = {
    "hora_del_dia", "dia_semana", "pais", "subregion", "continente",
    "tramo_magnitud", "tramo_profundidad", "tipo_magnitud",
}

LABELS = {
    "hora": "hora (UTC)", "dia": "día (UTC)", "hora_del_dia": "hora del día (UTC)",
    "dia_semana": "día de la semana", "pais": "país", "subregion": "subregión",
    "continente": "continente", "tramo_magnitud": "tramo de magnitud",
    "tramo_profundidad": "tramo de profundidad", "tipo_magnitud": "tipo de magnitud",
    "magnitud": "magnitud", "profundidad": "profundidad (km)",
    "eventos": "Eventos", "magnitud_media": "Magnitud media",
    "magnitud_maxima": "Magnitud máxima", "profundidad_media": "Profundidad media (km)",
}

CONTINENTS_ES = {
    "Africa": "África", "Antarctica": "Antártida", "Asia": "Asia", "Europe": "Europa",
    "North America": "América del Norte", "Oceania": "Oceanía",
    "Seven seas (open ocean)": "Océano abierto", "South America": "América del Sur",
}


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(text.lower().replace("-", " ").split())


class Catalog:
    """Nombres válidos de país, subregión y continente (Natural Earth)."""

    def __init__(self, features: list[dict]):
        self.countries: dict[str, str] = {}
        self.subregions: set[str] = set()
        self.continents: set[str] = set()
        self._lookup: dict[str, str] = {}
        for feature in features:
            p = feature.get("properties") or {}
            code = p.get("ADM0_A3")
            if not code:
                continue
            name = p.get("NAME_ES") or p.get("NAME") or code
            self.countries.setdefault(code, name)
            for alias in (code, name, p.get("NAME"), p.get("ADMIN"), p.get("NAME_EN"), p.get("NAME_LONG")):
                if alias:
                    self._lookup.setdefault(_norm(alias), code)
            if p.get("SUBREGION"):
                self.subregions.add(p["SUBREGION"])
            if p.get("CONTINENT"):
                self.continents.add(p["CONTINENT"])
        self._sub_lookup = {_norm(s): s for s in self.subregions}
        self._cont_lookup = {_norm(c): c for c in self.continents}
        self._cont_lookup.update({_norm(es): en for en, es in CONTINENTS_ES.items() if en in self.continents})

    def country(self, value: str) -> Optional[str]:
        return self._lookup.get(_norm(value))

    def subregion(self, value: str) -> Optional[str]:
        return self._sub_lookup.get(_norm(value))

    def continent(self, value: str) -> Optional[str]:
        return self._cont_lookup.get(_norm(value))


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    return Catalog(json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["features"])


class ChartSpec(BaseModel):
    """Lo que el modelo puede pedir. Nada más."""

    model_config = ConfigDict(extra="forbid", str_max_length=64)

    tipo: Tipo = "barras"
    metrica: Metrica = "eventos"
    eje_x: Optional[Dimension] = "hora"
    grupo: Optional[Grupo] = None
    variable: Optional[Variable] = None
    fuente: Fuente = "en_vivo"
    comparar_2025: bool = False
    periodo: Optional[Periodo] = "24h"
    desde: Optional[date] = None
    hasta: Optional[date] = None
    magnitud_minima: Optional[float] = Field(None, ge=0, le=9.5)
    pais: Optional[str] = None
    subregion: Optional[str] = None
    continente: Optional[str] = None
    top: int = Field(12, ge=3, le=30)
    paleta: Paleta = "azul"
    ordenar_por_valor: bool = False

    @field_validator("pais")
    @classmethod
    def _pais(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        code = catalog().country(v)
        if code is None:
            raise ValueError(f"país desconocido: usa un nombre de país real")
        return code

    @field_validator("subregion")
    @classmethod
    def _subregion(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        name = catalog().subregion(v)
        if name is None:
            raise ValueError("subregión desconocida: usa una de la lista")
        return name

    @field_validator("continente")
    @classmethod
    def _continente(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        name = catalog().continent(v)
        if name is None:
            raise ValueError("continente desconocido: usa uno de la lista")
        return name

    @model_validator(mode="after")
    def _coherente(self) -> "ChartSpec":
        if self.magnitud_minima is not None:
            self.magnitud_minima = round(self.magnitud_minima, 1)

        # Periodo: fechas cerradas o últimas N horas, nunca las dos cosas.
        if self.desde or self.hasta:
            if not (self.desde and self.hasta):
                raise ValueError("indica 'desde' y 'hasta' juntos, o usa 'periodo'")
            if self.hasta <= self.desde:
                raise ValueError("'hasta' debe ser posterior a 'desde' (es exclusivo)")
            if (self.hasta - self.desde).days > MAX_SPAN_DAYS:
                raise ValueError(f"el periodo máximo es de {MAX_SPAN_DAYS} días")
            if self.desde < FIRST_DAY or self.hasta > date.today() + timedelta(days=1):
                raise ValueError("fechas fuera del rango de datos disponible")
            self.periodo = None
            # Fechas de 2025: solo existen en el histórico (los datos en vivo son posteriores).
            if self.hasta <= date(HISTORICAL_YEAR + 1, 1, 1) and self.desde.year == HISTORICAL_YEAR:
                self.fuente, self.comparar_2025 = "historico_2025", False
        elif self.fuente == "historico_2025":
            self.desde, self.hasta, self.periodo = date(2025, 1, 1), date(2026, 1, 1), None
        elif self.periodo is None:
            self.periodo = "24h"

        if self.fuente == "historico_2025":
            if self.desde.year != HISTORICAL_YEAR or self.hasta > date(HISTORICAL_YEAR + 1, 1, 1):
                raise ValueError("el histórico solo cubre 2025")
            if self.comparar_2025:
                raise ValueError("'comparar_2025' solo tiene sentido con la fuente 'en_vivo'")

        # El histórico solo guarda M>=4: cualquier gráfica que lo use aplica ese mínimo
        # para comparar lo mismo con lo mismo.
        if self.fuente == "historico_2025" or self.comparar_2025:
            self.magnitud_minima = max(self.magnitud_minima or 0.0, HISTORICAL_MIN_MAG)

        geo = [x for x in (self.pais, self.subregion, self.continente) if x]
        if len(geo) > 1:
            raise ValueError("usa solo uno de: pais, subregion, continente")

        if self.tipo in AGGREGATED:
            self.variable = None
            if self.eje_x is None:
                raise ValueError(f"'{self.tipo}' necesita 'eje_x'")
            if self.eje_x in CONTINUOUS_DIMS:
                self.eje_x = "tramo_magnitud" if self.eje_x == "magnitud" else "tramo_profundidad"
            if self.tipo in {"lineas", "area"} and self.eje_x not in TIME_DIMS | {"hora_del_dia", "dia_semana"}:
                raise ValueError("líneas y área necesitan un eje temporal: hora, dia, hora_del_dia o dia_semana")
            if self.tipo == "mapa_calor":
                if self.grupo is None:
                    raise ValueError("'mapa_calor' necesita 'grupo' (filas) además de 'eje_x' (columnas)")
                if self.comparar_2025:
                    raise ValueError("'mapa_calor' no admite 'comparar_2025'")
            if self.grupo is not None and self.grupo == self.eje_x:
                raise ValueError("'grupo' y 'eje_x' deben ser distintos")
            if self.comparar_2025 and self.grupo is not None:
                raise ValueError("con 'comparar_2025' el color ya separa actual y 2025: quita 'grupo'")
            if self.metrica == "eventos" and self.tipo == "barras_horizontales" and self.eje_x in TIME_DIMS:
                raise ValueError("las barras horizontales son para categorías, no para el tiempo")
        else:
            if self.variable is None:
                self.variable = "magnitud"
            self.metrica = "eventos"
            if self.tipo == "histograma":
                self.eje_x = None
            elif self.tipo in {"caja", "violin"}:
                if self.eje_x not in CATEGORY_DIMS:
                    self.eje_x = None  # sin categoría: una sola caja / un solo violín
            elif self.tipo == "dispersion":
                if self.eje_x not in {"hora", "dia", "magnitud", "profundidad"}:
                    self.eje_x = "hora"
                if self.eje_x == self.variable:
                    raise ValueError("en dispersión 'eje_x' y 'variable' deben ser distintos")
            if self.grupo is not None and self.grupo == self.eje_x:
                raise ValueError("'grupo' y 'eje_x' deben ser distintos")
        return self

    # --- Periodo resuelto -------------------------------------------------------
    @property
    def hours(self) -> int:
        return PERIODOS[self.periodo or "24h"]

    def window(self, now: Optional[datetime] = None) -> tuple[datetime, datetime]:
        if self.desde and self.hasta:
            return (
                datetime.combine(self.desde, datetime.min.time(), timezone.utc),
                datetime.combine(self.hasta, datetime.min.time(), timezone.utc),
            )
        now = now or datetime.now(timezone.utc)
        return now - timedelta(hours=self.hours), now

    # --- Textos fijos (nunca vienen del modelo) ---------------------------------
    def title(self) -> str:
        if self.tipo in DISTRIBUTION:
            what = f"Distribución de la {LABELS[self.variable]}"
            if self.tipo != "histograma" and self.eje_x:
                what += f" por {LABELS[self.eje_x]}"
        elif self.tipo == "dispersion":
            what = f"{LABELS[self.variable][:1].upper()}{LABELS[self.variable][1:]} frente a {LABELS[self.eje_x]}"
        else:
            what = f"{LABELS[self.metrica]} por {LABELS[self.eje_x]}"
            if self.grupo:
                what += f" y {LABELS[self.grupo]}"
        if self.comparar_2025:
            what += " · comparado con 2025"
        return what

    def subtitle(self) -> str:
        parts = [self.period_label()]
        if self.fuente == "historico_2025":
            parts.append("histórico 2025")
        if self.magnitud_minima is not None:
            parts.append(f"M ≥ {self.magnitud_minima:g}")
        if self.pais:
            parts.append(catalog().countries.get(self.pais, self.pais))
        if self.subregion:
            parts.append(self.subregion)
        if self.continente:
            parts.append(CONTINENTS_ES.get(self.continente, self.continente))
        return " · ".join(parts)

    def period_label(self) -> str:
        if self.desde and self.hasta:
            last = self.hasta - timedelta(days=1)
            if last == self.desde:
                return self.desde.strftime("%d/%m/%Y")
            return f"{self.desde:%d/%m/%Y} – {last:%d/%m/%Y}"
        h = self.hours
        if h % 24 == 0 and h > 24:
            return f"últimos {h // 24} días"
        return f"últimas {h} h"


DEFAULT_SPEC = ChartSpec(tipo="barras", metrica="eventos", eje_x="hora", periodo="24h")


def json_schema_for_llm() -> dict:
    """Esquema que se pasa a Ollama para forzar una salida JSON con esta forma."""
    schema = ChartSpec.model_json_schema()
    # peticion_valida va primero y tipo es obligatorio: el modelo decide antes si es una
    # gráfica y, si lo es, no puede quedarse en un objeto vacío.
    schema["properties"] = {"peticion_valida": {"type": "boolean"}, **schema["properties"]}
    schema["required"] = ["peticion_valida", "tipo"]
    schema["additionalProperties"] = False
    return schema
