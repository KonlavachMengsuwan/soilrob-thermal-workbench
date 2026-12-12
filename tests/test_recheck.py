"""Batch replay integration. These synthetic reference CSVs exercise evidence routing only."""
import csv
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from soilrob import batch, demo, reader, science, validation
from soilrob.storage import digest


class BatchReplayTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.source = demo.write_demo(self.root / "source")[0]
        self.reference = self.root / "reference" / "grid.csv"
        self.reference.parent.mkdir()
        self.exiftool = str(self.root / "no-exiftool.exe")
        self.frame = reader.read_image(self.source, self.exiftool)
        self.profile = science.profile(self.frame.settings)
        self.temp, _ = batch.calculate(self.frame,self.profile)
        np.savetxt(self.reference,self.temp,delimiter=",",fmt="%.17g")
        self.context = {
            "path": str(self.reference), "kind": "grid", "source_sha256": self.frame.sha256,
            "profile_hash": self.profile["profile_hash"], "reference_sha256": digest(self.reference),
            "computed_grid_sha256": validation.grid_digest(self.temp),
            "reader_version": self.frame.metadata["reader_version"], "method_version": science.METHOD_VERSION,
            "geometry_hash": science.digest_json(self.frame.tools), "source_sha256_in_reference": self.frame.sha256,
            "equivalent_settings_and_native_orientation_confirmed": True,
            "software": "Synthetic integration fixture", "software_version": "1", "settings": "As generated",
            "options": {"delimiter": ",", "decimal": ".", "unit": "C"}, "extent": None,
            "tolerance_c": 0.00001,"justification": "Synthetic serializer round-trip regression"}

    def process(self, contexts, **extra):
        run = batch.run_batch([self.source], self.root / "runs",
                              {"exiftool":self.exiftool, "products":["grid_npy","display"],
                               "independent_checks":contexts, **extra})
        with (run/"image_summary.csv").open(newline="",encoding="utf-8") as f:
            rows=list(csv.DictReader(f))
        with (run/"validation.csv").open(newline="",encoding="utf-8") as f:
            checks=list(csv.DictReader(f))
        self.assertEqual(len(rows),1)
        self.assertEqual(digest(self.source),self.frame.sha256)
        self.assertEqual(json.loads((run/"run.json").read_text(encoding="utf-8"))["status"],"completed")
        self.assertGreater(batch.verify_run(run),0)
        path=next(run.rglob("temperature_c.npy"))
        np.testing.assert_array_equal(np.load(path,allow_pickle=False),self.temp)
        return rows[0], checks, path

    def test_paired_grid_with_predeclared_tolerance_promotes(self):
        row,checks,path=self.process([self.context])
        self.assertEqual(row["evidence"],"Grid checked")
        self.assertIn("checked",path.parts)
        result=next(c for c in checks if c["group"]=="independent")
        self.assertEqual(int(result["paired_count"]),self.temp.size)
        self.assertEqual(float(result["max_abs_difference_c"]),0.)
        self.assertEqual(result["agreement"],"within tolerance")
        self.assertTrue((path.parents[2]/result["comparison_directory"]/"validation.html").is_file())
        self.assertEqual(result["field_accuracy"].lower(),"unassessed")

    def test_stale_grid_or_geometry_invalidates(self):
        for field in ("computed_grid_sha256","geometry_hash","reference_sha256"):
            with self.subTest(field=field):
                row,checks,path=self.process([dict(self.context,**{field:"0"*64})])
                self.assertIn("provisional",path.parts)
                self.assertEqual(row["evidence"],"Computed, unchecked")
                result=next(c for c in checks if c["group"]=="independent")
                self.assertEqual(int(result["paired_count"]),0)
                self.assertIn("CHECK_INVALIDATED",result["reason"])

    def test_grid_discrepancy_and_no_tolerance_remain_provisional(self):
        ref=self.temp.copy()
        ref[7,13] += 2
        np.savetxt(self.reference,ref,delimiter=",",fmt="%.17g")
        context=dict(self.context,reference_sha256=digest(self.reference))
        for tolerance,label in ((.1,"Discrepancy"),(None,"Grid checked")):
            with self.subTest(tolerance=tolerance):
                row,checks,path=self.process([dict(context,tolerance_c=tolerance)])
                self.assertEqual(row["evidence"],label,checks)
                self.assertIn("provisional",path.parts)
                result=next(c for c in checks if c["group"]=="independent")
                self.assertEqual((int(result["max_abs_x"]),int(result["max_abs_y"])),(13,7))

    def test_a_passing_worksheet_box_cannot_validate_native_grid(self):
        path=self.reference.with_name("worksheet.csv")
        row=dict.fromkeys(validation.WORKSHEET_COLUMNS,"")
        row.update(source_sha256=self.frame.sha256,profile_hash=self.profile["profile_hash"],
            software="Synthetic worksheet",software_version="1",settings="As generated",settings_equivalent="yes",
            orientation="native",reference_type="box",x0="1",y0="2",x1="4",y1="8",statistic="mean",
            value=str(float(self.temp[2:8,1:4].mean())),unit="C",display_resolution=".1",date="2026-01-01")
        with path.open("x",encoding="utf-8",newline="") as file:
            writer=csv.DictWriter(file,fieldnames=validation.WORKSHEET_COLUMNS)
            writer.writeheader()
            writer.writerow(row)
        ctx=dict(self.context,path=str(path),kind="worksheet",reference_sha256=digest(path))
        result,checks,grid=self.process([ctx])
        self.assertEqual(result["evidence"],"Box checked")
        self.assertIn("provisional",grid.parts)
        check=next(c for c in checks if c["group"]=="independent")
        self.assertEqual(int(check["paired_count"]),1)
        self.assertEqual(check["agreement"],"within tolerance")
        self.assertEqual(int(check["region_valid_count"]),18)
