"""Windows desktop launcher and shared command-line interface."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

from . import __version__, batch, reader, science, validation
from .storage import check_output, digest, input_files, plain, versions


def show(value):
    print(json.dumps(plain(value), ensure_ascii=False, indent=2, allow_nan=False))


def parser():
    cli = argparse.ArgumentParser(prog="soilrob",description="SoilRob Thermal Workbench • local AX8 preprocessing")
    cli.add_argument("--version",action="version",version=__version__)
    sub = cli.add_subparsers(dest="command")
    sub.add_parser("gui").add_argument("inputs",nargs="*")
    sub.add_parser("diagnostics").add_argument("--exiftool")
    sub.add_parser("demo",help="Generate labelled offline JPEG fixtures").add_argument("directory")
    source = sub.add_parser("scan",help="Read-only JPEG intake; print JSON")
    source.add_argument("inputs",nargs="+")
    source.add_argument("--recursive",action="store_true")
    source.add_argument("--exiftool")
    source.add_argument("--references",help="Optional first-box CSV")
    ref = sub.add_parser("references",help="Audit the optional lookup without camera files")
    ref.add_argument("csv")
    for action in ("process","validate"):
        p = sub.add_parser(action,help="Create a unique run using the shared processing core")
        p.add_argument("inputs",nargs="+")
        p.add_argument("--output","-o",required=True)
        p.add_argument("--config",help="UTF-8 JSON batch configuration")
        p.add_argument("--recursive",action="store_true",default=None)
        p.add_argument("--references",required=action=="validate")
        p.add_argument("--subset",choices=["all","diagnostic","evaluation"])
        p.add_argument("--freeze-note",help="Document the locked decoder and comparison criteria for evaluation")
        p.add_argument("--exiftool")
        p.add_argument("--preset",choices=list(batch.PRESETS))
        p.add_argument("--tolerance",type=float)
        p.add_argument("--justification")
        p.add_argument("--mapping",dest="campaign_mapping",help="Digest-keyed campaign CSV")
    sub.add_parser("verify",help="Verify all run artifacts").add_argument("run_directory")
    sub.add_parser("resume",help="Verify and continue an interrupted run").add_argument("run_directory")
    sub.add_parser("worksheet-template").add_argument("new_csv")
    for action in ("grid-check","worksheet-check"):
        p=sub.add_parser(action,help="Compare a verified workbench export with an independent reference")
        p.add_argument("computed_npy")
        p.add_argument("reference_csv")
        p.add_argument("--output","-o",required=True)
        p.add_argument("--tolerance",type=float)
        p.add_argument("--justification",default="")
        if action=="grid-check":
            p.add_argument("--context",required=True,help="Document reference source digest, profile, software, version, settings and orientation")
            p.add_argument("--delimiter",choices=[",",";"],default=",")
            p.add_argument("--decimal",choices=[".",","],default=".")
            p.add_argument("--unit",choices=["C","K","F"],required=True)
            p.add_argument("--skip-rows",type=int,default=0)
            p.add_argument("--skip-columns",type=int,default=0)
            p.add_argument("--extent",type=int,nargs=4,metavar=("X0","Y0","X1","Y1"))
    return cli


def check_external(args):
    p = Path(args.computed_npy).resolve(strict=True)
    run = next((d for d in p.parents if (d/".soilrob-run").is_file()),None)
    if run is None or p.name != "temperature_c.npy":
        raise ValueError("Select temperature_c.npy from a checksummed run")
    batch.verify_run(run)
    meta = batch.load_json(p.parent/"grid_sidecar.json")
    t = np.load(p,allow_pickle=False)
    if list(t.shape)!=meta["shape_rows_columns"] or t.dtype!=np.float64:
        raise ValueError("Grid dtype or shape differs from its sidecar")
    ref = Path(args.reference_csv).resolve(strict=True)
    out = check_output(args.output,[(ref,ref.name)],[])
    origin = {**meta,"computed_file_sha256":digest(p),"reference_file_sha256":digest(ref)}
    if args.command=="worksheet-check":
        rows=validation.worksheet_checks(ref,t,meta["source_sha256"],meta["profile_hash"],
                                       tolerance=args.tolerance,justification=args.justification)
        if digest(ref)!=origin["reference_file_sha256"]:
            raise ValueError("Reference changed during comparison")
        return validation.write_worksheet_bundle(out,rows,origin)
    context = batch.load_json(args.context)
    for k in ("source_sha256","profile_hash"):
        if context.get(k)!=meta[k]:
            raise ValueError(f"Reference context does not match {k}")
    if context.get("settings_equivalent") is not True:
        raise ValueError("Reference settings equivalence must be confirmed")
    for k in ("software","software_version","settings","orientation"):
        if not context.get(k):
            raise ValueError(f"Missing reference context: {k}")
    r=validation.read_grid(ref,args.delimiter,args.decimal,args.skip_rows,args.skip_columns,args.unit)
    result=validation.grid_check(t,r,extent=args.extent,orientation=context["orientation"],
                                 tolerance=args.tolerance,justification=args.justification)
    if digest(ref)!=origin["reference_file_sha256"]:
        raise ValueError("Reference changed during comparison")
    return validation.write_grid_bundle(out,t,r,result,{**origin,"reference_context":context,
        "import":{"delimiter":args.delimiter,"decimal":args.decimal,"skip_rows":args.skip_rows,
                  "skip_columns":args.skip_columns,"unit":args.unit}})


def main(argv=None):
    args = parser().parse_args(argv)
    cmd = args.command
    if cmd in (None,"gui"):
        from .gui import main as gui_main
        return gui_main(getattr(args,"inputs",[]))
    if cmd=="diagnostics":
        show(versions(args.exiftool))
    elif cmd=="demo":
        show(reader.write_demo(args.directory))
    elif cmd=="references":
        refs = validation.ReferenceTable.load(args.csv)
        flagged = [r for r in refs.rows if r.get("overlay_tilde_seen","").casefold()=="yes"]
        diagnostic = sorted([r for r in refs.rows if r.get("pilot_order","").isdecimal()
                             and 1<=int(r["pilot_order"])<=10],key=lambda r:int(r["pilot_order"]))
        show({"file_sha256":refs.file_sha256,"rows":len(refs.rows),"unique_hashes":len(refs.by_hash),
              "diagnostic":len(diagnostic),"evaluation":len(refs.rows)-len(diagnostic),
              "tilde_flags":len(flagged),"workbook_corrections":sum(
                  r.get("workbook_mean_c")!=r.get("reference_mean_c") for r in refs.rows),
              "issues":refs.issues,"first_diagnostic":diagnostic[0] if diagnostic else None,
              "paired_originals":0,"field_accuracy":"Unassessed"})
    elif cmd=="scan":
        selected,_=input_files(args.inputs,args.recursive)
        refs = validation.ReferenceTable.load(args.references) if args.references else None
        inventory = []
        for path,relative in selected:
            f=reader.read_image(path,exiftool=args.exiftool)
            shape=f.counts.shape if f.counts is not None else (f.candidate_counts.shape if f.candidate_counts is not None else None)
            inventory.append({"relative_path":relative,"source_sha256":f.sha256,"size":f.size,"model":f.model,
                  "native_rows_columns":shape,"statuses":f.statuses,"times":f.times,"warnings":f.warnings,
                  "tools":f.tools,"match":refs.match_reason(f.sha256,path.name) if refs else "No lookup"})
        show(inventory)
    elif cmd in ("process","validate"):
        cfg = batch.load_json(args.config) if args.config else {}
        for k in ("recursive","references","subset","freeze_note","exiftool","preset","tolerance",
                  "justification","campaign_mapping"):
            if getattr(args,k,None) is not None:
                cfg[k]=getattr(args,k)
        if args.freeze_note:
            cfg["evaluation_frozen"]=True
        if cmd=="validate":
            cfg.setdefault("subset","diagnostic")
        run = batch.run_batch(args.inputs,args.output,cfg,progress=progress)
        print(run)
        return 2 if batch.load_json(run/"run.json")["status"]=="completed_with_failures" else 0
    elif cmd=="verify":
        print(f"Verified {batch.verify_run(args.run_directory)} artifacts")
    elif cmd=="resume":
        run=Path(args.run_directory).resolve(strict=True)
        state=batch.load_json(run/"run.json")
        print(batch.run_batch(state["selection"],run.parent,state["config"],resume=run,progress=progress))
    elif cmd=="worksheet-template":
        validation.write_worksheet_template(args.new_csv)
    else:
        print(check_external(args))
    return 0


def progress(done,total,message):
    print(f"[{done}/{total}] {message}",file=sys.stderr,flush=True)


if __name__=="__main__":
    try:
        for stream in (sys.stdout,sys.stderr):
            if stream is not None and not stream.isatty() and hasattr(stream,"reconfigure"):
                stream.reconfigure(encoding="utf-8")
        raise SystemExit(main())
    except (OSError,ValueError,KeyError) as err:
        print(f"SoilRob: {err}",file=sys.stderr)
        raise SystemExit(1)
