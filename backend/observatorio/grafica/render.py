"""Dibujo con seaborn. Un único estilo para todas las gráficas del panel."""

import io
from datetime import datetime, timezone
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
import seaborn as sns  # noqa: E402
from matplotlib.ticker import MaxNLocator  # noqa: E402

from observatorio.grafica.datos import NO_COUNTRY, aggregate  # noqa: E402
from observatorio.grafica.spec import AGGREGATED, LABELS, ChartSpec  # noqa: E402

INK, INK_2, GRID = "#191919", "#666666", "#e7e7e7"
ACCENT = "#257de0"
HIST = "#9aa5b1"
NO_COUNTRY_COLOR = "#b3b3b3"
PALETTES = {
    "azul": "Blues",
    "viridis": "viridis",
    "rocket": "rocket",
    "mako": "mako",
    "crest": "crest",
    "flare": "flare",
    "categorica": "tab10",
}
ORIGIN_COLORS = {"Actual": ACCENT, "2025": HIST}

sns.set_theme(
    style="whitegrid",
    rc={
        "axes.edgecolor": GRID,
        "axes.labelcolor": INK_2,
        "axes.titlecolor": INK,
        "grid.color": GRID,
        "xtick.color": INK_2,
        "ytick.color": INK_2,
        "text.color": INK,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "font.family": "DejaVu Sans",
        "font.size": 10,
    },
)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _hue_order(spec: ChartSpec):
    return ["Actual", "2025"] if spec.comparar_2025 else None


def _palette(spec: ChartSpec, n: int):
    if spec.comparar_2025:
        return ORIGIN_COLORS
    if spec.paleta == "azul" and n <= 1:
        return [ACCENT]
    name = PALETTES[spec.paleta]
    return sns.color_palette(name, n_colors=max(n, 1))


def _time_axis(ax, x: str) -> None:
    locator = mdates.AutoDateLocator(minticks=4, maxticks=10)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m %H:%M" if x == "hora" else "%d/%m"))
    for label in ax.get_xticklabels():
        label.set_rotation(0)


def draw(df: pd.DataFrame, spec: ChartSpec, meta: dict[str, Any]) -> bytes:
    fig, ax = plt.subplots(figsize=(11, 4.6), dpi=110)
    try:
        if df.empty:
            ax.text(0.5, 0.5, "Sin eventos para este periodo y filtros", ha="center", va="center",
                    color=INK_2, fontsize=13, transform=ax.transAxes)
            ax.set_axis_off()
        elif spec.tipo in AGGREGATED:
            _aggregated(ax, aggregate(df, spec, meta["start"], meta["end"]), spec)
        else:
            _distribution(ax, df, spec)

        fig.suptitle(spec.title(), x=0.01, ha="left", fontsize=14, fontweight="bold", color=INK)
        footer = f"{spec.subtitle()} · {meta['rows']:,} eventos".replace(",", ".")
        if meta.get("truncated"):
            footer += " · muestra limitada"
        footer += f" · Fuente: USGS · {datetime.now(timezone.utc):%d/%m/%Y %H:%M} UTC"
        fig.text(0.01, 0.905, footer, ha="left", fontsize=9, color=INK_2)
        fig.tight_layout(rect=(0, 0, 1, 0.9))
        buf = io.BytesIO()
        fig.savefig(buf, format="png", facecolor="white")
        return buf.getvalue()
    finally:
        plt.close(fig)


def _aggregated(ax, data: pd.DataFrame, spec: ChartSpec) -> None:
    x = spec.eje_x
    hue = "origen" if spec.comparar_2025 else spec.grupo
    ylabel = LABELS[spec.metrica]
    if data.empty or data["valor"].isna().all():
        ax.text(0.5, 0.5, "Sin datos suficientes", ha="center", va="center", color=INK_2, transform=ax.transAxes)
        ax.set_axis_off()
        return
    n_hue = data[hue].nunique() if hue else 1

    if spec.tipo == "mapa_calor":
        table = data.pivot_table(index=spec.grupo, columns=x, values="valor", aggfunc="sum", observed=False)
        if x in ("hora", "dia"):
            table.columns = [c.strftime("%d/%m %H" if x == "hora" else "%d/%m") for c in table.columns]
        cmap = PALETTES["azul" if spec.paleta == "categorica" else spec.paleta]
        sns.heatmap(table, ax=ax, cmap=cmap, linewidths=0.4, linecolor="white",
                    cbar_kws={"label": ylabel}, annot=table.size <= 120, fmt=".0f" if spec.metrica == "eventos" else ".1f")
        ax.set_xlabel(_cap(LABELS[x]))
        ax.set_ylabel(_cap(LABELS[spec.grupo]))
        return

    palette = _palette(spec, n_hue)
    if spec.tipo in ("lineas", "area"):
        if x in ("hora", "dia"):
            sns.lineplot(data=data, x=x, y="valor", hue=hue, hue_order=_hue_order(spec), palette=palette if hue else None,
                         color=None if hue else ACCENT, ax=ax, marker="o" if len(data) < 60 else None, linewidth=2)
            if spec.tipo == "area":
                for name, part in (data.groupby(hue) if hue else [(None, data)]):
                    color = palette[name] if isinstance(palette, dict) else (ACCENT if not hue else None)
                    ax.fill_between(part[x], part["valor"].fillna(0), alpha=0.18, color=color)
            _time_axis(ax, x)
        else:
            data = data.assign(**{x: data[x].astype(str)})
            sns.pointplot(data=data, x=x, y="valor", hue=hue, hue_order=_hue_order(spec), palette=palette if hue else None,
                          color=None if hue else ACCENT, ax=ax, markersize=4)
    elif spec.tipo == "barras_horizontales":
        sns.barplot(data=data, y=x, x="valor", hue=hue, hue_order=_hue_order(spec), palette=palette if hue else None,
                    color=None if hue else ACCENT, ax=ax, orient="h")
        ax.set_xlabel(ylabel)
        ax.set_ylabel("")
        if spec.metrica == "eventos":
            ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        if not hue:
            # Igual que en el cuaderno: «Sin país asignado» en gris (dato válido, sin atribución)
            # y etiqueta directa con el valor.
            for patch, label in zip(ax.patches, ax.get_yticklabels()):
                if label.get_text() == NO_COUNTRY:
                    patch.set_facecolor(NO_COUNTRY_COLOR)
            for container in ax.containers:
                ax.bar_label(container, fmt="%.0f" if spec.metrica == "eventos" else "%.1f", padding=3, color=INK_2, fontsize=9)
        _legend(ax, hue)
        return
    else:  # barras
        if x in ("hora", "dia"):
            fmt = "%d/%m %Hh" if x == "hora" else "%d/%m"
            data = data.assign(**{x: data[x].dt.strftime(fmt)})
        sns.barplot(data=data, x=x, y="valor", hue=hue, hue_order=_hue_order(spec), palette=palette if hue else None,
                    color=None if hue else ACCENT, ax=ax)
        labels = ax.get_xticklabels()
        if len(labels) > 16:
            step = max(1, len(labels) // 12)
            for i, label in enumerate(labels):
                label.set_visible(i % step == 0)
        if x in ("pais", "subregion", "continente") or len(labels) > 16:
            plt.setp(ax.get_xticklabels(), rotation=30, ha="right")

    ax.set_xlabel(_cap(LABELS[x]))
    ax.set_ylabel(ylabel)
    ax.set_ylim(bottom=0)
    if spec.metrica == "eventos":
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    _legend(ax, hue)


def _legend(ax, hue) -> None:
    legend = ax.get_legend()
    if legend is not None:
        legend.set_title(LABELS.get(hue, "") if hue and hue != "origen" else "")
        legend.get_frame().set_edgecolor(GRID)


def _distribution(ax, df: pd.DataFrame, spec: ChartSpec) -> None:
    var = spec.variable
    col = "mag" if var == "magnitud" else "depth"
    data = df.dropna(subset=[col])
    hue = "origen" if spec.comparar_2025 else spec.grupo
    if hue in ("pais", "subregion", "continente", "tipo_magnitud"):
        top = data[hue].value_counts().head(min(spec.top, 8)).index
        data = data[data[hue].isin(top)]
    n_hue = data[hue].nunique() if hue else 1
    palette = _palette(spec, n_hue)
    if data.empty:
        ax.text(0.5, 0.5, "Sin valores", ha="center", va="center", color=INK_2, transform=ax.transAxes)
        ax.set_axis_off()
        return

    if spec.tipo == "histograma":
        sns.histplot(data=data, x=col, hue=hue, hue_order=_hue_order(spec), palette=palette if hue else None,
                     color=None if hue else ACCENT, ax=ax, bins=30 if var == "profundidad" else 24,
                     element="step" if hue else "bars", stat="count", common_norm=False)
        ax.set_xlabel(_cap(LABELS[var]))
        ax.set_ylabel("Eventos")
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    elif spec.tipo in ("caja", "violin"):
        x = spec.eje_x
        if x in ("pais", "subregion", "continente", "tipo_magnitud"):
            top = data[x].value_counts().head(spec.top).index
            data = data[data[x].isin(top)]
            order = list(top)
        elif x:
            order = [c for c in data[x].cat.categories if c in set(data[x])]
        else:
            order = None
        plot = sns.boxplot if spec.tipo == "caja" else sns.violinplot
        kwargs = {"cut": 0} if spec.tipo == "violin" else {"fliersize": 2}
        plot(data=data, x=x, y=col, hue=hue, hue_order=_hue_order(spec), order=order, palette=palette if hue else None,
             color=None if hue else ACCENT, ax=ax, **kwargs)
        ax.set_xlabel(_cap(LABELS[x]) if x else "")
        ax.set_ylabel(_cap(LABELS[var]))
        if x in ("pais", "subregion", "continente"):
            plt.setp(ax.get_xticklabels(), rotation=30, ha="right")
    else:  # dispersion
        x = spec.eje_x
        xcol = {"hora": "time_utc", "dia": "time_utc", "magnitud": "mag", "profundidad": "depth"}[x]
        data = data.dropna(subset=[xcol])
        sns.scatterplot(data=data, x=xcol, y=col, hue=hue, hue_order=_hue_order(spec), palette=palette if hue else None,
                        color=None if hue else ACCENT, ax=ax, s=18, alpha=0.6, edgecolor="none")
        ax.set_xlabel(_cap(LABELS[x]))
        ax.set_ylabel(_cap(LABELS[var]))
        if x in ("hora", "dia"):
            _time_axis(ax, x)
        if var == "profundidad":
            ax.invert_yaxis()  # convención: más profundo, más abajo
    _legend(ax, hue)
