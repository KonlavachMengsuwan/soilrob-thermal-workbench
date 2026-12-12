"""Input selection, reproducibility stamps and transactional run files."""
from __future__ import annotations

import csv
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

import numpy as np


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def plain(value):
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [plain(v) for v in value]
    if isinstance(value, np.generic):
        return plain(value.item())
    if isinstance(value, float) and not np.isfinite(value):
        return None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return {"length_bytes": len(value), "sha256": hashlib.sha256(value).hexdigest()}
    return value


def dump(path, obj):
    Path(path).write_text(json.dumps(plain(obj), ensure_ascii=False, indent=2, allow_nan=False),
                          encoding="utf-8")


def atom(path, write):
    path = Path(path)
    tmp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    try:
        write(tmp)
        publish(tmp, path, replace=True)
    finally:
        tmp.unlink(missing_ok=True)


def publish(source, destination, replace=False):
    move = os.replace if replace else os.rename
    for delay in (.05, .1, .2, .4, .8, None):
        try:
            move(source, destination)
            return
        except PermissionError as err:
            if delay is None or getattr(err, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)


def cell(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(plain(value), ensure_ascii=False, allow_nan=False, separators=(",",":"))
    return plain(value)


def table(path, rows, fields=(), **options):
    keys = list(dict.fromkeys([*fields, *(k for row in rows for k in row)]))
    with Path(path).open("w", newline="", encoding=options.pop("encoding","utf-8")) as stream:
        writer = csv.DictWriter(stream, fieldnames=keys, **options)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: cell(v) for k,v in row.items()})


def slug(name, length=34):
    return re.sub(r"[^a-zA-Z0-9_-]+", "_", str(name)).strip("_")[:length] or "image"


def versions(exiftool=None):
    from . import __version__
    from .reader import diagnostics
    packages = ("numpy","Pillow","tifffile","matplotlib","PySide6","shiboken6")
    files = sorted(Path(__file__).parent.glob("*.py"))
    code = hashlib.sha256("".join(p.name + digest(p) for p in files).encode()).hexdigest()
    backend = diagnostics(exiftool)
    if backend["status"] == "AVAILABLE":
        backend["executable_sha256"] = digest(backend["path"])
    return {"app":__version__, "code_sha256":code, "python":sys.version.split()[0],
            "platform":platform.platform(), "exiftool":backend,
            **{p:importlib.metadata.version(p) for p in packages}}


def generated(path):
    return any((d / ".soilrob-run").is_file() for d in (path, *path.parents) if d.is_dir())


def input_files(inputs, recursive=False):
    if isinstance(inputs, (str, Path)):
        inputs = [inputs]
    selected = []
    directories = []
    for item in inputs:
        path = Path(item).expanduser().resolve(strict=True)
        if generated(path):
            raise ValueError(f"Select original inputs outside a generated run: {path.name}")
        if path.is_dir():
            directories.append(path)
            for root, dirs, names in os.walk(path, followlinks=False):
                root = Path(root)
                dirs[:] = sorted(d for d in dirs if recursive and not (root/d).is_symlink()
                                 and not os.path.isjunction(root/d) and not (root/d/".soilrob-run").exists())
                for name in sorted(names):
                    source = root / name
                    if source.suffix.lower() in {".jpg",".jpeg"} and not source.is_symlink():
                        selected.append((source, source.relative_to(path).as_posix()))
        elif path.suffix.lower() in {".jpg",".jpeg"}:
            selected.append((path, path.name))
        else:
            raise ValueError(f"Select a JPEG file or directory: {path.name}")
    if not selected:
        raise ValueError("No JPEG files in the selected input")
    return selected, directories


def check_output(output, selected, directories, extras=()):
    output = Path(output).expanduser().resolve()
    if generated(output):
        raise ValueError("Select an output parent outside existing run folders")
    for folder in directories:
        if output.is_relative_to(Path(folder).resolve()):
            raise ValueError("Choose an output directory outside every selected input folder")
    for path in [*(p for p, _ in selected), *extras]:
        path = Path(path).resolve()
        if output == path or output == path.parent:
            raise ValueError("Choose separate input and output directories")
    return output


@contextmanager
def lock_run(directory):
    lock = (Path(directory) / ".soilrob-run").open("r+b")
    try:
        if os.name == "nt":
            import msvcrt
            # Lock beyond EOF so this process can still hash the marker's contents.
            lock.seek(1 << 30)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as err:
        lock.close()
        raise ValueError("Another process has this run open") from err
    try:
        yield
    finally:
        lock.close()
