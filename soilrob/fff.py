"""Bounded read-only reader for the FLIR still-image FFF record envelope."""
from __future__ import annotations

import base64
import hashlib
import math
import struct
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class Record:
    kind: int
    subtype: int
    version: int
    index_id: int
    start: int
    data: bytes

    def summary(self):
        return {"type": self.kind, "subtype": self.subtype, "version": self.version,
                "id": self.index_id, "offset": self.start, "length": len(self.data),
                "sha256": hashlib.sha256(self.data).hexdigest()}


def extract_fff(jpeg: bytes):
    """Return joined FFF and chunk count. A missing payload returns (None, 0)."""
    if not jpeg.startswith(b"\xff\xd8"):
        raise ValueError("Invalid JPEG signature")
    chunks = []
    total = None
    pos = 2
    while pos < len(jpeg):
        if jpeg[pos] != 255:
            raise ValueError("Invalid JPEG segment marker")
        while pos < len(jpeg) and jpeg[pos] == 255:
            pos += 1
        if pos == len(jpeg):
            raise ValueError("Truncated JPEG marker")
        marker = jpeg[pos]
        pos += 1
        if marker in (0xDA, 0xD9):
            break
        if marker == 1 or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > len(jpeg):
            raise ValueError("Truncated JPEG segment length")
        length = int.from_bytes(jpeg[pos:pos+2], "big")
        if length < 2 or pos + length > len(jpeg):
            raise ValueError("Truncated or invalid JPEG segment")
        segment = jpeg[pos+2:pos+length]
        pos += length
        if marker == 0xE1 and segment.startswith(b"FLIR\x00"):
            if len(segment) < 8:
                raise ValueError("Truncated FLIR APP1 header")
            seq, last = segment[6:8]
            if seq != len(chunks) or seq > last or (total is not None and last+1 != total):
                raise ValueError("Unverified FLIR APP1 sequence or total")
            total = last + 1
            chunks.append(segment[8:])
    if chunks and total != len(chunks):
        raise ValueError("Missing FLIR APP1 chunks")
    return (b"".join(chunks), len(chunks)) if chunks else (None, 0)


def parse_directory(payload):
    if len(payload) < 64 or payload[:4] != b"FFF\0":
        raise ValueError("Unsupported FLIR signature or truncated FFF header")
    orders = [order for order in ("<", ">") if 100 <= struct.unpack_from(order+"I", payload, 20)[0] < 200]
    if len(orders) != 1:
        raise ValueError("Unsupported FFF version or ambiguous directory byte order")
    order = orders[0]
    version, start, count = struct.unpack_from(order+"III", payload, 20)
    if count > 4096 or start < 64 or start + count*32 > len(payload):
        raise ValueError("Invalid FFF directory bounds")
    ranges = [(0, 64), (start, start+count*32)]
    records = []
    for index in range(count):
        kind, sub, recver, ident, off, size = struct.unpack_from(order+"HHIIII", payload, start+index*32)
        if kind == 0:
            continue
        if size == 0 or off + size > len(payload):
            raise ValueError("Invalid FFF record bounds")
        ranges.append((off, off+size))
        records.append(Record(kind, sub, recver, ident, off, payload[off:off+size]))
    ranges.sort()
    if any(a[1] > b[0] for a, b in zip(ranges, ranges[1:])):
        raise ValueError("Overlapping FFF directory or records")
    creator = payload[4:20].split(b"\0", 1)[0].decode("ascii", "replace")
    return {"version": version, "creator": creator, "directory_order": order}, records


def record_order(data, marker):
    if data[:2] == struct.pack("<H", marker):
        return "<"
    if data[:2] == struct.pack(">H", marker):
        return ">"
    raise ValueError("Unsupported FFF record byte-order marker")


def camera_info(record, frame):
    data = record.data
    order = record_order(data, 2)
    values = {}
    definitions = {
        "emissivity": (0x20, "f"), "distance_m": (0x24, "f"),
        "reflected_k": (0x28, "f"), "atmospheric_k": (0x2c, "f"),
        "window_k": (0x30, "f"), "window_transmission": (0x34, "f"),
        "humidity_stored": (0x3c, "f"), "r1": (0x58, "f"), "b": (0x5c, "f"),
        "f": (0x60, "f"), "alpha1": (0x70, "f"), "alpha2": (0x74, "f"),
        "beta1": (0x78, "f"), "beta2": (0x7c, "f"), "x": (0x80, "f"),
        "range_max_k": (0x90, "f"), "range_min_k": (0x94, "f"),
        "clip_max_k": (0x98, "f"), "clip_min_k": (0x9c, "f"),
        "saturated_max_k": (0xa8, "f"), "saturated_min_k": (0xac, "f"),
        "o": (0x308, "i"), "r2": (0x30c, "f"), "raw_range_min": (0x310, "H"),
        "raw_range_max": (0x312, "H"), "raw_median": (0x338, "H"), "raw_range": (0x33c, "H"),
        "width": (2, "H"), "height": (4, "H"),
    }
    for name, (offset, fmt) in definitions.items():
        if len(data) >= offset + struct.calcsize(fmt):
            value = struct.unpack_from(order+fmt, data, offset)[0]
            if math.isfinite(value):
                values[name] = value
            else:
                frame.warnings.append("Nonfinite FFF field: " + name)
    for name, offset, length in (("model", 212, 32), ("serial", 260, 16), ("firmware", 276, 16)):
        if len(data) >= offset + length:
            values[name] = data[offset:offset+length].split(b"\0", 1)[0].decode("ascii", "replace").strip()
    frame.metadata["camera_info"] = values
    frame.model = values.get("model", frame.model)
    for name in ("r1", "r2", "b", "f", "o", "alpha1", "alpha2", "beta1", "beta2", "x"):
        if name in values:
            frame.calibration[name] = values[name]
    for name in ("emissivity", "distance_m", "window_transmission"):
        if name in values:
            frame.settings[name] = values[name]
    for name in ("reflected", "atmospheric", "window"):
        if name+"_k" in values:
            frame.settings[name+"_c"] = values[name+"_k"] - 273.15
    if "humidity_stored" in values:
        rh = values["humidity_stored"]
        if 0 <= rh <= 1:
            frame.settings["humidity_pct"] = rh * 100
            values["humidity_stored_unit"] = "fraction (FFF convention)"
        elif 2 < rh <= 100:
            frame.settings["humidity_pct"] = rh
            values["humidity_stored_unit"] = "percent (ExifTool FFF convention)"
        else:
            frame.warnings.append("Ambiguous or invalid FFF relative humidity")
    if "window_transmission" in values and 0 < values["window_transmission"] <= 1:
        frame.settings["window_enabled"] = values["window_transmission"] < 1
        values["window_state_source"] = "Effective optical state inferred from recorded transmission"
    if len(data) >= 910:
        epoch, subsecond, zone = struct.unpack_from(order+"IIh", data, 900)
        ms = subsecond & 0xFFFF
        frame.times.update(epoch_seconds=epoch, subsecond_word=subsecond, subseconds_ms=ms,
                           stored_offset_minutes=zone, timezone_source="FFF signed minutes west of UTC")
        if abs(zone) < 1440 and ms < 1000:
            utc = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=epoch, milliseconds=ms)
            frame.times.update(utc_candidate=utc.isoformat(), interpreted_local=utc.astimezone(
                timezone(timedelta(minutes=-zone))).isoformat())
        else:
            frame.warnings.append("Invalid FFF timestamp offset or subsecond")


def measurements(record, frame):
    data = record.data
    # Keep the complete record, including fields of unknown meaning.
    frame.metadata.setdefault("measurement_records", []).append({
        **record.summary(), "base64": base64.b64encode(data).decode("ascii")})
    order = record_order(data, 1)
    pos = 12
    seen_box = any(tool["is_first_box"] for tool in frame.tools)
    while pos < len(data):
        if len(data)-pos < 0x28:
            raise ValueError("Unsupported or truncated camera measurement record")
        length, _, coordlen = struct.unpack_from(order+"HHH", data, pos)
        if length < 0x28 or pos+length > len(data) or coordlen % 2 or 36+coordlen > length:
            raise ValueError("Unverified measurement layout; complete record retained")
        kind_code = struct.unpack_from(order+"H", data, pos+10)[0]
        params = list(struct.unpack_from(order+str(coordlen//2)+"H", data, pos+36))
        label = data[pos+36+coordlen:pos+length].decode("utf-16-le" if order=="<" else "utf-16-be",
                                                        "replace").split("\0", 1)[0]
        kind = {1:"spot", 2:"rectangle"}.get(kind_code, "unknown")
        geom = None
        if kind == "spot" and len(params) == 2:
            geom = {"kind":kind, "x":params[0], "y":params[1]}
        if kind == "rectangle" and len(params) == 4:
            x, y, w, h = params
            geom = {"kind":kind, "x0":x, "y0":y, "x1":x+w, "y1":y+h}
        verified = bool(frame.metadata.get("synthetic") and geom)
        first = kind == "rectangle" and not seen_box
        seen_box |= first
        frame.tools.append({"id":f"Meas{len(frame.tools)+1}", "label":label, "kind":kind,
                            "type_code":kind_code, "params":params, "geometry":geom,
                            "verified":verified, "local_settings_verified":verified,
                            "is_first_box":first, "source":"FFF measurement record"})
        pos += length
