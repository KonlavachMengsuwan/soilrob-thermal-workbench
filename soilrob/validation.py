"""Digest joins and descriptive, native-coordinate comparisons against external readings."""
from __future__ import annotations

import base64
import csv
import hashlib
import html
import io
import json
import math
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import numpy as np

from .science import METHOD_VERSION, ORIENTATION, _extent, region_mask, stats


HASH = re.compile(r"[a-f0-9]{64}")
WORKSHEET_COLUMNS = (
    "source_sha256", "software", "software_version", "profile_hash", "settings",
    "settings_equivalent", "orientation", "reference_type", "x0", "y0", "x1", "y1",
    "statistic", "value", "unit", "display_resolution", "operator_notes", "date",
)


def _file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def grid_digest(grid):
    """Canonical little-endian float64, normalised NaNs, with native shape in the digest."""
    data = np.array(grid,dtype="<f8",order="C",copy=True)
    if data.ndim != 2:
        raise ValueError("Expected two native grid dimensions")
    data[np.isnan(data)] = np.nan
    header = f"soilrob/native-f64le/v1:{data.shape[0]}x{data.shape[1]}\n".encode("ascii")
    state = hashlib.sha256(header)
    state.update(memoryview(data).cast("B"))
    return state.hexdigest()


@dataclass
class ReferenceTable:
    rows: list
    by_hash: dict
    issues: list
    file_sha256: str

    @classmethod
    def load(cls, path):
        path = Path(path)
        if path.stat().st_size > 64*1024*1024:
            raise ValueError("Reference table exceeds 64 MiB limit")
        grouped = defaultdict(list)
        issues, rows = [], []
        with path.open(encoding="utf-8-sig", newline="") as stream:
            table = csv.DictReader(stream)
            required = {"image_sha256", "reference_mean_c", "reference_kind"}
            if not required.issubset(table.fieldnames or []):
                raise ValueError("Missing pilot lookup columns: " + ", ".join(sorted(required-set(table.fieldnames or []))))
            if len(set(table.fieldnames)) != len(table.fieldnames):
                raise ValueError("Duplicate reference column names")
            for line, row in enumerate(table, 2):
                if None in row or any(value is None for value in row.values()):
                    issues.append({"line":line,"reason":"MALFORMED_REFERENCE_ROW"})
                    continue
                digest = (row["image_sha256"] or "").strip().lower()
                row["image_sha256"] = digest
                rows.append(row)
                if not HASH.fullmatch(digest):
                    issues.append({"line": line, "reason": "INVALID_REFERENCE_SHA256", "image_sha256": digest})
                    continue
                grouped[digest].append(row)
        for key, group in grouped.items():
            if len(group) > 1:
                issues.append({"image_sha256": key, "reason": "DUPLICATE_REFERENCE", "count": len(group)})
        return cls(rows, dict(grouped), issues, _file_hash(path))

    def match(self, sha256):
        candidates = self.by_hash.get(str(sha256).lower(), [])
        return candidates[0] if len(candidates) == 1 else None

    def match_reason(self, sha256, filename=""):
        if self.match(sha256):
            return "FULL_SHA256"
        if sha256.lower() in self.by_hash:
            return "DUPLICATE_REFERENCE"
        if filename and any(row.get("filename", "").casefold() == filename.casefold() for row in self.rows):
            return "FILENAME_MATCH_HASH_MISMATCH"
        return "NO_REFERENCE"

    def unused(self, seen):
        digests = {key.lower() for key in seen}
        return [row for row in self.rows if row["image_sha256"] not in digests]


def _tolerance(tolerance, justification):
    if tolerance is None:
        return None
    value = float(tolerance)
    if not math.isfinite(value) or value < 0 or not justification.strip():
        raise ValueError("Enter a nonnegative finite tolerance and its justification before applying it")
    return value


def _agreement(error, tolerance):
    if tolerance is None:
        return "descriptive only"
    return "within tolerance" if error <= tolerance else "outside tolerance"


def _tenth(value):
    return Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def box_check(row, computed_mean, *, geometry_verified, as_recorded, settings_equivalent,
              tolerance=None, justification="", evaluation_frozen=False, native_shape=None):
    tolerance = _tolerance(tolerance, justification)
    row = row or {}
    order = str(row.get("pilot_order") or "")
    diagnostic = order.isdecimal() and 1 <= int(order) <= 10
    group = ("diagnostic" if diagnostic else "evaluation") if row else "unmatched"
    out = {**row, "group": group, "computed_first_box_mean_c": computed_mean,
           "evidence": "Computed, unchecked" if computed_mean is not None else "Unassessed",
           "coverage": "first camera box", "field_accuracy": "unassessed", "paired_count": 0,
           "reason": "", "signed_difference_c": None, "agreement": "not comparable",
           "tolerance_c": tolerance, "justification": justification, "method_version": METHOD_VERSION,
           "tilde_warning": row.get("overlay_tilde_seen", "").casefold() == "yes"}
    if not row:
        out["reason"] = "NO_REFERENCE"
    elif row.get("reference_kind") != "camera_overlay_first_box_mean":
        out["reason"] = "UNSUPPORTED_REFERENCE_KIND"
    elif group == "evaluation" and not evaluation_frozen:
        out["reason"] = "EVALUATION_HELD_OUT"
    elif native_shape is not None and any(row.get(k) and str(row[k]).strip() != str(size)
            for k,size in zip(("thermal_height","thermal_width"),native_shape)):
        out["reason"] = "REFERENCE_GEOMETRY_MISMATCH"
    elif not as_recorded or not settings_equivalent:
        out["reason"] = "SETTINGS_NOT_VERIFIED_EQUIVALENT"
    elif not geometry_verified:
        out["reason"] = "FIRST_BOX_GEOMETRY_UNVERIFIED"
    elif computed_mean is None or not np.isfinite(computed_mean):
        out["reason"] = "NO_COMPUTED_BOX_MEAN"
    else:
        try:
            reference = float(row["reference_mean_c"])
        except (ValueError,TypeError,KeyError):
            reference = math.nan
        if not math.isfinite(reference):
            out["reason"] = "INVALID_REFERENCE_VALUE"
            return out
        delta = float(computed_mean)-reference
        agreement = _agreement(abs(delta), tolerance)
        out.update(signed_difference_c=delta, agreement=agreement, paired_count=1,
                   agrees_at_displayed_tenth=(_tenth(computed_mean) == _tenth(reference)),
                   evidence="Discrepancy" if agreement == "outside tolerance" else "Box checked")
    return out


def _celsius(value, unit):
    if unit in ("C", "°C"):
        return value
    if unit == "K":
        return value - 273.15
    if unit in ("F", "°F"):
        return (value-32)*(5/9)
    raise ValueError("Reference units must be C, K or F")


def read_grid(path, delimiter=",", decimal=".", skip_rows=0, skip_columns=0, unit="C",
              missing_values=("", "NA", "NaN")):
    from .storage import generated
    path = Path(path).resolve()
    if generated(path) or (path.name=="temperature_c.csv" and (path.parent/"grid_sidecar.json").is_file()):
        raise ValueError("Select an independent reference grid exported by the reference decoder")
    if path.stat().st_size > 32*1024*1024:
        raise ValueError("Grid exceeds 32 MiB import limit")
    if delimiter not in (",", ";") or decimal not in (",", "."):
        raise ValueError("Unsupported decimal or field separator")
    if min(skip_rows, skip_columns) < 0:
        raise ValueError("Header counts must be nonnegative")
    rows = []
    missing = {token.casefold() for token in missing_values}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter, strict=True)
        for line, fields in enumerate(reader):
            if line < skip_rows:
                continue
            data = []
            for cell in fields[skip_columns:]:
                token = cell.strip()
                if token.casefold() in missing:
                    data.append(math.nan)
                    continue
                if (decimal == "," and "." in token) or (decimal == "." and "," in token):
                    raise ValueError(f"Unexpected decimal separator on line {line+1}")
                try:
                    val = float(token.replace(decimal, "."))
                except ValueError as exc:
                    raise ValueError(f"Invalid grid cell on line {line+1}: {token[:60]}") from exc
                if not math.isfinite(val):
                    raise ValueError(f"Unexpected non-finite value on line {line+1}")
                data.append(val)
            if not data or (rows and len(data) != len(rows[0])):
                raise ValueError(f"Empty or ragged grid on line {line+1}")
            if len(data)*(len(rows)+1) > 2_000_000:
                raise ValueError("Grid exceeds two million native cells")
            rows.append(data)
    if not rows:
        raise ValueError("No numeric grid rows")
    return _celsius(np.array(rows,dtype=np.float64), unit)


def grid_check(computed, reference, *, origin=(0, 0), extent=None, orientation="native",
               tolerance=None, justification=""):
    tolerance = _tolerance(tolerance, justification)
    c, r = np.asarray(computed, dtype=float), np.asarray(reference, dtype=float)
    if c.ndim != 2 or r.ndim != 2 or orientation not in ("native", ORIENTATION):
        raise ValueError("Confirm native top-left orientation for both two-dimensional grids")
    if extent is None:
        if tuple(origin) != (0,0):
            raise ValueError("A region requires explicit half-open bounds")
        extent = (0, 0, c.shape[1], c.shape[0])
    x0,y0,x1,y1 = _extent(c.shape, extent)
    if tuple(origin) != (0,0) and tuple(origin) != (x0,y0):
        raise ValueError("Reference origin differs from the declared extent")
    crop = c[y0:y1, x0:x1]
    if crop.shape != r.shape:
        raise ValueError(f"Extent expects {crop.shape} rows/columns; reference has {r.shape}")
    vc, vr = np.isfinite(crop), np.isfinite(r)
    common = vc & vr
    diff = np.full(r.shape, np.nan, dtype=np.float64)
    diff[common] = crop[common]-r[common]
    n = int(common.sum())
    entire = (0,0,c.shape[1],c.shape[0]) == (x0,y0,x1,y1)
    scope = "full native grid" if entire else "declared native region"
    out = {"coverage":scope, "extent":[x0,y0,x1,y1], "residual":diff, "paired_count":n,
           "total_count":r.size, "computed_missing":int((~vc).sum()), "reference_missing":int((~vr).sum()),
           "missing_in_either":int((~common).sum()), "mismatched_validity_count":int((vc != vr).sum()),
           "tolerance_c":tolerance, "justification":justification, "agreement":"not comparable",
           "evidence":"Computed, unchecked", "field_accuracy":"unassessed",
           "method_version":METHOD_VERSION, "orientation":ORIENTATION, "reason":"NO_VALID_PAIRS" if not n else ""}
    if n:
        data = diff[common]
        absdiff = np.abs(data)
        i = absdiff.argmax()
        yy,xx = np.nonzero(common)
        max_abs = float(absdiff[i])
        agreement = _agreement(max_abs,tolerance)
        if agreement == "within tolerance" and out["mismatched_validity_count"]:
            agreement = "paired values within tolerance; missingness differs"
        label = "Grid checked" if entire and out["mismatched_validity_count"] == 0 else "Selected pixels checked"
        out.update(mean_difference_c=float(data.mean()), mae_c=float(absdiff.mean()),
                   rmse_c=float(np.sqrt(np.mean(data**2))), max_abs_difference_c=max_abs,
                   max_abs_x=int(xx[i]+x0), max_abs_y=int(yy[i]+y0), agreement=agreement,
                   evidence="Discrepancy" if agreement == "outside tolerance" else label)
    return out


def worksheet_checks(path, computed, source_sha256, profile_hash, *, tolerance=None, justification=""):
    _tolerance(tolerance, justification)
    if not HASH.fullmatch(source_sha256) or not HASH.fullmatch(profile_hash):
        raise ValueError("Full source and profile digests are required")
    rows = []
    reference_hash = _file_hash(path)
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if set(WORKSHEET_COLUMNS) - set(reader.fieldnames or ()):
            raise ValueError("Load a completed SoilRob spot/box worksheet template")
        for line, row in enumerate(reader, 2):
            out = {**row, "line":line, "reference_file_sha256":reference_hash, "reason":"",
                   "group":"worksheet", "field_accuracy":"unassessed", "paired_count":0,
                   "evidence":"Computed, unchecked", "agreement":"not comparable",
                    "method_version":METHOD_VERSION, "tolerance_c":tolerance, "justification":justification}
            rows.append(out)
            if None in row or any(val is None for val in row.values()):
                out["reason"]="MALFORMED_WORKSHEET_ROW"
                continue
            if row["source_sha256"].strip().lower() != source_sha256:
                out["reason"] = "SOURCE_HASH_MISMATCH"
                continue
            if row["profile_hash"].strip().lower() != profile_hash or row["settings_equivalent"].casefold() != "yes":
                out["reason"] = "SETTINGS_NOT_VERIFIED_EQUIVALENT"
                continue
            if row["orientation"] not in ("native", ORIENTATION):
                out["reason"] = "ORIENTATION_UNVERIFIED"
                continue
            if not all(row[k].strip() for k in ("software","software_version","settings","date","display_resolution")):
                out["reason"] = "MISSING_REFERENCE_PROVENANCE"
                continue
            try:
                resolution = float(row["display_resolution"])
                if resolution <= 0 or not math.isfinite(resolution):
                    raise ValueError("Invalid display resolution")
                x0, y0 = int(row["x0"]), int(row["y0"])
                if row["reference_type"] == "spot" and row["statistic"] == "single_pixel":
                    if any(row[k].strip() for k in ("x1","y1")):
                        raise ValueError("Single-pixel spots use x0,y0 only")
                    roi = {"kind":"spot", "x":x0, "y":y0}
                    metric, label = "mean_c","Selected pixels checked"
                elif row["reference_type"] == "box" and row["statistic"] in ("mean","median","min","max"):
                    roi = {"kind":"rectangle","x0":x0,"y0":y0,"x1":int(row["x1"]),"y1":int(row["y1"])}
                    metric, label = row["statistic"] + "_c", "Box checked"
                else:
                    raise ValueError("Unsupported reference type or statistic")
                val = _celsius(float(row["value"]), row["unit"])
                if not math.isfinite(val):
                    raise ValueError("Missing reference reading")
                summary = stats(computed, region_mask(computed.shape,roi))
                measured = summary[metric]
                if measured is None:
                    raise ValueError("No valid selected pixels")
                delta = measured - val
                agreement = _agreement(abs(delta),tolerance)
                out.update(computed_c=measured, reference_c=val, signed_difference_c=delta, agreement=agreement,
                           region_valid_count=summary["valid_count"], region_total_count=summary["total_count"],
                           paired_count=1, coverage=row["reference_type"],
                           evidence="Discrepancy" if agreement == "outside tolerance" else label)
                # Compare within the unit and increments actually displayed by the reference.
                factor = 5/9 if row["unit"] in ("F","°F") else 1
                reference_native = Decimal(row["value"])
                calculated_native = Decimal(str(measured / factor + (32 if factor != 1 else 273.15 if row["unit"] == "K" else 0)))
                step = Decimal(str(resolution))
                out["agrees_at_displayed_precision"] = ((reference_native/step).to_integral_value(rounding=ROUND_HALF_UP)
                    == (calculated_native/step).to_integral_value(rounding=ROUND_HALF_UP))
            except (TypeError,ValueError,KeyError,ArithmeticError) as exc:
                out.update(reason=str(exc), paired_count=0, agreement="not comparable", evidence="Computed, unchecked")
    return rows


def write_worksheet_template(path):
    with Path(path).open("x", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(WORKSHEET_COLUMNS)


def _table(rows, keys):
    esc = lambda x: html.escape("" if x is None else str(x))
    return ("<table><thead><tr>" + "".join(f"<th>{esc(k)}</th>" for k in keys) + "</tr></thead><tbody>"
            + "".join("<tr>"+"".join(f"<td>{esc(row.get(k))}</td>" for k in keys)+"</tr>" for row in rows)
            + "</tbody></table>")


def _document(title, body):
    return ("<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'>"
            f"<title>{html.escape(title)}</title><style>body{{font:15px system-ui;margin:2em;color:#202720}} "
            "table{border-collapse:collapse;font-size:.88em}td,th{padding:.35em .6em;border:1px solid #ccc;"
            "vertical-align:top}th{background:#edf1ed;text-align:left}img{max-width:100%}section{overflow-x:auto}"
            "</style><main><h1>"+html.escape(title)+"</h1>"+body+"</main></html>")


def _plot_image(figure):
    stream = io.BytesIO()
    figure.savefig(stream, format="png", dpi=125, bbox_inches="tight")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def _strata(rows):
    grouped = defaultdict(list)
    for row in rows:
        flagged = str(row.get("overlay_tilde_seen","")).lower() == "yes"
        grp = row.get("group") or "inventory"
        grouped[(grp,flagged)].append(row)
    aggregates = []
    for (group, flagged), records in sorted(grouped.items()):
        comparable = [r for r in records if r.get("paired_count") and r.get("signed_difference_c") is not None]
        units = len(records)
        conflicts = 0
        if group in ("diagnostic","evaluation"):
            # One independent reference per source digest. Repeated input paths and
            # profile sensitivity runs remain in the detailed occurrence-level table.
            units = len({r.get("image_sha256") or r.get("source_sha256") for r in records})
            by_source = defaultdict(list)
            for record in comparable:
                if record.get("profile_name","As recorded") == "As recorded":
                    by_source[record.get("image_sha256") or record.get("source_sha256")].append(record)
            comparable = []
            for repeated in by_source.values():
                if len({r["signed_difference_c"] for r in repeated})==1:
                    comparable.append(repeated[0])
                else:
                    conflicts += 1
        values = np.array([float(r["signed_difference_c"]) for r in comparable])
        result = {"group":group,"overlay tilde":flagged,"rows":len(records),"units":units,"paired":len(comparable),
                  "excluded":units-len(comparable), "conflicting repeated results":conflicts}
        if len(values):
            largest = comparable[int(abs(values).argmax())]
            displayed = [r.get("agrees_at_displayed_tenth",r.get("agrees_at_displayed_precision"))
                         for r in comparable]
            result.update(bias_c=values.mean(),mae_c=abs(values).mean(),rmse_c=np.sqrt((values**2).mean()),
                          largest_abs_c=abs(values).max(), largest_difference_source=largest.get("image_sha256") or largest.get("source_sha256"),
                          largest_difference_region=largest.get("coverage"),
                          displayed_agree=sum(val is True for val in displayed),
                          displayed_compared=sum(val is not None for val in displayed))
        aggregates.append(result)
        grouped[(group, flagged)] = comparable
    return grouped, aggregates


def report_html(rows):
    from matplotlib.figure import Figure
    rows = list(rows)
    grid_scopes = {"full native grid","declared native region"}
    grids = [row for row in rows if row.get("coverage") in grid_scopes or row.get("reference_kind")=="grid"]
    scalar_rows = [row for row in rows if row.get("coverage") not in grid_scopes and row.get("reference_kind")!="grid"]
    grouped,aggregates = _strata(scalar_rows)
    scope = ("<p>Residuals equal calculated minus reference in °C. Field accuracy remains unassessed. "
             "Pilot diagnostic and evaluation units count distinct reference image digests. "
             "Worksheet units count measurement rows. Each first-box reading checks one regional mean.</p>")
    body = scope
    if aggregates:
        body += "<h2>Regional and point readings</h2><section>" + _table(aggregates, ["group","overlay tilde","rows","units","paired","excluded","displayed_agree","displayed_compared","conflicting repeated results","bias_c",
                                               "mae_c","rmse_c","largest_abs_c","largest_difference_source","largest_difference_region"]) + "</section>"
    if grids:
        body += ("<h2>Independent native grids</h2><p>Each row counts paired native cells within one declared "
                 "extent. The associated comparison folder includes its residual map and scatterplot.</p><section>" +
                 _table(grids,["source_sha256","profile_name","reference_file","coverage","extent","paired_count","total_count",
                 "computed_missing","reference_missing","mismatched_validity_count","mean_difference_c","mae_c","rmse_c",
                 "max_abs_difference_c","max_abs_x","max_abs_y","tolerance_c","justification","agreement","evidence","reason",
                 "comparison_directory"])+"</section>")
    if any(grouped.values()):
        fig = Figure(figsize=(5,4))
        ax = fig.subplots()
        for group, items in grouped.items():
            pairs = [(r.get("reference_c",r.get("reference_mean_c")),
                      r.get("computed_c",r.get("computed_first_box_mean_c"))) for r in items]
            pairs = [(float(a),float(b)) for a,b in pairs if a is not None and b is not None]
            if pairs:
                ax.scatter(*zip(*pairs),s=16,label=group[0]+(" · tilde" if group[1] else ""))
        lo = min(ax.get_xlim()[0], ax.get_ylim()[0])
        hi = max(ax.get_xlim()[1], ax.get_ylim()[1])
        ax.plot([lo,hi],[lo,hi],color="#666",lw=.8)
        ax.set(xlabel="Reference (°C)",ylabel="Computed (°C)")
        if ax.collections:
            ax.legend()
        body += "<img alt='Paired readings and identity line' src='data:image/png;base64,"+_plot_image(fig)+"'>"
    keys = list(dict.fromkeys(k for row in rows for k in row if k != "residual"))
    body += "<h2>Comparisons and exclusions</h2><section>"+_table(rows,keys)+"</section>"
    return _document("Check against FLIR",body)


def _bundle(parent, writer):
    from .storage import publish
    parent = Path(parent)
    parent.mkdir(parents=True,exist_ok=True)
    folder = "check-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex
    staging = parent / (folder + ".partial")
    staging.mkdir()
    writer(staging)
    hashes = [{"file":f.name, "sha256":_file_hash(f)} for f in sorted(staging.iterdir()) if f.is_file()]
    with (staging/"checksums.csv").open("x",encoding="utf-8",newline="") as f:
        out=csv.DictWriter(f, fieldnames=["file","sha256"])
        out.writeheader()
        out.writerows(hashes)
    publish(staging,parent/folder)
    return parent/folder


def write_grid_bundle(output_parent, computed, reference, result, provenance):
    from matplotlib.figure import Figure
    x0,y0,x1,y1 = result["extent"]
    crop = np.asarray(computed)[y0:y1,x0:x1]
    residual = result["residual"]
    details = {**provenance, **{k:v for k,v in result.items() if k != "residual"},
               "computed_grid_sha256":grid_digest(computed), "imported_reference_grid_sha256":grid_digest(reference)}

    def write(staging):
        np.savetxt(staging/"residual_c.csv",residual,delimiter=",",fmt="%.17g")
        with (staging/"pairs.csv").open("x",encoding="utf-8",newline="") as f:
            out = csv.writer(f)
            out.writerow(["x","y","computed_c","reference_c","residual_c"])
            for y,x in np.ndindex(crop.shape):
                out.writerow([x+x0,y+y0,crop[y,x],reference[y,x],residual[y,x]])
        (staging/"comparison.json").write_text(json.dumps(details,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
        fig=Figure(figsize=(8,3.8),layout="constrained")
        scatter, spatial = fig.subplots(1,2)
        valid = np.isfinite(residual)
        scatter.scatter(reference[valid],crop[valid],s=7,alpha=.6)
        if valid.any():
            lo,hi = min(reference[valid].min(),crop[valid].min()),max(reference[valid].max(),crop[valid].max())
            scatter.plot([lo,hi],[lo,hi],color="#666",lw=.8)
        scatter.set(xlabel="Reference (°C)",ylabel="Computed (°C)")
        bound = np.max(np.abs(residual[valid])) if valid.any() else 0
        bound = max(float(bound),np.finfo(float).eps)
        im=spatial.imshow(residual,extent=(x0-.5,x1-.5,y1-.5,y0-.5),origin="upper",cmap="coolwarm",
                          interpolation="nearest",vmin=-bound,vmax=bound)
        spatial.set(xlabel="Native x",ylabel="Native y",title="Computed − reference")
        fig.colorbar(im,ax=spatial,label="°C",shrink=.8)
        figure = _plot_image(fig)
        (staging/"comparison.png").write_bytes(base64.b64decode(figure))
        body=_table([{"field":k,"value":v} for k,v in details.items()],["field","value"])
        body+="<img alt='Scatterplot and native residual map' src='data:image/png;base64,"+figure+"'>"
        (staging/"validation.html").write_text(_document("Native grid comparison",body),encoding="utf-8")
    return _bundle(output_parent, write)


def write_worksheet_bundle(output_parent, rows, provenance):
    def write(staging):
        fields=list(dict.fromkeys(k for row in rows for k in row))
        with (staging/"validation.csv").open("x",encoding="utf-8",newline="") as f:
            out=csv.DictWriter(f,fieldnames=fields)
            out.writeheader()
            out.writerows(rows)
        (staging/"validation.html").write_text(report_html(rows),encoding="utf-8")
        (staging/"context.json").write_text(json.dumps(provenance,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    return _bundle(output_parent, write)
