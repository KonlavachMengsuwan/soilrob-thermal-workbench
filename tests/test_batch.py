import csv
import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest
import tifffile

from soilrob import batch, demo, render
from soilrob.storage import digest


def rows(p):
    with p.open(encoding="utf-8-sig",newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.fixture
def dataset(tmp_path):
    source = tmp_path/"originals"
    out = tmp_path/"results"
    files = demo.write_demo(source)
    config = {"exiftool":str(tmp_path/"absent.exe"),"recursive":True}
    return source,out,files,config


def test_mixed_integrity_and_reproducibility(dataset):
    src,out,files,cfg=dataset
    rép = src/"Böden"
    rép.mkdir()
    (rép/files[0].name).write_bytes(files[0].read_bytes())
    (src/"damaged.JPG").write_bytes(b"bad")
    before={p:digest(p) for p in src.rglob("*") if p.is_file()}
    cfg.update(preset="Everything available",profiles=[{"name":"Sensitivity","overrides":{"emissivity":.81}}],
               regions={digest(files[0]):[{"id":"north","label":"Upper left","kind":"spot","x":0,"y":0}]})
    r=batch.run_batch([src],out,cfg)
    info=batch.load_json(r/"run.json")
    assert info["status"]=="completed_with_failures"
    assert info["counts"]["processed_occurrences"]==5
    assert info["counts"]["temperature_results"]==6
    m=rows(r/"manifest.csv")
    assert sum(x["duplicate_count"]=="2" for x in m)==2
    assert len(set(x["output_path"] for x in m))==5
    assert any("Böden" in x["relative_path"] for x in m)
    summary=rows(r/"image_summary.csv")
    ok=[x for x in summary if x["status"]=="Provisional"]
    assert len(ok)==6 and len(summary)==10
    record=next(x for x in ok if x["profile_name"]=="As recorded")
    root=r/next(x["output_path"] for x in m if x["occurrence_id"]==record["occurrence_id"])
    p=root/record["profile_directory"]
    expected=np.load(p/"temperature_c.npy",allow_pickle=False)
    assert expected.dtype==np.float64 and expected.shape==(60,80)
    assert len((p/"temperature_c.csv").read_text().splitlines())==60
    assert np.array_equal(expected,np.loadtxt(p/"temperature_c.csv",delimiter=","))
    stored=tifffile.imread(p/"temperature_c.tif")
    assert stored.dtype==np.float32
    np.testing.assert_array_equal(stored,expected.astype(np.float32))
    np.testing.assert_array_equal(tifffile.imread(root/"raw_counts.tif"),demo.demo_counts())
    assert np.array(Image.open(p/"valid_mask.png")).sum()==0
    assert len(rows(p/"pixels.csv"))==4800
    assert float(record["frame_median_c"])==np.median(expected)
    assert float(record["camera_first_box_mean_c"])!=float(record["frame_mean_c"])
    assert batch.verify_run(r)>=40
    second=batch.run_batch([files[0]],out,{**cfg,"preset":"Research data"})
    assert second!=r and batch.verify_run(r)>=40
    for new_path in second.rglob("temperature_c.npy"):
        old=p if "00_As_recorded" in str(new_path) else next((root/"provisional").glob("01_*"))
        np.testing.assert_array_equal(np.load(new_path),np.load(old/"temperature_c.npy"))
    assert before=={p:digest(p) for p in src.rglob("*") if p.is_file()}


def stopped(dataset):
    src,out,files,cfg=dataset
    control={"done":0}
    def progress(done,total,message):
        control["done"]=done
    run=batch.run_batch([src],out,cfg,progress=progress,cancel=lambda:control["done"]==1)
    assert batch.load_json(run/"run.json")["status"]=="cancelled"
    assert len(list(run.rglob("record.json")))==1
    return run


def test_cancel_resume_and_overlap(dataset):
    src,out,files,cfg=dataset
    run=stopped(dataset)
    before=digest(next(run.rglob("record.json")))
    with pytest.raises(ValueError,match="changed"):
        batch.run_batch([src],out,{**cfg,"preset":"Figures"},resume=run)
    batch.run_batch([src],out,cfg,resume=run)
    assert batch.load_json(run/"run.json")["status"]=="completed"
    assert before==digest(next(run.glob("i00001*/record.json")))
    assert batch.verify_run(run)>20
    with pytest.raises(ValueError,match="interrupted or cancelled"):
        batch.run_batch([src],out,cfg,resume=run)
    with pytest.raises(ValueError,match="outside"):
        batch.run_batch([src],src/"output",cfg)
    with pytest.raises(ValueError,match="outside a generated run"):
        batch.run_batch([run],out,cfg)


@pytest.mark.parametrize("mutate",["input","artifact","version"])
def test_resume_mismatch_blocks_writes(dataset,mutate):
    src,out,files,cfg=dataset
    run=stopped(dataset)
    if mutate=="input":
        files[1].write_bytes(files[1].read_bytes()+b"changed")
    elif mutate=="artifact":
        next(run.rglob("metadata.json")).write_text("changed")
    else:
        state=batch.load_json(run/"run.json")
        state["versions"]["numpy"]="different"
        (run/"run.json").write_text(json.dumps(state),encoding="utf-8")
    with pytest.raises(ValueError,match="changed|checksum"):
        batch.run_batch([src],out,cfg,resume=run)
    assert len(list(run.rglob("record.json")))==1


def test_native_nan_exports_and_display_independence(dataset,monkeypatch):
    from soilrob import export
    src,out,files,cfg=dataset
    real=export.calculate
    def missing(frame,profile):
        grid,mask=real(frame,profile)
        grid[0,0]=np.nan
        mask[0,0]=3
        return grid,mask
    monkeypatch.setattr(export,"calculate",missing)
    r=batch.run_batch([files[0]],out,cfg)
    p=next(r.rglob("temperature_c.npy")).parent
    t=np.load(p/"temperature_c.npy")
    assert (p/"temperature_c.csv").read_text().startswith("NaN,")
    assert np.isnan(tifffile.imread(p/"temperature_c.tif")[0,0])
    assert np.array(Image.open(p/"valid_mask.png"))[0,0]==3
    backup=t.copy()
    for palette in render.PALETTES:
        img,bounds,low,high=render.colorize(t,{"palette":palette,"mode":"manual","vmin":15,"vmax":20})
        assert img.size==(80,60) and low and high
        np.testing.assert_array_equal(backup,t)


def test_resume_does_not_publish_uncommitted_data(dataset):
    src,out,files,cfg=dataset
    original=stopped(dataset)
    state=batch.load_json(original/"run.json")
    state["status"]="interrupted"
    (original/"run.json").write_text(json.dumps(state),encoding="utf-8")
    leftover=original/".work-interrupted"/"partial-grid.csv"
    leftover.parent.mkdir()
    leftover.write_text("uncommitted",encoding="utf-8")
    clean=batch.run_batch([src],out,cfg,resume=original)
    assert clean!=original and batch.verify_run(clean)>20
    assert leftover.read_text()=="uncommitted"
    assert not list(clean.rglob("partial-grid.csv"))
    assert batch.load_json(clean/"run.json")["recovered_from"]==original.name


def test_reference_diagnostic_holdout_and_matching(dataset):
    src,out,files,cfg=dataset
    ref=src.parent/"refs.csv"
    keys=["filename","image_sha256","reference_mean_c","reference_kind","pilot_order","image_id",
          "thermal_width","thermal_height","overlay_tilde_seen","workbook_mean_c"]
    with ref.open("w",encoding="utf-8",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(keys)
        for i,p in enumerate(files[:2]):
            writer.writerow(["renamed.jpg",digest(p),"14.2","camera_overlay_first_box_mean",
                             "01" if not i else "","based-on-digest","80","60","yes","19.0"])
        writer.writerow([files[2].name,"0"*64,"23.8","camera_overlay_first_box_mean","","mismatch","80","60","no","23.8"])
    r=batch.run_batch([src],out,{**cfg,"references":str(ref)})
    checks=rows(r/"validation.csv")
    assert [x for x in checks if x.get("evidence")=="Box checked"][0]["paired_count"]=="1"
    assert any(x["reason"]=="EVALUATION_HELD_OUT" for x in checks)
    assert any(x["reason"]=="FILENAME_MATCH_HASH_MISMATCH" for x in checks)
    assert any(x["reason"]=="UNUSED_REFERENCE" for x in checks)
    assert "Grid checked" not in {x.get("evidence") for x in checks}
    assert [x for x in rows(r/"manifest.csv") if x["image_id"]=="based-on-digest"][0]["reference_filename_note"]
    for group in ("diagnostic","evaluation"):
        rr=batch.run_batch([src],out,{**cfg,"references":str(ref),"subset":group,
            "evaluation_frozen":True,"freeze_note":"Locked synthetic decoder and declared half-open first box."})
        assert len(rows(rr/"manifest.csv")) in (1,2)
        assert any(row["paired_count"]=="1" for row in rows(rr/"validation.csv"))
