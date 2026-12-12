"""Display-only transformations. All bounds are applied to a temporary array."""
from __future__ import annotations

import numpy as np
from PIL import Image
from matplotlib import colormaps
from matplotlib.colors import Normalize
from matplotlib.figure import Figure

PALETTES = ("inferno", "magma", "viridis", "gray")


def limits(array, settings):
    finite = np.asarray(array)[np.isfinite(array)]
    mode = settings.get("mode", "auto")
    if mode in {"manual", "shared"}:
        lo, hi = float(settings["vmin"]), float(settings["vmax"])
        if not np.isfinite([lo, hi]).all() or hi <= lo:
            raise ValueError("Upper colour limit must exceed the lower limit")
    elif mode == "percentile":
        low, high = float(settings.get("low", 2)), float(settings.get("high", 98))
        if not 0 <= low < high <= 100:
            raise ValueError("Percentiles must increase between 0 and 100")
        lo, hi = np.percentile(finite, [low, high]) if finite.size else (0., 1.)
    elif mode == "auto":
        lo, hi = (finite.min(), finite.max()) if finite.size else (0., 1.)
    else:
        raise ValueError("Unknown display range mode")
    if hi == lo:
        lo, hi = lo - .5, hi + .5
    return float(lo), float(hi)


def palette(settings):
    name = settings.get("palette", "inferno")
    name = {"grayscale":"gray", "grey":"gray"}.get(name, name)
    if name not in PALETTES:
        raise ValueError("Unknown palette")
    return colormaps[name + ("_r" if settings.get("reverse") else "")].with_extremes(bad="#00ced1")


def colorize(array, settings=None):
    settings = settings or {}
    lo, hi = limits(array, settings)
    values = np.ma.masked_invalid(array)
    colors = palette(settings)(Normalize(lo, hi, clip=True)(values), bytes=True)[..., :3]
    return (Image.fromarray(np.ascontiguousarray(colors)), (lo, hi),
            int(np.sum(values < lo)) if values.count() else 0,
            int(np.sum(values > hi)) if values.count() else 0)


def figure(array, settings, title, status, regions=()):
    lo, hi = limits(array, settings)
    fig = Figure(figsize=(7.1, 5.3), layout="constrained")
    ax = fig.subplots()
    artist = ax.imshow(array, origin="upper", interpolation="nearest", cmap=palette(settings),
                       vmin=lo, vmax=hi)
    fig.colorbar(artist, ax=ax, label="Temperature (°C)")
    ax.set(title=title + "\n" + status, xlabel="Sensor column x", ylabel="Sensor row y")
    if settings.get("extrema") and np.isfinite(array).any():
        for fn, marker in ((np.nanargmin, "v"), (np.nanargmax, "^")):
            y, x = np.unravel_index(fn(array), array.shape)
            ax.scatter(x, y, marker=marker, edgecolor="black", facecolor="white", s=32)
    levels = settings.get("contours", [])
    if levels and min(array.shape) > 1 and np.isfinite(array).any():
        levels = sorted({float(n) for n in levels if np.nanmin(array) < float(n) < np.nanmax(array)})
        if levels:
            line = ax.contour(array, levels=levels, colors="white", linewidths=.7)
            ax.clabel(line, fontsize=8)
    if settings.get("labels"):
        for region in regions:
            x = region.get("x", region.get("x0"))
            y = region.get("y", region.get("y0"))
            if x is None and region.get("points"):
                x, y = region["points"][0]
            if x is not None and y is not None:
                ax.text(x, y, region.get("label", region.get("id","")), color="white",
                        bbox={"facecolor":"black","alpha":.6,"pad":1,"edgecolor":"none"})
    return fig
