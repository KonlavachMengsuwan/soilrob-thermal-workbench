"""One image transaction. Every path below root is new and private to this occurrence."""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import tifffile
from PIL import Image

from . import recheck, render, science, validation
from .storage import atom, digest, dump, plain, publish, slug, table

ID_FIELDS = ("image_id", "obs_id", "point_id", "session_id")
SOURCE_PRODUCTS = ("metadata","metadata_long","display","embedded","visible","raw_payload","counts")
TEMP_PRODUCTS = ("grid_csv","grid_tif","grid_npy","mask","thermal","figure","pdf")
PRESETS = {
    "Inspect only": ["metadata"],
    "Research data": ["metadata","display","embedded","visible","raw_payload","counts",
                      "grid_csv","grid_tif","grid_npy","mask"],
    "Figures": ["display","visible","thermal","figure","pdf"],
    "Everything available": [*SOURCE_PRODUCTS,*TEMP_PRODUCTS,"pixels","excel"]
}


def calculate(frame, profile):
    if frame.counts is None or getattr(frame, "encoding", None) != "flir-planck-signal":
        raise ValueError(frame.statuses.get("conversion", "UNSUPPORTED_ENCODING"))
    return science.convert(frame.counts, frame.calibration, profile["effective"],
                           encoding=frame.encoding)


def reason(err):
    return str(err) or type(err).__name__


def skip(record, product, why, profile_hash=""):
    record["issues"].append({"product":product,"reason":why,"profile_hash":profile_hash})


def write_source(root, f, products, record):
    assets = {}
    def asset(key, data, ext, why):
        if key not in products:
            return
        if data is None:
            skip(record, key, why)
            return
        ext = ext.lower().strip(".")
        if ext not in {"png","tif","tiff","jpg","jpeg","bin","raw","bmp","dat"}:
            ext = "bin"
        path = root / (key + "." + ext)
        path.write_bytes(data)
        assets[key] = {"path":path.name,"sha256":digest(path),"size":len(data)}
    asset("embedded",f.embedded,f.embedded_ext,f.statuses["rgb"])
    asset("raw_payload",f.raw_payload,f.raw_ext,f.statuses["raw"])
    if "raw_payload" in products and getattr(f,"raw_original",None) is not None:
        (root/"raw_original.bin").write_bytes(f.raw_original)
        assets["original_words"] = {"path":"raw_original.bin","sha256":digest(root/"raw_original.bin")}
    for key, image, status, filename in [
        ("display",f.display,"display","display.png"), ("visible",f.visible,"rgb","visible_rgb.png")
    ]:
        if key in products:
            if image is None:
                skip(record, key, f.statuses[status])
            else:
                image.save(root / filename)
                assets[key] = {"path":filename,"sha256":digest(root / filename)}
    if "counts" in products:
        if f.counts is not None:
            tifffile.imwrite(root/"raw_counts.tif", f.counts, photometric="minisblack", metadata=None)
            assets["verified_counts"] = {"path":"raw_counts.tif","sha256":digest(root/"raw_counts.tif")}
        else:
            skip(record, "raw_counts.tif", f.statuses["raw"])
            if f.candidate_counts is not None:
                values = f.candidate_counts
                for name, a in (("container_words",values), ("swapped_words",values.byteswap())):
                    path = root / ("candidate_" + name + ".tif")
                    tifffile.imwrite(path, a, photometric="minisblack", metadata=None)
                    assets[name] = {"path":path.name,"sha256":digest(path),"status":"BYTE_ORDER_UNRESOLVED"}
    if "metadata" in products:
        dump(root/"metadata.json", {"metadata":f.metadata, "source_sha256":f.sha256,
             "orientation":f.orientation,"camera_tools":f.tools, "time_candidates":f.times,
             "settings":f.settings, "calibration":f.calibration,"statuses":f.statuses,
             "warnings":f.warnings,"exported_assets":assets})
        dump(root/"exif.json", f.exif)
    if "metadata_long" in products:
        rows = []
        for view in ("numeric","formatted"):
            for name,value in f.metadata.get(view, {}).items():
                group, _, tag = name.rpartition(":")
                rows.append(dict(view=view,group=group,tag=tag,value=value,unit="see formatted value or tag definition"))
        table(root/"metadata_long.csv",rows,["view","group","tag","value","unit"])


def write_pixels(path, ids, counts, temp, mask):
    with path.open("w",encoding="utf-8",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([*ids,"x","y","raw_count","temperature_c","mask_reason"])
        for y in range(counts.shape[0]):
            for x in range(counts.shape[1]):
                value = "" if temp is None or not np.isfinite(temp[y,x]) else repr(float(temp[y,x]))
                writer.writerow([*ids.values(),x,y,int(counts[y,x]),value,
                                 "conversion_unavailable" if mask is None else int(mask[y,x])])


def write_figures(folder, grid, display, title, caption, regions, products, record, profile_hash):
    selected = products.intersection({"thermal","figure","pdf"})
    if not selected:
        return
    try:
        image, bounds, low, high = render.colorize(grid,display)
        dump(folder/"display_settings.json", {**display,"limits_c":bounds,
             "clipped_low":low,"clipped_high":high,"invalid_display_rgb":[0,206,209]})
    except (ValueError,TypeError,KeyError) as err:
        for key in selected:
            skip(record,key,reason(err),profile_hash)
        return
    if "thermal" in selected:
        image.save(folder/"thermal.png")
    if not selected.intersection({"figure","pdf"}):
        return
    try:
        dpi = int(display.get("dpi",220))
        if not 1 <= dpi <= 1200:
            raise ValueError("Figure DPI must be between 1 and 1200")
        fig = render.figure(grid,display,title,caption,regions)
    except (ValueError,TypeError,KeyError) as err:
        for key in selected.intersection({"figure","pdf"}):
            skip(record,key,reason(err),profile_hash)
        return
    for product, ext in (("figure","png"),("pdf","pdf")):
        if product in selected:
            try:
                atom(folder/("figure."+ext), lambda p:fig.savefig(p,format=ext,dpi=dpi))
            except (ValueError,TypeError,RuntimeError) as err:
                skip(record,product,reason(err),profile_hash)
    fig.clear()


def regions_for(frame, config):
    regions = [{"id":"whole_frame","label":"Whole frame","kind":"frame","source":"frame",
                "verified": True}]
    for tool in frame.tools:
        regions.append({**(tool.get("geometry") or {}),"id":tool.get("id"),"kind":tool.get("kind"),
                        "label":tool.get("label"),"source":"camera","verified":tool.get("verified",False),
                        "original_tool":tool})
    for user in config.get("regions", {}).get(frame.sha256, []):
        regions.append({**user,"source":"user","verified":True})
    return regions


def export_regions(folder, frame, temp, config, ids, record):
    regions = regions_for(frame, config)
    first, first_stats = None, {}
    frame_stats = {}
    shape = frame.counts.shape if frame.counts is not None else None
    for i, region in enumerate(regions):
        tool = region.get("original_tool", {})
        row = {**ids, "region_id":region.get("id",str(i)),"region_kind":region.get("kind"),
               "label":region.get("label"),"source":region["source"],"geometry":region,
               "camera_reported_c":tool.get("reported_c"),"geometry_verified":region["verified"]}
        stats = {}
        if region["verified"] and shape is not None:
            try:
                mask = science.region_mask(shape, region)
                row["selected_pixel_count"] = int(mask.sum())
                if temp is not None:
                    stats = science.stats(temp, mask)
                    row.update(stats)
                if i > 0:
                    path = f"region_{i:03d}_mask.png"
                    Image.fromarray(mask.astype(np.uint8)*255).save(folder / path)
                    region["mask_path"] = path
            except ValueError as err:
                row["reason"] = reason(err)
                skip(record, "region "+str(region.get("label")), reason(err), ids["profile_hash"])
        if not region["verified"]:
            row["reason"] = "GEOMETRY_UNVERIFIED"
        if i == 0:
            frame_stats = stats
        if tool.get("is_first_box"):
            first, first_stats = tool, stats
        record["measurements"].append(row)
    return regions, frame_stats, first or {}, first_stats


def process_frame(root, frame, item, config, reference, campaign, products):
    lookup = {k:reference.get(k,"") if reference else "" for k in ID_FIELDS}
    ids = {"occurrence_id":item["id"], "source_sha256":frame.sha256, **lookup}
    common = {**ids, **{f"lookup_{k}":v for k,v in campaign.items()},
              "model":frame.model,"synthetic":bool(frame.metadata.get("synthetic")),
              "display_width":frame.display.width if frame.display else None,
              "display_height":frame.display.height if frame.display else None, **frame.times,
              "embedded_payload_available":frame.embedded is not None,
              "confirmed_visible_available":frame.visible is not None,
              "thermal_payload_available":frame.raw_payload is not None,
              "container_grid_decoded":(frame.counts is not None or frame.candidate_counts is not None),
              "sensor_counts_resolved":frame.counts is not None,
              **{f"state_{k}":v for k,v in frame.statuses.items()}}
    grid = frame.counts if frame.counts is not None else frame.candidate_counts
    common.update(thermal_width=grid.shape[1] if grid is not None else None,
                  thermal_height=grid.shape[0] if grid is not None else None)
    if reference and reference.get("filename") != frame.path.name:
        common["reference_filename_note"] = "SHA256_MATCH_DIFFERENT_NAME"
    record = {"manifest":{**common,"warnings":frame.warnings}, "metadata":{**common,**frame.settings},
              "summaries":[],"measurements":[],"checks":[],"issues":[]}
    write_source(root, frame, products, record)
    for warning in frame.warnings:
        skip(record, "inspection", warning)
    original_temp = None
    profiles = [{"name":"As recorded","overrides":{}}, *config.get("profiles", [])]
    for i, spec in enumerate(profiles):
        if "hashes" in spec and frame.sha256 not in spec["hashes"]:
            continue
        name = spec["name"]
        try:
            profile = science.profile(frame.settings, spec.get("overrides"), name,
                                      spec.get("scope","image"),camera_info=frame.metadata.get("camera_info"))
            full_hash = profile["profile_hash"]
        except (ValueError, KeyError) as err:
            record["summaries"].append({**ids,"profile_name":name,"status":"INVALID_PROFILE","error":reason(err)})
            skip(record, name, reason(err))
            continue
        row_ids = {**ids,"profile_name":name,"profile_hash":full_hash}
        temp, mask = None, None
        why = ""
        try:
            temp, mask = calculate(frame, profile)
        except (ValueError, KeyError) as err:
            why = reason(err)
            for product in products:
                if product in TEMP_PRODUCTS:
                    skip(record, product, why, full_hash)
        folder = (root/"provisional" if temp is not None else root/"profiles") / (
                 f"{i:02d}_{slug(name)}_{full_hash[:10]}")
        folder.mkdir(parents=True)
        regions, frame_stats, first, box = export_regions(folder, frame, temp, config,row_ids,record)
        check = validation.box_check(reference, box.get("mean_c"),
                    geometry_verified=bool(first.get("verified")), as_recorded=(i==0),
                    settings_equivalent=bool(first.get("local_settings_verified")),
                    tolerance=config.get("tolerance"),justification=config.get("justification",""),
                    evaluation_frozen=config.get("evaluation_frozen",False),
                    native_shape=None if grid is None else grid.shape)
        evidence = check["evidence"]
        if temp is not None and evidence == "Unassessed":
            evidence = "Computed, unchecked"
        if temp is None:
            evidence = "Raw only" if grid is not None else "No numerical grid"
        record["checks"].append({**row_ids, **check,"evidence":evidence,
                "raw_grid_decoded":frame.counts is not None,
                "container_grid_decoded":grid is not None,"sensor_counts_resolved":frame.counts is not None,
                "reference_filename": (reference or {}).get("filename"),"field_accuracy":"Unassessed"})
        status = "Provisional" if temp is not None else (why or frame.statuses["conversion"])
        extra_checks = recheck.replay(config.get("independent_checks",[]),frame,profile,temp,
                                      root/"independent"/f"{i:02d}",row_ids)
        record["checks"].extend(extra_checks)
        levels = [evidence, *(r.get("evidence") for r in extra_checks)]
        for label in ("Discrepancy","Grid checked","Selected pixels checked","Box checked"):
            if label in levels:
                evidence = label
                break
        if evidence=="Grid checked" and any(r.get("evidence")=="Grid checked" and
                                             r.get("agreement")=="within tolerance" for r in extra_checks):
            checked = root/"checked"/folder.name
            checked.parent.mkdir(exist_ok=True)
            publish(folder,checked)
            folder, status = checked, "Checked against supplied grid"
        summary = {**row_ids,"status":status,"evidence":evidence,"synthetic":common["synthetic"],
                   "frame_mean_c":None,"frame_median_c":None,
                   **{"frame_"+k:v for k,v in frame_stats.items()},
                   "camera_first_box_mean_c":box.get("mean_c"),
                   "first_box_geometry_verified":first.get("verified",False),
                   "first_box_settings_equivalent":first.get("local_settings_verified",False),
                   "reviewed_first_box_mean_c":(reference or {}).get("reference_mean_c"),
                   "workbook_mean_c":(reference or {}).get("workbook_mean_c"),
                   "profile_directory":folder.relative_to(root).as_posix(),
                   "method_version":science.METHOD_VERSION}
        if temp is not None:
            if i == 0:
                original_temp = temp
            elif original_temp is not None:
                comparison = science.compare_profiles(original_temp,temp)
                np.save(folder/"difference_from_recorded_c.npy",comparison["difference"],allow_pickle=False)
                summary["common_valid_count"] = comparison["valid_count"]
                summary["change_in_frame_median_c"] = comparison["delta_median_c"]
                summary["change_in_frame_mean_c"] = comparison["delta_mean_c"]
            sidecar = {**row_ids,"shape_rows_columns":list(temp.shape),"unit":"degree Celsius",
                       "nodata":"NaN","coordinates":"array[y,x], origin top left, x right, y down",
                       "orientation":frame.orientation,"status":status,"evidence":evidence,
                       "conversion_version":getattr(science,"METHOD_VERSION","see profile"),
                       "mask_codes":getattr(science,"MASK_CODES",{}), "temperature_source":"calculated",
                       "field_accuracy":"Unassessed","synthetic":common["synthetic"]}
            dump(folder/"grid_sidecar.json",sidecar)
            if "grid_csv" in products:
                with (folder/"temperature_c.csv").open("w",encoding="utf-8",newline="") as stream:
                    writer = csv.writer(stream)
                    for row in temp:
                        writer.writerow([format(v,".17g") if np.isfinite(v) else "NaN" for v in row])
            if "grid_tif" in products:
                tifffile.imwrite(folder/"temperature_c.tif",temp.astype(np.float32),metadata=None)
            if "grid_npy" in products:
                np.save(folder/"temperature_c.npy",temp,allow_pickle=False)
            if "mask" in products:
                Image.fromarray(mask.astype(np.uint8)).save(folder/"valid_mask.png")
            title = ("SYNTHETIC • " if common["synthetic"] else "") + frame.path.name
            write_figures(folder,temp,config.get("render",{}),title,f"{name} • {status} • {evidence}",
                          regions,products,record,full_hash)
        if "pixels" in products:
            if frame.counts is not None:
                write_pixels(folder/"pixels.csv",row_ids,frame.counts,temp,mask)
            else:
                skip(record,"pixels",frame.statuses["raw"],full_hash)
        dump(folder/"profile.json",{**profile,**summary,"calibration":frame.calibration,
                                   "encoding":getattr(frame,"encoding",None),"issues":frame.warnings})
        dump(folder/"regions.json",{"version":1,"orientation":frame.orientation,
              "shape_rows_columns":None if grid is None else grid.shape,"regions":regions,
              "profile_hash":full_hash,"source_sha256":frame.sha256,"evidence":evidence, "status":status})
        record["summaries"].append(summary)
    return plain(record)
