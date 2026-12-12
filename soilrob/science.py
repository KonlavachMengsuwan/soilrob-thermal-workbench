"""Native-grid radiometry and measurements. See docs/science.md for the model."""
from __future__ import annotations

import base64
import hashlib
import json
import math
import operator

import numpy as np


METHOD_VERSION = "soilrob-split-path-planck/1.0"
ORIENTATION = "native: x right, y down, origin top left"
UNITS = {
    "emissivity": "1", "reflected_c": "°C", "atmospheric_c": "°C",
    "humidity_pct": "%", "distance_m": "m", "window_enabled": "boolean",
    "window_transmission": "1", "window_c": "°C",
}
MASK_CODES = {0: "valid", 1: "missing raw sample", 2: "invalid inverse Planck domain",
              3: "documented saturation or invalid detector sample"}
STAT_KEYS = ("min_c", "max_c", "mean_c", "median_c", "sd_c", "p05_c", "p25_c",
             "p75_c", "p95_c", "iqr_c", "min_x", "min_y", "max_x", "max_y")


def _number(value, key):
    if value is None or isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{key} requires a finite number")
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"{key} requires a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{key} requires a finite number")
    return number


def _setting(key, value):
    if key == "window_enabled":
        if not isinstance(value, (bool, np.bool_)):
            raise ValueError("window_enabled requires an explicit true or false")
        return bool(value)
    number = _number(value, key)
    if key in ("emissivity", "window_transmission") and not 0 < number <= 1:
        raise ValueError(f"{key} must be greater than zero and at most one")
    if key.endswith("_c") and number <= -273.15:
        raise ValueError(f"{key} must be above absolute zero in °C")
    if key == "humidity_pct" and not 0 <= number <= 100:
        raise ValueError("humidity_pct must be between 0 and 100")
    if key == "distance_m" and number < 0:
        raise ValueError("distance_m must be nonnegative")
    return number


def digest_json(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def profile(recorded, overrides=None, name="As recorded", scope="image", *, camera_info=None):
    """Keep immutable source/effective inputs and provenance even for incomplete files."""
    overrides = dict(overrides or {})
    unknown = overrides.keys() - UNITS.keys()
    if unknown:
        raise ValueError(f"Unknown physical overrides: {', '.join(sorted(unknown))}")
    if overrides and name.strip().casefold() == "as recorded":
        raise ValueError("Choose a distinct name for settings overrides")
    if not name.strip():
        raise ValueError("A profile name is required")
    effective = {}
    fields = {}
    source_fields = {
        "reflected_c":("reflected_k","K"),"atmospheric_c":("atmospheric_k","K"),
        "window_c":("window_k","K"),"humidity_pct":("humidity_stored",
        (camera_info or {}).get("humidity_stored_unit","unavailable")),
        "window_enabled":("window_transmission","1"),
    }
    for key, unit in UNITS.items():
        source_value = recorded.get(key)
        value = overrides.get(key, source_value)
        validation = "within bounds" if value is not None else "missing"
        if value is not None:
            try:
                value = _setting(key, value)
            except ValueError as exc:
                if key in overrides:
                    raise
                validation = "invalid recorded input: " + str(exc)
                value = None
        effective[key] = value
        fields[key] = {"original": source_value, "effective": value, "unit": unit,
                       "scope": scope if key in overrides else "image",
                       "source": "user override" if key in overrides else
                                 ("camera" if source_value is not None else "unavailable"),
                       "validation": validation}
        raw_key, raw_unit = source_fields.get(key,(key,unit))
        if camera_info and raw_key in camera_info:
            fields[key].update(stored_value=camera_info[raw_key],stored_unit=raw_unit,
                               stored_field="FFF.CameraInfo." + raw_key)
            if key=="window_enabled":
                fields[key]["interpretation"]=camera_info.get("window_state_source","Derived from recorded transmission")
    if not effective["window_enabled"]:
        if overrides.keys() & {"window_c", "window_transmission"}:
            raise ValueError("Enable the external window to override its settings")
        if effective["window_enabled"] is False:
            for key in ("window_c", "window_transmission"):
                fields[key]["validation"] = "inapplicable while external window disabled"
    if (effective["window_enabled"] and effective["window_transmission"] == 1
            and "window_c" in overrides):
        raise ValueError("A unit-transmission window has no emission correction")
    identity = {"name": name, "effective": effective, "method_version": METHOD_VERSION}
    result = {**identity, "profile_hash": digest_json(identity), "fields": fields,
              "overrides": overrides, "scope": scope}
    if effective["window_enabled"] and effective["window_transmission"] not in (1, None):
        result["optical_model"] = "Experimental: nonreflecting, emitting window at path midpoint"
    else:
        result["optical_model"] = "Two equal atmospheric segments; unity optical transmission"
    return result


def _calibration(calibration, keys):
    missing = [key for key in keys if calibration.get(key) is None]
    if missing:
        raise ValueError(f"MISSING_CALIBRATION: {', '.join(missing)}")
    return [_number(calibration[key], key) for key in keys]


def convert(counts, calibration, settings, *, encoding="flir-planck-signal", detector_invalid=None):
    """Invert a two-segment radiance balance on verified uncorrected scene signal."""
    if encoding != "flir-planck-signal":
        raise ValueError("UNSUPPORTED_ENCODING: requires verified uncorrected FLIR Planck signal")
    raw = np.asarray(counts)
    if raw.ndim != 2 or raw.dtype.kind not in "iuf":
        raise ValueError("Expected a numeric 2-D native signal")
    if settings.get("window_enabled") is None:
        raise ValueError("MISSING_SETTINGS: window_enabled")
    keys = ["emissivity", "reflected_c", "atmospheric_c", "humidity_pct", "distance_m",
            "window_enabled"]
    if settings["window_enabled"]:
        keys.append("window_transmission")
        if settings.get("window_transmission") != 1:
            keys.append("window_c")
    missing = [key for key in keys if settings.get(key) is None]
    if missing:
        raise ValueError(f"MISSING_SETTINGS: {', '.join(missing)}")
    p = {key: _setting(key, settings[key]) for key in keys}
    r1, r2, b, f, o = _calibration(calibration, ("r1", "r2", "b", "f", "o"))
    if min(r1, r2, b) <= 0:
        raise ValueError("INVALID_CALIBRATION: nonpositive Planck R1, R2 or B")
    tau = 1.0
    if p["distance_m"] > 0:
        a1, a2, b1, b2, x = _calibration(calibration, ("alpha1", "alpha2", "beta1", "beta2", "x"))
        t = p["atmospheric_c"]
        try:
            water = p["humidity_pct"] / 100 * math.exp(1.5587 + t*(.06939 + t*(-.00027816 + t*.00000068455)))
            length = math.sqrt(p["distance_m"] / 2)
            tau = (x*math.exp(-length*(a1+b1*math.sqrt(water))) +
                   (1-x)*math.exp(-length*(a2+b2*math.sqrt(water))))
        except (OverflowError, ValueError) as exc:
            raise ValueError("INVALID_ATMOSPHERIC_TRANSMISSION") from exc
        if not 0 < tau <= 1:
            raise ValueError("INVALID_ATMOSPHERIC_TRANSMISSION")

    def signal(temp_c):
        try:
            denominator = math.exp(b/(temp_c + 273.15)) - f
            if denominator <= 0:
                raise ValueError("Invalid environmental Planck signal")
            return r1 / (r2 * denominator) - o
        except OverflowError as exc:
            raise ValueError("Environmental temperature outside Planck domain") from exc

    e = p["emissivity"]
    w = p.get("window_transmission", 1.0)
    gain = e * tau * w * tau
    if not math.isfinite(gain) or gain <= 0:
        raise ValueError("INVALID_PATH_GAIN")
    background = 0.0
    if e < 1:
        background += (1-e)*tau*w*tau*signal(p["reflected_c"])
    if tau < 1:
        background += (1-tau)*(w*tau+1)*signal(p["atmospheric_c"])
    if w < 1:
        background += (1-w)*tau*signal(p["window_c"])
    observed = np.asarray(raw, dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        shifted = (observed-background)/gain + o
        argument = r1 / (r2*shifted) + f
        temp = b/np.log(argument) - 273.15
    codes = np.zeros(raw.shape, dtype=np.uint8)
    codes[(shifted <= 0) | (argument <= 1) | ~np.isfinite(temp)] = 2
    codes[~np.isfinite(observed)] = 1
    if detector_invalid is not None:
        flagged = np.asarray(detector_invalid)
        if flagged.shape != raw.shape or flagged.dtype != np.bool_:
            raise ValueError("Detector-invalid mask must be boolean and match the native shape")
        codes[flagged] = 3
    temp[codes != 0] = np.nan
    return temp, codes


def _extent(shape, bounds):
    height, width = shape
    try:
        x0, y0, x1, y1 = [operator.index(v) for v in bounds]
    except (TypeError, ValueError) as exc:
        raise ValueError("Region bounds must be four integer sensor coordinates") from exc
    if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
        raise ValueError("Region outside native grid or has empty extent")
    return x0, y0, x1, y1


def region_mask(shape, region):
    h, w = shape
    if not isinstance(region, dict):
        raise ValueError("A region requires a native geometry record")
    kind = region.get("kind")
    required = {"frame":(),"spot":("x","y"),"rectangle":("x0","y0","x1","y1"),"polygon":("points",)}
    if kind not in required or any(k not in region for k in required[kind]):
        raise ValueError("Region kind or required native coordinates are missing")
    if kind == "frame":
        return np.ones(shape, dtype=bool)
    mask = np.zeros(shape, dtype=bool)
    if kind == "spot":
        try:
            x, y = operator.index(region["x"]), operator.index(region["y"])
        except TypeError as exc:
            raise ValueError("Spots require integer native x,y") from exc
        x0, y0, _, _ = _extent(shape, (x, y, x+1, y+1))
        mask[y0, x0] = True
    elif kind == "rectangle":
        x0, y0, x1, y1 = _extent(shape, [region[k] for k in ("x0", "y0", "x1", "y1")])
        mask[y0:y1, x0:x1] = True
    elif kind == "polygon":
        try:
            points = np.asarray(region["points"], dtype=np.float64)
        except (ValueError,TypeError) as exc:
            raise ValueError("Polygon vertices require numeric native coordinates") from exc
        if (points.ndim != 2 or points.shape[1] != 2 or not 3 <= len(points) <= 4096 or
                not np.all(np.isfinite(points)) or (points < 0).any() or
                (points > [w, h]).any() or len(np.unique(points, axis=0)) < 3):
            raise ValueError("A polygon requires 3–4096 finite vertices inside the native extent")
        x = np.arange(w, dtype=float)[None, :] + .5
        y = np.arange(h, dtype=float)[:, None] + .5
        edge = np.zeros(shape, dtype=bool)
        px, py = points[-1]
        for qx, qy in points:
            if py != qy:
                mask ^= ((py > y) != (qy > y)) & (x < (qx-px)*(y-py)/(qy-py)+px)
            cross = (x-px)*(qy-py) - (y-py)*(qx-px)
            edge |= ((abs(cross) <= 1e-12) & (x >= min(px,qx)) & (x <= max(px,qx)) &
                     (y >= min(py,qy)) & (y <= max(py,qy)))
            px, py = qx, qy
        mask |= edge
    else:
        raise ValueError(f"Unknown region kind: {kind}")
    return mask


def stats(temperature, selection=None):
    values = np.asarray(temperature, dtype=np.float64)
    if values.ndim != 2:
        raise ValueError("Expected native 2-D grid")
    selected = np.ones(values.shape, dtype=bool) if selection is None else np.asarray(selection)
    if selected.shape != values.shape or selected.dtype != np.bool_:
        raise ValueError("Selection must be a native boolean mask")
    valid = selected & np.isfinite(values)
    data = values[valid]
    total = int(selected.sum())
    n = data.size
    result = {"total_count": total, "valid_count": n, "invalid_count": total-n,
              "valid_percent": 100*n/total if total else None, "reason": ""}
    if not n:
        return {**result, **dict.fromkeys(STAT_KEYS), "reason": "NO_VALID_PIXELS" if total else "EMPTY_REGION"}
    ys, xs = np.nonzero(valid)
    low, high = data.argmin(), data.argmax()
    p05,p25,median,p75,p95 = np.percentile(data, [5,25,50,75,95], method="linear")
    result.update(min_c=float(data[low]), max_c=float(data[high]), mean_c=float(data.mean()),
                  median_c=float(median), sd_c=float(data.std(ddof=0)), iqr_c=float(p75-p25),
                  p05_c=float(p05),p25_c=float(p25),p75_c=float(p75),p95_c=float(p95),
                  min_x=int(xs[low]), min_y=int(ys[low]),max_x=int(xs[high]),max_y=int(ys[high]))
    return result


def compare_profiles(recorded_temp, alternative_temp):
    a, b = np.asarray(recorded_temp, dtype=float), np.asarray(alternative_temp, dtype=float)
    if a.ndim != 2 or a.shape != b.shape:
        raise ValueError("Profile grids must have the same native extent")
    valid = np.isfinite(a) & np.isfinite(b)
    difference = np.full(a.shape, np.nan)
    difference[valid] = b[valid] - a[valid]
    return {"difference": difference, "valid_count": int(valid.sum()),
            "delta_mean_c": float(np.mean(b[valid])-np.mean(a[valid])) if valid.any() else None,
            "delta_median_c": float(np.median(b[valid])-np.median(a[valid])) if valid.any() else None}


def region_template(shape, regions, orientation=ORIENTATION):
    entries = []
    for region in regions:
        mask = region_mask(shape, region)
        packed = np.packbits(mask.ravel(order="C"), bitorder="big").tobytes()
        entries.append({"region": region, "selected_count": int(mask.sum()),
                        "mask_row_major_packed_base64": base64.b64encode(packed).decode("ascii")})
    return {"schema": "soilrob-native-regions/1", "shape_yx": list(shape), "orientation": orientation,
            "pixel_centres": "(x+0.5,y+0.5)", "entries": entries}


def restore_template(template, shape, orientation=ORIENTATION):
    if (template.get("schema") != "soilrob-native-regions/1" or template.get("shape_yx") != list(shape)
            or template.get("orientation") != orientation):
        raise ValueError("Template version, extent or orientation differs from the target")
    regions = [item["region"] for item in template["entries"]]
    if region_template(shape, regions, orientation)["entries"] != template["entries"]:
        raise ValueError("Stored masks disagree with native region geometry")
    return regions
