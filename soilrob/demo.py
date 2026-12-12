"""Reproducible, clearly labelled synthetic FFF/JPEG fixture generator."""
from __future__ import annotations

import io
import struct
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def demo_counts():
    y,x = np.indices((60,80), dtype=np.int32)
    return (14300 + 4*x + 7*y + (x*y)%97 + 1300*((x>44)&(y<25))).astype(np.uint16)


def _encoded(image, fmt, **options):
    buffer = io.BytesIO()
    image.save(buffer, fmt, **options)
    return buffer.getvalue()


def _camera():
    data = bytearray(1024)
    struct.pack_into("<HHH", data, 0, 2, 80, 60)
    for offset, value in {
        32:0.94,36:1.75,40:290.15,44:294.15,48:291.15,52:1,60:0.48,
        88:15000,92:1400,96:1,112:0.0065,116:0.0126,120:-0.0022,124:-0.0066,128:1.9,
        144:423.15,148:253.15,780:0.014,
    }.items():
        struct.pack_into("<f", data, offset, value)
    struct.pack_into("<i",data,776,-6200)
    data[212:225] = b"SYNTHETIC AX8"
    data[260:270] = b"DEMO-00001"
    data[276:280] = b"DEMO"
    struct.pack_into("<IIh",data,900,1700000000,123,0)
    return bytes(data)


def _measurement(kind, params, label):
    tail = struct.pack("<"+"H"*len(params), *params) + (label+"\0").encode("utf-16-le")
    entry = bytearray(36)
    struct.pack_into("<H",entry,0,len(entry)+len(tail))
    struct.pack_into("<H",entry,4,len(params)*2)
    struct.pack_into("<H",entry,10,kind)
    return bytes(entry) + tail


def make_fixture(container="png", calibration=True, embedded=True, split=True):
    """Construct camera-like test bytes, including independent tool geometry."""
    counts = demo_counts()
    levels = (counts.astype(np.float64)-counts.min()) * (255/float(np.ptp(counts)))
    display = Image.fromarray(levels.astype(np.uint8))
    display = display.convert("RGB").resize((640,480), Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(display)
    draw.rectangle((0,0,500,35), fill="black")
    draw.text((10,10), "SYNTHETIC | SoilRob 80 x 60 demonstration", fill="white")
    draw.rectangle((7*8,9*8,24*8-1,18*8-1), outline="yellow", width=2)
    presentation = _encoded(display, "JPEG", quality=86)
    header = bytearray(32)
    struct.pack_into("<HHH",header,0,2,80,60)
    if container == "png":
        raw = _encoded(Image.fromarray(counts.byteswap()), "PNG")
        subtype = 3
    elif container == "words":
        raw = counts.astype("<u2").tobytes()
        subtype = 1
    else:
        raise ValueError("Synthetic container must be png or words")
    records = [(1, subtype, 101, header+raw)]
    if calibration:
        records.append((32,1,115,_camera()))
    tools = struct.pack("<H",1) + bytes(10) + _measurement(2,[7,9,17,9],"Box 1")
    tools += _measurement(1,[68,11],"Spot 1")
    records.append((33,1,261,tools))
    if embedded:
        emb = bytearray(32)
        struct.pack_into("<HHH",emb,0,3,120,90)
        # A three-channel YCbCr PNG with a deliberately unknown optical role.
        image = Image.new("RGB",(120,90),(102,140,170))
        ImageDraw.Draw(image).text((2,6),"Demo preview",fill=(218,128,128))
        records.append((14,5,100,emb+_encoded(image,"PNG")))
    content = bytearray(64+32*len(records))
    content[:4] = b"FFF\0"
    content[4:16] = b"SOILROB DEMO"
    struct.pack_into(">III",content,20,100,64,len(records))
    for idx, (kind, subtype, version, record) in enumerate(records):
        struct.pack_into(">HHIIII",content,64+idx*32,kind,subtype,version,idx+1,len(content),len(record))
        content.extend(record)
    parts = [content[:len(content)//2],content[len(content)//2:]] if split else [content]
    segments = []
    for i, part in enumerate(parts):
        payload = b"FLIR\0\x01" + bytes([i,len(parts)-1]) + part
        segments.append(b"\xff\xe1"+struct.pack(">H",len(payload)+2)+payload)
    return presentation[:2] + b"".join(segments) + presentation[2:]


def write_demo(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    files = {"01 Synthetic AX8 PNG.jpg":make_fixture("png"),
             "02 Synthetic AX8 words.jpeg":make_fixture("words")}
    preview = Image.new("RGB",(256,96),(55,68,85))
    ImageDraw.Draw(preview).text((12,36),"SYNTHETIC | Display only",fill="white")
    files["03 Synthetic display only.jpg"] = _encoded(preview,"JPEG")
    paths = [directory/name for name in files]
    if any(p.exists() for p in paths):
        raise FileExistsError("Demo names already exist. Choose a new demo folder.")
    for path in paths:
        with path.open("xb") as stream:
            stream.write(files[path.name])
    return paths
