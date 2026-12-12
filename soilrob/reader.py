"""Read-only JPEG intake. Scientific inputs are read from one immutable snapshot."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import ExifTags, Image

from . import fff
from .science import ORIENTATION, convert, region_mask


READER_VERSION = "soilrob-fff/1.0"
MAX_BYTES = 48 * 1024**2
MAX_PIXELS = 16_000_000
PNG = b"\x89PNG\r\n\x1a\n"
TIFF = (b"II*\0", b"MM\0*")


@dataclass
class Frame:
    path: Path
    sha256: str = ""
    size: int = 0
    display: Image.Image | None = None
    visible: Image.Image | None = None
    embedded_preview: Image.Image | None = None
    raw_payload: bytes | None = None
    raw_original: bytes | None = None
    raw_ext: str = ""
    embedded: bytes | None = None
    embedded_ext: str = ""
    counts: np.ndarray | None = None
    candidate_counts: np.ndarray | None = None
    calibration: dict = field(default_factory=dict)
    settings: dict = field(default_factory=dict)
    model: str = ""
    tools: list = field(default_factory=list)
    metadata: dict = field(default_factory=lambda: {"reader_version": READER_VERSION,
        "synthetic": False, "assets": {}, "numeric":{}, "formatted":{}})
    exif: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    times: dict = field(default_factory=lambda: {"uncertainty":"camera clock and timezone unverified"})
    encoding: str = "unsupported"
    orientation: str = ORIENTATION
    statuses: dict = field(default_factory=lambda: {"display":"UNAVAILABLE", "rgb":"NO_VISIBLE_PAYLOAD",
        "raw":"NO_THERMAL_PAYLOAD", "calibration":"MISSING_CALIBRATION", "conversion":"NO_THERMAL_PAYLOAD",
        "geometry":"NO_MEASUREMENT_TOOLS", "reference":"UNCHECKED"})


def _snapshot(path, limit=MAX_BYTES):
    with Path(path).open("rb") as stream:
        if os.fstat(stream.fileno()).st_size > limit:
            raise ValueError(f"File exceeds {limit:,}-byte reader limit")
        data = stream.read(limit+1)
    if len(data) > limit:
        raise ValueError("File grew beyond reader limit")
    return data


def _run(executable, args, data=None):
    # Never re-open a camera file by path in the external process. UTF-16 paths
    # work with Python open(), and the decoder sees the exact bytes hashed here.
    result = subprocess.run([executable, "-config", "", *args], input=data, capture_output=True,
        shell=False, timeout=16, env={**os.environ, "LC_ALL":"C", "LANG":"C"},
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    warning = result.stderr.decode("utf-8", "replace").strip()
    if result.returncode:
        raise ValueError(warning[:2000] or f"ExifTool exit {result.returncode}")
    return result.stdout, warning


@lru_cache(maxsize=12)
def _version(path, identity):
    data, _ = _run(path, ["-ver"])
    version = data.decode("ascii").strip()
    if not re.fullmatch(r"[0-9]+\.[0-9]+", version):
        raise ValueError("Unrecognised ExifTool version response")
    return version


def diagnostics(exiftool=None):
    root = Path(__file__).resolve().parents[1]
    if exiftool is None:
        local = root / ".tools" / "exiftool-13.68_64" / "exiftool.exe"
        selected = local if local.is_file() else shutil.which("exiftool")
    else:
        selected = exiftool
    try:
        if not selected:
            raise FileNotFoundError("ExifTool not installed")
        path = Path(selected).resolve(strict=True)
        stat = path.stat()
        version = _version(str(path), (stat.st_size, stat.st_mtime_ns))
        return {"path":str(path), "version":version, "status":"AVAILABLE"}
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError) as exc:
        return {"path":str(selected or ""), "version":"", "status":"DECODER_MISSING", "reason":str(exc)}


def _jsonable(value):
    if isinstance(value, bytes):
        return {"encoding":"base64", "value":base64.b64encode(value).decode("ascii")}
    if isinstance(value, (tuple,list)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k):_jsonable(v) for k,v in value.items()}
    if type(value) in (str, int, float, bool) or value is None:
        if isinstance(value, float) and not np.isfinite(value):
            return str(value)
        return value
    return str(value)


def _tiff_limits(data):
    """Preflight a single uncompressed classic TIFF directory before Pillow decodes it."""
    if len(data) < 10:
        raise ValueError("Truncated TIFF")
    order = "<" if data[:2] == b"II" else ">"
    directory = struct.unpack_from(order+"I",data,4)[0]
    if directory < 8 or directory+2 > len(data):
        raise ValueError("Invalid TIFF directory offset")
    n = struct.unpack_from(order+"H",data,directory)[0]
    end = directory+2+12*n
    if n > 256 or end+4 > len(data) or struct.unpack_from(order+"I",data,end)[0]:
        raise ValueError("Unsupported TIFF directory or additional page")
    sizes = {1:1,2:1,3:2,4:4,5:8,6:1,7:1,8:2,9:4,10:8,11:4,12:8}
    tags = {}
    for i in range(n):
        off = directory+2+12*i
        tag,fmt,count = struct.unpack_from(order+"HHI",data,off)
        if fmt not in sizes or count > 2**20 or tag in tags:
            raise ValueError("Unsupported TIFF tag type, length or duplicate")
        length = count*sizes[fmt]
        start = off+8 if length <= 4 else struct.unpack_from(order+"I",data,off+8)[0]
        if start+length > len(data):
            raise ValueError("Invalid TIFF tag bounds")
        tags[tag] = (fmt,count,start)
    if any(tag in tags for tag in (322,323,324,325,330)):
        raise ValueError("Tiled and multi-image TIFF payloads are unsupported")
    def scalar(tag, default=None):
        if tag not in tags:
            return default
        fmt,count,start = tags[tag]
        if fmt not in (3,4) or count != 1:
            raise ValueError("Unsupported TIFF scalar format")
        return struct.unpack_from(order+("H" if fmt==3 else "I"),data,start)[0]
    w,h = scalar(256,0),scalar(257,0)
    if not 0 < w*h <= MAX_PIXELS or scalar(259,1) != 1 or scalar(277,1) not in (1,3,4):
        raise ValueError("TIFF exceeds pixel limit or uses unsupported compression/channels")
    if 258 in tags:
        fmt,count,start = tags[258]
        if fmt != 3 or count not in (1,3,4) or max(struct.unpack_from(order+str(count)+"H",data,start)) > 16:
            raise ValueError("Unsupported TIFF sample depth")


def _image(data, allowed):
    if data.startswith(TIFF):
        _tiff_limits(data)
    with Image.open(io.BytesIO(data), formats=list(allowed)) as im:
        if im.width * im.height > MAX_PIXELS or im.width < 1 or im.height < 1:
            raise ValueError("Image dimensions exceed decoder limit")
        if getattr(im, "n_frames", 1) != 1:
            raise ValueError("Unsupported multiframe image")
        im.verify()
    with Image.open(io.BytesIO(data), formats=list(allowed)) as im:
        im.load()
        return im.copy()


def _display(frame, data):
    with Image.open(io.BytesIO(data), formats=["JPEG"]) as im:
        if im.width*im.height > MAX_PIXELS:
            raise ValueError("Display image exceeds reader pixel limit")
        im.load()
        frame.display = im.convert("RGB")
        frame.statuses["display"] = "AVAILABLE"
        t = im.getexif()
        groups = [("IFD0", t)]
        for tag in (34665,34853):
            if tag in t:
                groups.append(("ExifIFD" if tag==34665 else "GPS", t.get_ifd(tag)))
        for group, fields in groups:
            table = ExifTags.GPSTAGS if group=="GPS" else ExifTags.TAGS
            for tag, val in fields.items():
                frame.exif[f"{group}:{table.get(tag, tag)}"] = _jsonable(val)
        frame.model = str(frame.exif.get("IFD0:Model", ""))
    for key in ("ExifIFD:DateTimeOriginal", "ExifIFD:DateTimeDigitized", "IFD0:DateTime"):
        if key in frame.exif:
            frame.times[key] = frame.exif[key]


def _exiftool_info(frame, data, exe):
    for section, opts in (("numeric", ["-n"]), ("formatted", [])):
        raw, warn = _run(exe, ["-j", "-G0:1:4", "-a", "-u", "-s", *opts, "-"], data)
        tags = json.loads(raw)[0]
        frame.metadata[section] = tags
        if warn:
            frame.warnings.append(warn)
        for key, value in tags.items():
            if key.rsplit(":", 1)[-1] in ("Warning", "Error"):
                if str(value) not in frame.warnings:
                    frame.warnings.append(str(value))
    frame.exif = {"pillow":frame.exif, **{name:{k:v for k,v in frame.metadata[name].items()
                  if k.startswith("EXIF:")} for name in ("numeric","formatted")}}


def _ext(data):
    if data.startswith(PNG):
        return "png"
    if data.startswith(b"\xff\xd8"):
        return "jpg"
    if data.startswith(TIFF):
        return "tif"
    return "bin"


def _asset(data, **fields):
    return {"sha256":hashlib.sha256(data).hexdigest(), "bytes":len(data), **fields}


def _candidate_stats(counts):
    return {"min":int(counts.min()), "median":float(np.median(counts)), "max":int(counts.max()),
            "corners_tl_tr_bl_br":[int(v) for v in counts[[0,0,-1,-1],[0,-1,0,-1]]]}


def _counts_from_image(data, ext, shape):
    if ext == "png" and (data[12:16] != b"IHDR" or data[24:26] != bytes([16,0])):
        raise ValueError("Raw PNG must be 16-bit grayscale")
    im = _image(data, ["PNG" if ext=="png" else "TIFF"])
    array = np.asarray(im)
    if array.shape != shape or array.dtype.kind != "u" or array.dtype.itemsize != 2:
        raise ValueError("Thermal dimensions, depth or channel count mismatch")
    return array.astype(np.uint16, copy=True)


def _corroborate(frame, path, counts):
    evidence = _snapshot(path, 8*1024**2)
    spec = json.loads(evidence)
    if (not isinstance(spec, dict) or spec.get("schema") != 1 or spec.get("source_sha256") != frame.sha256
            or spec.get("orientation") != "native-top-left" or spec.get("unit") != "digital counts"
            or not all(isinstance(spec.get(k), str) and spec[k].strip() for k in ("software","version"))):
        raise ValueError("Raw evidence must identify the source digest, native orientation, units and software/version")
    if "counts" in spec:
        expected = np.asarray(spec["counts"])
        if expected.shape != counts.shape or expected.dtype.kind not in "iu" or not np.array_equal(expected, counts):
            raise ValueError("Independent raw-count grid disagrees with frozen decoder rule")
        if np.array_equal(counts, counts.byteswap()):
            raise ValueError("Reference cannot discriminate the two byte orders")
        paired = counts.size
        scope = "full native count grid for this digest"
    else:
        samples = spec.get("samples")
        if not isinstance(samples,list) or len(samples) < 3 or len(samples) > counts.size:
            raise ValueError("Supply the raw grid or at least three asymmetric raw count samples")
        coords = []
        expected = []
        for sample in samples:
            if not isinstance(sample, dict) or any(type(sample.get(k)) is not int for k in ("x","y","count")):
                raise ValueError("Each raw sample requires integer x, y and count")
            x,y = sample["x"], sample["y"]
            if not (0 <= x < counts.shape[1] and 0 <= y < counts.shape[0]):
                raise ValueError("Raw sample is outside the native plane")
            coords.append((x,y))
            expected.append(sample["count"])
        points = np.array(coords)
        if len(set(coords)) != len(coords) or np.linalg.matrix_rank(points-points[0]) < 2:
            raise ValueError("Select distinct, non-collinear raw reference locations")
        x,y = points.T
        if not np.array_equal(counts[y,x], expected):
            raise ValueError("Selected independent counts disagree with frozen decoder rule")
        alternatives = (counts.byteswap(), counts[:,::-1], counts[::-1,:], counts[::-1,::-1],
                        counts.T.reshape(counts.shape))
        if any(np.array_equal(alt[y,x],expected) for alt in alternatives):
            raise ValueError("Select a raw pattern that discriminates byte order and grid orientation")
        paired = len(samples)
        scope = "specified native count samples for this digest"
    frame.metadata["raw_reference"] = {"sha256":hashlib.sha256(evidence).hexdigest(),
        "software":spec["software"], "version":spec["version"], "paired_count":paired,
        "source_sha256":frame.sha256, "scope":scope, "unit":"digital counts"}


def _raw(frame, record, camera, tool_data, raw_reference):
    d = record.data
    if len(d) < 33:
        raise ValueError("Truncated FLIR RawData record")
    order = fff.record_order(d, 2)
    w, h = struct.unpack_from(order+"HH", d, 2)
    data = d[32:]
    ext = _ext(data)
    frame.raw_payload, frame.raw_ext = data, ext
    asset = _asset(data, origin="original FFF RawData record after 32-byte header",
                   extension=ext, record_order=order, width=w, height=h)
    frame.metadata["assets"]["raw"] = asset
    if not 0 < w*h <= MAX_PIXELS:
        raise ValueError("Invalid thermal dimensions")
    if (w,h) != (80,60):
        frame.warnings.append(f"Unexpected AX8 geometry {w} × {h}")
    info = frame.metadata.get("camera_info", {})
    if info.get("width", w) != w or info.get("height", h) != h:
        raise ValueError("CameraInfo and RawData dimensions disagree")
    known_camera = (info.get("model") == "FLIR AX8" and camera is not None and
                    camera.subtype == 1 and camera.version == 115 and camera.data[:2] == b"\x02\0")
    fixture = frame.metadata["synthetic"]
    supported_layout = ((known_camera or fixture) and frame.metadata["fff"]["version"] == 100
                        and record.version == 101 and order == "<" and (w,h) == (80,60))
    asset["detector_saturation_status"] = "Unassessed; no verified per-pixel detector flags in this variant"
    if tool_data:
        asset["exiftool_output"] = _asset(tool_data, extension=_ext(tool_data))
    counts = None
    if ext == "png":
        if tool_data is not None and tool_data != data:
            raise ValueError("Raw extraction disagrees with original PNG bytes")
        candidate = _counts_from_image(data, "png", (h,w))
        swapped = candidate.byteswap()
        frame.candidate_counts = candidate
        asset.update(decoded_words=_candidate_stats(candidate), swapped_words=_candidate_stats(swapped),
                     decoder_transform="Pillow PNG network order to native uint16; no transpose or rotation")
        frame.statuses["raw"] = "BYTE_ORDER_UNRESOLVED"
        variant = supported_layout and record.subtype == 3
        if fixture and variant:
            from .demo import demo_counts
            if np.array_equal(swapped, demo_counts()):
                counts = swapped
                asset["byte_order_evidence"] = "Synthetic generator asymmetric count grid; exact match"
        elif variant and raw_reference is not None:
            _corroborate(frame, raw_reference, swapped)
            counts = swapped
            asset["byte_order_evidence"] = frame.metadata["raw_reference"]["scope"]
        if counts is not None:
            asset["applied_transform"] = "Byte swap after PNG decode"
    elif ext == "bin" and order == "<" and record.subtype == 1 and len(data) == 2*w*h:
        counts = np.frombuffer(data, dtype="<u2").reshape(h,w).astype(np.uint16, copy=True)
        asset["applied_transform"] = "Little-endian uncompressed FFF words, row major"
        if tool_data is not None:
            if _ext(tool_data) != "tif" or not np.array_equal(_counts_from_image(tool_data,"tif",(h,w)), counts):
                raise ValueError("ExifTool TIFF wrapper disagrees with native words")
            frame.raw_payload, frame.raw_ext = tool_data, "tif"
            frame.raw_original = data
            asset["export_origin"] = "ExifTool TIFF-wrapped original little-endian words"
    else:
        frame.statuses["raw"] = "UNSUPPORTED_ENCODING"
    if counts is not None:
        counts.setflags(write=False)
        frame.counts = counts
        frame.statuses["raw"] = "DECODED"
        if supported_layout:
            frame.encoding = "flir-planck-signal"


def _embedded(frame, record, tool_data):
    d = record.data
    if len(d) < 33:
        raise ValueError("Truncated embedded image record")
    data = d[32:]
    frame.embedded, frame.embedded_ext = data, _ext(data)
    info = _asset(data, extension=frame.embedded_ext, origin="original FFF embedded image")
    frame.metadata["assets"]["embedded"] = info
    frame.statuses["rgb"] = "RGB_UNCONFIRMED"
    if tool_data is not None and tool_data != data:
        raise ValueError("Embedded extraction disagrees with original bytes")
    order = fff.record_order(d, 3)
    width, height = struct.unpack_from(order+"HH", d, 2)
    im = _image(data, ["JPEG","PNG"])
    if im.size != (width,height):
        raise ValueError("Embedded image dimensions disagree with FFF")
    info.update(width=width, height=height, decoded_mode=im.mode)
    if im.mode != "RGB":
        info["role"] = "unconfirmed embedded image"
        return
    if frame.embedded_ext == "png":
        frame.embedded_preview = Image.frombytes("YCbCr", im.size, im.tobytes()).convert("RGB")
        info["color_transform"] = "FFF embedded PNG channels interpreted as Y,Cb,Cr and converted to RGB"
    else:
        frame.embedded_preview = im
        info["color_transform"] = "Pillow JPEG colour decoding"
    info["role"] = "unconfirmed embedded preview"


def _tools(frame, records):
    for rec in records:
        before = len(frame.tools)
        try:
            fff.measurements(rec, frame)
        except (ValueError, struct.error) as exc:
            frame.warnings.append(str(exc))
            frame.tools.append({"id":f"Record-{rec.start}", "label":"Unparsed measurement data",
                "kind":"unknown","params":[],"geometry":None,"verified":False,"is_first_box":False,
                "local_settings_verified":False,"source":"FFF measurement record (retained in metadata)"})
        if len(frame.tools) == before:
            frame.warnings.append("Empty camera measurement record")
        for tool in frame.tools[before:]:
            tool["record_sha256"] = hashlib.sha256(rec.data).hexdigest()
    if frame.tools:
        frame.statuses["geometry"] = ("VERIFIED" if all(t["verified"] for t in frame.tools)
                                     else "GEOMETRY_UNVERIFIED")


def _extract(frame, data, exe, raw_reference):
    payload, chunks = fff.extract_fff(data)
    if payload is None:
        return
    header, records = fff.parse_directory(payload)
    frame.metadata["fff"] = {**header, "chunk_count":chunks, "records":[r.summary() for r in records]}

    def single(kind):
        matches = [r for r in records if r.kind == kind]
        if len(matches) > 1:
            frame.warnings.append(f"Multiple FFF records of type {kind}; no unique selection")
            if kind == 1:
                frame.statuses["raw"] = "AMBIGUOUS_THERMAL_PAYLOAD"
            return None
        return matches[0] if matches else None

    camera = single(32)
    if camera:
        try:
            fff.camera_info(camera, frame)
        except (ValueError, struct.error) as exc:
            frame.warnings.append(str(exc))
    frame.metadata["synthetic"] = frame.model == "SYNTHETIC AX8" and header["creator"] == "SOILROB DEMO"
    _tools(frame, [r for r in records if r.kind == 33])
    for kind, name in [(1,"RawThermalImage"),(14,"EmbeddedImage")]:
        record = single(kind)
        if record:
            extracted = None
            if exe:
                try:
                    extracted, warn = _run(exe, ["-b", "-"+name, "-"], data)
                    if warn:
                        frame.warnings.append(warn)
                    if not extracted:
                        frame.warnings.append(f"ExifTool returned no {name}; using bounded FFF reader")
                        extracted = None
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    frame.warnings.append(f"ExifTool {name}: {exc}")
            try:
                if kind==1:
                    _raw(frame, record, camera, extracted, raw_reference)
                else:
                    _embedded(frame, record, extracted)
            except (OSError, ValueError, TypeError, SyntaxError, struct.error, Image.DecompressionBombError) as exc:
                frame.warnings.append(f"{name}: {exc}")
                if kind==1:
                    if frame.statuses["raw"] != "BYTE_ORDER_UNRESOLVED":
                        frame.statuses["raw"] = "DAMAGED_OR_UNSUPPORTED_RAW"
                else:
                    frame.statuses["rgb"] = "RGB_UNCONFIRMED"


def _confirm_box(frame, path):
    evidence = _snapshot(path, 256*1024)
    spec = json.loads(evidence)
    plane = frame.counts if frame.counts is not None else frame.candidate_counts
    fields = ("software","version","operator","checked_date","verified_label","verification_notes")
    if (not isinstance(spec,dict) or spec.get("schema") != 1
            or spec.get("source_sha256") != frame.sha256 or spec.get("orientation") != "native-top-left"
            or plane is None or spec.get("native_shape") != list(plane.shape)
            or spec.get("first_box_confirmed") is not True
            or type(spec.get("local_settings_equivalent")) is not bool
            or not all(isinstance(spec.get(k),str) and spec[k].strip() for k in fields)):
        raise ValueError("Camera box evidence must identify this digest, native grid, first-box identity, "
                         "local settings equivalence, software/version, operator, date and verification notes")
    matches = [t for t in frame.tools if t["id"] == spec.get("source_tool_id") and
               t["record_sha256"] == spec.get("record_sha256")]
    if len(matches) != 1:
        raise ValueError("No matching original camera measurement record and tool identity")
    original = matches[0]
    if original["kind"] != "rectangle" and not original["id"].startswith("Record-"):
        raise ValueError("Supplied camera tool is not a rectangle or opaque measurement record")
    coords = spec.get("bounds_xyxy_half_open")
    if not isinstance(coords,list) or len(coords) != 4 or any(type(v) is not int for v in coords):
        raise ValueError("Supply verified native half-open rectangle bounds as four integers")
    geom = dict(kind="rectangle", x0=coords[0], y0=coords[1], x1=coords[2], y1=coords[3])
    mask = region_mask(plane.shape, geom)
    if not np.any(mask):
        raise ValueError("Independent box includes no native pixels")
    if any(t["is_first_box"] and t is not original for t in frame.tools):
        raise ValueError("First-box identification conflicts with the original tool sequence")
    if original["kind"] == "rectangle" and (original["geometry"] != geom or original["label"] != spec["verified_label"]):
        raise ValueError("Verified box bounds or label conflict with the camera record")
    check = _asset(evidence, origin="Independent camera geometry worksheet",
                   fields={k:v for k,v in spec.items() if k != "schema"})
    frame.metadata["camera_geometry_evidence"] = check
    if original["kind"] == "unknown":
        verified = {**original, "id":original["id"]+"-verified-first-box",
                    "kind":"rectangle","label":spec["verified_label"],"geometry":geom,
                    "source":"External camera tool geometry linked to retained opaque measurement record"}
        frame.tools.append(verified)
    else:
        verified = original
    verified.update(verified=True,is_first_box=True,local_settings_verified=spec["local_settings_equivalent"],
                    geometry_evidence_sha256=check["sha256"])
    frame.statuses["geometry"] = "FIRST_BOX_VERIFIED"


def _visible(frame, path):
    if Path(path).suffix.casefold() == ".json":
        evidence = _snapshot(path, 256*1024)
        spec = json.loads(evidence)
        asset = frame.metadata["assets"].get("embedded",{})
        if (not isinstance(spec,dict) or spec.get("schema") != 1
                or spec.get("source_sha256") != frame.sha256 or frame.embedded_preview is None
                or spec.get("embedded_sha256") != asset.get("sha256")
                or spec.get("role") != "visible-light"
                or not all(isinstance(spec.get(k),str) and spec[k].strip()
                           for k in ("operator","checked_date","software","version","basis"))):
            raise ValueError("Embedded role confirmation requires matching source and embedded digests, "
                             "visible-light role, reviewer, date, verification basis and software/version")
        frame.visible = frame.embedded_preview
        asset["role"] = "reviewed visible-light image"
        frame.metadata["assets"]["visible"] = {
            "origin":"reviewed embedded layer", "embedded_sha256":asset["sha256"],
            "role_evidence_sha256":hashlib.sha256(evidence).hexdigest(),
            "review":spec, "color_transform":asset["color_transform"]}
        frame.statuses["rgb"] = "VERIFIED_EMBEDDED_VISIBLE"
        return
    raw = _snapshot(path)
    if hashlib.sha256(raw).hexdigest() == frame.sha256:
        raise ValueError("Visible companion is the camera display source")
    frame.visible = _image(raw, ["JPEG","PNG","TIFF"]).convert("RGB")
    frame.metadata["assets"]["visible"] = _asset(raw, origin="user-mapped visible companion",
                                                  filename=Path(path).name)
    frame.statuses["rgb"] = "MAPPED_VISIBLE_COMPANION"


def read_image(path, exiftool=None, companion=None, raw_reference=None, camera_geometry=None):
    """Return all independently available products; ordinary failures stay local to each file."""
    frame = Frame(Path(path))
    try:
        data = _snapshot(path)
        frame.size, frame.sha256 = len(data), hashlib.sha256(data).hexdigest()
    except (OSError, ValueError) as exc:
        frame.statuses.update(display="READ_FAILED", raw="READ_FAILED", conversion="READ_FAILED")
        frame.warnings.append(str(exc))
        return frame
    match = re.search(r"img_(\d{8})_(\d{6})_(\d{3})", frame.path.name, re.I)
    if match:
        try:
            frame.times["filename_time"] = datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S%f").isoformat()
        except ValueError:
            frame.warnings.append("Invalid filename time")
    try:
        _display(frame, data)
    except (OSError, ValueError, SyntaxError, TypeError, struct.error, Image.DecompressionBombError) as exc:
        if frame.display is None:
            frame.statuses["display"] = "DAMAGED_JPEG"
        frame.warnings.append(f"JPEG: {exc}")
    tool = diagnostics(exiftool)
    frame.metadata["exiftool"] = tool
    exe = tool["path"] if tool["status"] == "AVAILABLE" else None
    if exe and data.startswith(b"\xff\xd8"):
        try:
            _exiftool_info(frame, data, exe)
        except (LookupError, OSError, TypeError, ValueError, subprocess.SubprocessError) as exc:
            frame.warnings.append(f"ExifTool metadata: {exc}")
    elif not exe:
        frame.warnings.append("DECODER_MISSING: ExifTool; using bounded JPEG/FFF reader")
    try:
        _extract(frame, data, exe, raw_reference)
    except (OSError, ValueError, TypeError, struct.error) as exc:
        frame.statuses["raw"] = "MALFORMED_OR_UNSUPPORTED_FFF" if data.startswith(b"\xff\xd8") else "DAMAGED_JPEG"
        frame.warnings.append(str(exc))
    if companion is not None:
        try:
            _visible(frame,companion)
        except (OSError, ValueError, TypeError, SyntaxError, Image.DecompressionBombError) as exc:
            frame.warnings.append(f"Visible companion: {exc}")
    if camera_geometry is not None:
        try:
            _confirm_box(frame,camera_geometry)
        except (OSError, ValueError, TypeError, IndexError, KeyError) as exc:
            frame.warnings.append(f"Camera geometry evidence rejected: {exc}")
    if {"r1","r2","b","f","o"} <= frame.calibration.keys():
        frame.statuses["calibration"] = "PLANCK_PRESENT"
    if frame.counts is None:
        frame.statuses["conversion"] = frame.statuses["raw"]
    elif frame.encoding == "unsupported":
        frame.statuses["conversion"] = ("MISSING_CALIBRATION" if not frame.calibration else "UNSUPPORTED_ENCODING")
    else:
        # Cross-check physical inputs and transmissivity without calculating a full image.
        try:
            convert(frame.counts[:1,:1], frame.calibration, frame.settings, encoding=frame.encoding)
            frame.statuses["conversion"] = "READY"
        except (ValueError, ArithmeticError) as exc:
            reason = str(exc).split(":",1)[0]
            frame.statuses["conversion"] = reason if re.fullmatch("[A-Z_]+",reason) else "INVALID_SETTINGS"
            frame.warnings.append(str(exc))
    frame.warnings = list(dict.fromkeys(frame.warnings))
    return frame


def write_demo(directory):
    from .demo import write_demo as generate
    return generate(directory)
