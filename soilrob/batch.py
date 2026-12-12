"""Shared GUI/CLI batch runner. Each image is committed in one directory rename."""
from __future__ import annotations

import csv
import json
import shutil
import uuid
from collections import Counter
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from . import reader, validation
from .export import PRESETS, calculate, process_frame
from .storage import atom, check_output, digest, dump, input_files, lock_run, publish, slug, table, versions

HEADERS = {
    "manifest":["occurrence_id","relative_path","source_sha256","size_bytes","result","output_path"],
    "metadata":["occurrence_id","source_sha256","image_id","model"],
    "image_summary":["occurrence_id","source_sha256","image_id","profile_name","profile_hash","status",
                     "frame_median_c","frame_mean_c","camera_first_box_mean_c"],
    "measurements":["occurrence_id","source_sha256","profile_hash","region_id","region_kind","mean_c"],
    "validation":["occurrence_id","source_sha256","profile_hash","evidence","reason"],
    "issues":["occurrence_id","source_sha256","product","reason","profile_hash"],
}


def now():
    return datetime.now(timezone.utc).isoformat()


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def settings(config):
    cfg = dict(config or {})
    cfg.setdefault("preset","Research data")
    try:
        defaults = PRESETS[cfg["preset"]]
    except KeyError as exc:
        raise ValueError("Unknown export preset") from exc
    cfg["products"] = list(dict.fromkeys(cfg.get("products",defaults)))
    if set(cfg["products"]) - set(PRESETS["Everything available"]):
        raise ValueError("Unknown product in export selection")
    tol = cfg.get("tolerance")
    if tol is not None and (not np.isfinite(tol) or tol < 0 or not cfg.get("justification","").strip()):
        raise ValueError("A tolerance needs a finite nonnegative value and justification")
    if cfg.get("evaluation_frozen") and not str(cfg.get("freeze_note","")).strip():
        raise ValueError("Record freeze_note with the fixed decoder and comparison criteria for the evaluation set")
    return cfg


def read_for_item(path, sha, config):
    companion = config.get("companions",{}).get(str(path))
    kwargs = {"exiftool":config.get("exiftool"),"companion":companion}
    evidence = config.get("raw_references",{}).get(sha)
    if evidence:
        kwargs["raw_reference"] = Path(evidence)
    geometry = config.get("camera_geometry",{}).get(sha)
    if geometry:
        kwargs["camera_geometry"] = Path(geometry)
    return reader.read_image(path,**kwargs)


def campaign_lookup(path):
    if not path:
        return {}
    with Path(path).open(encoding="utf-8-sig",newline="") as stream:
        rows = list(csv.DictReader(stream))
    result = {}
    for row in rows:
        key = (row.get("source_sha256") or "").strip().lower()
        if len(key)!=64 or any(c not in "0123456789abcdef" for c in key) or key in result:
            raise ValueError("Campaign mapping requires one unique full source_sha256 per row")
        result[key] = {k:row.get(k,"") for k in ("campaign","plot","field_point","session","notes")}
    return result


def aux_paths(config):
    return [Path(p).resolve() for p in (config.get("references"), config.get("campaign_mapping"),
            *config.get("raw_references",{}).values(),*config.get("camera_geometry",{}).values(),
            *config.get("companions",{}).values(),*(c["path"] for c in config.get("independent_checks",[]))) if p]


def inventory(selected):
    result = []
    for i, (path, relative) in enumerate(selected,1):
        try:
            sha = digest(path)
            error = None
            size = path.stat().st_size
        except OSError as err:
            sha, size, error = "", None, str(err)
        result.append(dict(id=f"i{i:05d}",source=str(path),relative_path=relative,
                           sha256=sha,size_bytes=size,read_error=error))
    return result


def failed_record(item, cfg, err):
    return {"manifest":{"result":"failed","error":str(err)},"metadata":{},
            "summaries":[{"profile_name":p["name"],"status":"FAILED","error":str(err)}
                         for p in [{"name":"As recorded"},*cfg.get("profiles",[])]
                         if "hashes" not in p or item["sha256"] in p["hashes"]],
            "measurements":[],"checks":[{"reason":str(err),"field_accuracy":"Unassessed"}],
            "issues":[{"product":"inspection","reason":str(err)}]}


def shared_scale(items, cfg, cancel, progress):
    if cfg.get("render",{}).get("mode") != "shared":
        return
    from . import science
    low, high = np.inf, -np.inf
    contributors = []
    for idx, item in enumerate(items):
        if cancel():
            return
        progress(idx,len(items),"Calculating common colour limits")
        path = Path(item["source"])
        try:
            frame = read_for_item(path,item["sha256"],cfg)
            if frame.sha256 != item["sha256"]:
                raise ValueError("Source changed during scale calculation")
            for p in [{"name":"As recorded"},*cfg.get("profiles",[])]:
                if "hashes" in p and item["sha256"] not in p["hashes"]:
                    continue
                try:
                    prof = science.profile(frame.settings,p.get("overrides"),p["name"])
                    t, _ = calculate(frame,prof)
                except (KeyError,ValueError):
                    continue
                good = t[np.isfinite(t)]
                if good.size:
                    low, high = min(low,float(good.min())),max(high,float(good.max()))
                    contributors.append([item["id"],prof["profile_hash"]])
        except (ValueError,OSError):
            continue
    if not contributors:
        low, high = 0.,1.
    elif low == high:
        low, high = low-.5,high+.5
    cfg["render"] = {**cfg["render"],"vmin":low,"vmax":high,"contributors":contributors}


def verify(directory, hashes):
    for name, expected in hashes.items():
        path = (directory/name).resolve(strict=True)
        if not path.is_relative_to(directory) or digest(path) != expected:
            raise ValueError(f"Artifact checksum mismatch: {name}")


def verify_run(directory):
    directory = Path(directory).resolve(strict=True)
    file = directory/"checksums.csv"
    with file.open(encoding="utf-8",newline="") as stream:
        rows = list(csv.DictReader(stream))
    expected = {r["path"]:r["sha256"] for r in rows}
    verify(directory,expected)
    current = {p.relative_to(directory).as_posix() for p in directory.rglob("*")
               if p.is_file() and p!=file}
    if set(expected) != current:
        raise ValueError("Run inventory differs from checksums.csv")
    return len(expected)


def finalize(run, state, records, refs, products):
    rows = {k:[] for k in HEADERS}
    duplicates = Counter(i["sha256"] for i in state["inputs"] if i["sha256"])
    used = set()
    for item in state["inputs"]:
        key, sha = item["id"],item["sha256"]
        ids = {"occurrence_id":key,"source_sha256":sha}
        completed = records.get(key)
        entry = {"relative_path":item["relative_path"],"size_bytes":item["size_bytes"],
                 "duplicate_group":sha if duplicates[sha]>1 else "",
                 "duplicate_count":duplicates[sha],**ids}
        if completed:
            folder, data = completed
            entry.update(result="inspected",output_path=folder)
            entry.update(data["manifest"])
            if data["manifest"].get("state_display") in {"DAMAGED_JPEG","READ_FAILED"} and not data["manifest"].get("thermal_width"):
                entry["result"]="failed"
            elif entry["result"]!="failed" and any(v.get("product")!="inspection" for v in data["issues"]):
                entry["result"]="partial"
            if refs and refs.match(sha):
                used.add(sha)
            rows["metadata"].append({**ids,**data["metadata"]})
            for target,source in (("validation","checks"),("issues","issues"),
                    ("measurements","measurements"),("image_summary","summaries")):
                for r in data[source]:
                    result = {**ids,**r}
                    if r.get("comparison_directory"):
                        result["comparison_run_path"] = folder+"/"+r["comparison_directory"]
                    rows[target].append(result)
        else:
            entry.update(result="pending",output_path="")
            rows["image_summary"].append({**ids,"profile_name":"As recorded","status":"Pending"})
        rows["manifest"].append(entry)
    if refs:
        for ref in refs.unused(used):
            rows["validation"].append({"source_sha256":ref["image_sha256"],"image_id":ref.get("image_id"),
                       "obs_id":ref.get("obs_id"),"reference_filename":ref.get("filename"),
                       "pilot_order":ref.get("pilot_order"), "overlay_tilde_seen":ref.get("overlay_tilde_seen"),
                       "group":"diagnostic" if ref.get("pilot_order","").isdecimal() and
                               1<=int(ref["pilot_order"])<=10 else "evaluation",
                       "reason":"UNUSED_REFERENCE","field_accuracy":"Unassessed"})
        for issue in refs.issues:
            rows["issues"].append({"product":"reference lookup","reason":issue})
    for key, data in rows.items():
        atom(run/(key+".csv"),lambda p:table(p,data,HEADERS[key]))
    atom(run/"validation.html",lambda p:p.write_text(validation.report_html(rows["validation"]),
                                                      encoding="utf-8"))
    if "excel" in products:
        atom(run/"image_summary_excel.csv",lambda p:table(p,rows["image_summary"],HEADERS["image_summary"],
                                                          delimiter=";",encoding="utf-8-sig"))
    state["counts"] = {"selected_occurrences":len(rows["manifest"]),"processed_occurrences":len(records),
         "display_images_decoded":sum(bool(r.get("display_width")) for r in rows["manifest"]),
         **{k:sum(bool(r.get(k)) for r in rows["manifest"]) for k in (
             "embedded_payload_available","confirmed_visible_available","thermal_payload_available","container_grid_decoded")},
         "failed_occurrences":sum(r["result"]=="failed" for r in rows["manifest"]),
         "partial_occurrences":sum(r["result"]=="partial" for r in rows["manifest"]),
         "verified_count_planes": sum(bool(r.get("raw_grid_decoded")) for r in rows["validation"]
                                      if r.get("profile_name")=="As recorded"),
         "temperature_results":sum(r.get("status") in ("Provisional","Checked against supplied grid")
                                   for r in rows["image_summary"]),
         "temperature_grids_within_declared_tolerance":sum(r.get("status")=="Checked against supplied grid"
                                                          for r in rows["image_summary"]),
         "pilot_reference_hashes_matched":len(used),"field_accuracy":"Unassessed"}
    # Persist a digest for generated root summaries to detect changes on resume.
    state["tables"] = {p.name:digest(p) for p in run.iterdir() if p.is_file()
                      and p.name not in {"run.json",".soilrob-run","checksums.csv"}}
    save_state(run,state)
    hashes = [{"path":p.relative_to(run).as_posix(),"sha256":digest(p)}
              for p in sorted(run.rglob("*")) if p.is_file() and p!=run/"checksums.csv"]
    atom(run/"checksums.csv",lambda p:table(p,hashes,["path","sha256"]))


def save_state(run,state):
    atom(run/"run.json",lambda p:dump(p,state))


def new_run(parent):
    directory = parent / (datetime.now().astimezone().strftime("%Y%m%d_%H%M%S")+"_"+uuid.uuid4().hex)
    directory.mkdir(parents=True,exist_ok=False)
    (directory/".soilrob-run").write_bytes(b"SoilRob Thermal Workbench 1\n")
    return directory


def recover_uncommitted(run, state, locks):
    """Keep unknown crash remnants untouched. Carry only verified commits into a fresh run."""
    hashes = {p:h for record in state["completed"].values() for p,h in record["hashes"].items()}
    expected = {*hashes,*state.get("tables",{}),"run.json","checksums.csv",".soilrob-run"}
    extra = [p for p in run.rglob("*") if p.is_file() and p.relative_to(run).as_posix() not in expected]
    if not extra:
        return run
    verify(run,hashes)
    fresh = new_run(run.parent)
    locks.enter_context(lock_run(fresh))
    for name in hashes:
        target = fresh/name
        target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(run/name,target)
    verify(fresh,hashes)
    state.update(run_id=fresh.name,created_utc=now(),recovered_from=run.name,tables={},
                 recovery_note="Verified image transactions copied; uncommitted files retained in original run")
    return fresh


def run_batch(inputs, output, config=None, *, cancel=None, progress=None, resume=None):
    cancel = cancel or (lambda:False)
    progress = progress or (lambda *_:None)
    cfg = settings(config)
    inputs = [inputs] if isinstance(inputs, (str,Path)) else list(inputs)
    selection = [str(Path(p).resolve()) for p in inputs]
    selected, dirs = input_files(selection,cfg.get("recursive",False))
    roots = sorted((Path(p).resolve() for p in cfg.get("input_roots",[])),
                   key=lambda r:len(r.parts), reverse=True)
    if roots:
        selected = [(p,next((p.relative_to(r).as_posix() for r in roots if p.is_relative_to(r)),rel))
                    for p,rel in selected]
    extras = aux_paths(cfg)
    parent = check_output(output,selected,[*dirs,*cfg.get("input_roots",[])])
    if parent in extras:
        raise ValueError("Output directory overlaps auxiliary input")
    progress(0,len(selected),"Hashing selected inputs")
    items = inventory(selected)
    deps = {str(p):digest(p) for p in extras}
    stamp = versions(cfg.get("exiftool"))
    refs = validation.ReferenceTable.load(cfg["references"]) if cfg.get("references") else None
    campaign = campaign_lookup(cfg.get("campaign_mapping"))
    group = cfg.get("subset","all")
    if group not in ("all","diagnostic","evaluation"):
        raise ValueError("Unknown subset")
    if group!="all":
        if not refs:
            raise ValueError("Selecting a pilot subset requires the reference CSV")
        def member(i):
            row = refs.match(i["sha256"])
            diagnostic = row and str(row.get("pilot_order","")).strip() in {
                str(n).zfill(2) for n in range(1,11)}
            return row and ((group=="diagnostic") == bool(diagnostic))
        items = [i for i in items if member(i)]
        if group=="diagnostic":
            items.sort(key=lambda i:int(refs.match(i["sha256"])["pilot_order"]))
    if not items:
        raise ValueError("No matching input files in this subset")
    if resume:
        run = Path(resume).resolve(strict=True)
        if run.parent != parent or not (run/".soilrob-run").is_file() or run.is_symlink():
            raise ValueError("Resume requires an existing workbench run in the selected output directory")
    else:
        run = new_run(parent)
    with ExitStack() as locks:
        locks.enter_context(lock_run(run))
        if resume:
            state = load_json(run/"run.json")
            if state["status"] not in ("cancelled","running","interrupted"):
                raise ValueError("Only interrupted or cancelled runs can be resumed")
            if any(state[k] != v for k,v in (("inputs",items),("config",cfg),
                                              ("versions",stamp),("auxiliary_sha256",deps))):
                raise ValueError("Source hash, configuration, auxiliary data or software version changed")
            verify(run,state.get("tables",{}))
            if state["status"]=="cancelled":
                verify_run(run)
            else:
                run = recover_uncommitted(run,state,locks)
        else:
            state = {"format":"soilrob-run/1","run_id":run.name,"created_utc":now(),"status":"running",
                     "inputs":items,"selection":selection,"config":cfg,"versions":stamp,"auxiliary_sha256":deps,
                     "completed":{},"tables":{}}
        work_cfg = dict(cfg)
        records = {}
        # Verify every completed transaction before resuming further work.
        for key, checkpoint in state["completed"].items():
            verify(run, checkpoint["hashes"])
            name = checkpoint["directory"]
            records[key]=(name,load_json(run/name/"record.json"))
        state["status"]="running"
        save_state(run,state)
        try:
            shared_scale(items,work_cfg,cancel,progress)
            for i, item in enumerate(items):
                if cancel():
                    break
                key, path = item["id"], Path(item["source"])
                if key in records:
                    continue
                progress(i,len(items),path.name)
                folder = key+"_"+slug(path.stem)+"_"+(item["sha256"][:16] or "unreadable")
                with TemporaryDirectory(prefix=".work-",dir=run) as staging:
                    stage = Path(staging)/"image"
                    stage.mkdir()
                    try:
                        if item["read_error"]:
                            raise OSError(item["read_error"])
                        frame = read_for_item(path,item["sha256"],work_cfg)
                        if frame.sha256 != item["sha256"] or digest(path)!=item["sha256"]:
                            raise ValueError("Source changed during extraction")
                        rec = process_frame(stage,frame,item,work_cfg,
                            refs.match(item["sha256"]) if refs else None,
                            campaign.get(item["sha256"],{}),set(cfg["products"]))
                        if refs is not None:
                            match = refs.match_reason(frame.sha256,path.name)
                            rec["manifest"]["reference_match"] = match
                            for check in rec["checks"]:
                                if check.get("group") == "independent":
                                    continue
                                check["reference_csv_sha256"] = refs.file_sha256
                                if check.get("reason") == "NO_REFERENCE":
                                    check["reason"] = match
                        if frame.display is None and frame.counts is None:
                            rec["manifest"]["result"]="failed"
                    except Exception as exc:
                        # Keep a complete failure record separate from partially written artifacts.
                        stage = Path(staging)/"failure"
                        stage.mkdir()
                        rec = failed_record(item,cfg,exc)
                    dump(stage/"record.json",rec)
                    if (run/folder).exists():
                        raise ValueError(f"Uncommitted destination exists: {folder}")
                    publish(stage,run/folder)
                hashes = {p.relative_to(run).as_posix():digest(p) for p in (run/folder).rglob("*") if p.is_file()}
                state["completed"][key]={"directory":folder,"hashes":hashes}
                records[key]=(folder,rec)
                save_state(run,state)
                progress(i+1,len(items),path.name)
            state["status"]="completed" if len(records)==len(items) else "cancelled"
            if state["status"]=="completed" and any(r["manifest"].get("result")=="failed"
                                                    for _,r in records.values()):
                state["status"]="completed_with_failures"
            if {str(p):digest(p) for p in extras} != deps:
                raise ValueError("Auxiliary input changed during processing")
            state["finished_utc"]=now()
            finalize(run,state,records,refs,set(cfg["products"]))
        except BaseException:
            state["status"]="interrupted"
            save_state(run,state)
            raise
    return run
