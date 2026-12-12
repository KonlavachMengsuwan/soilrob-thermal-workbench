"""Replay a desktop reference comparison against the freshly calculated batch grid."""
from pathlib import Path

from . import science, validation
from .storage import digest


def replay(checks, frame, profile, grid, parent, row_ids):
    records = []
    matches = [c for c in checks if c.get("source_sha256")==frame.sha256 and
               c.get("profile_hash")==profile["profile_hash"]]
    for ctx in matches:
        path = Path(ctx["path"])
        provenance = {**row_ids,"reference_file":path.name,"reference_sha256":ctx.get("reference_sha256"),
                      "tolerance_c":ctx.get("tolerance_c"),"method_version":science.METHOD_VERSION,
                      "group":"independent","reference_kind":ctx.get("kind"),"field_accuracy":"Unassessed"}
        try:
            if (grid is None or digest(path)!=ctx["reference_sha256"] or
                    validation.grid_digest(grid)!=ctx["computed_grid_sha256"] or
                    ctx["reader_version"]!=frame.metadata["reader_version"] or
                    ctx["method_version"]!=science.METHOD_VERSION or
                    ctx["geometry_hash"]!=science.digest_json(frame.tools)):
                raise ValueError("Reference, computed grid, decoder, method or geometry changed")
            options = {"tolerance":ctx.get("tolerance_c"),"justification":ctx.get("justification","")}
            if ctx["kind"]=="grid":
                if (ctx.get("source_sha256_in_reference")!=frame.sha256 or
                    ctx.get("equivalent_settings_and_native_orientation_confirmed") is not True or
                    not all(ctx.get(k) for k in ("software","software_version","settings"))):
                    raise ValueError("Grid reference provenance, settings or orientation unconfirmed")
                reference=validation.read_grid(path,**ctx["options"])
                result=validation.grid_check(grid,reference,extent=ctx.get("extent"),**options)
                if digest(path)!=ctx["reference_sha256"]:
                    raise ValueError("Reference changed during comparison")
                saved=validation.write_grid_bundle(parent,grid,reference,result,ctx)
                rows=[{k:v for k,v in result.items() if k!="residual"}]
            elif ctx["kind"]=="worksheet":
                rows=validation.worksheet_checks(path,grid,frame.sha256,profile["profile_hash"],**options)
                if digest(path)!=ctx["reference_sha256"]:
                    raise ValueError("Reference changed during comparison")
                saved=validation.write_worksheet_bundle(parent,rows,ctx)
            else:
                raise ValueError("Unsupported reference type")
            for row in rows:
                records.append({**row,**provenance,"comparison_directory":saved.relative_to(parent.parent.parent).as_posix()})
        except (ValueError,TypeError,KeyError,OSError) as exc:
            records.append({**provenance,"evidence":"Computed, unchecked","paired_count":0,
                            "reason":"CHECK_INVALIDATED: "+str(exc),"agreement":"not comparable"})
    return records
