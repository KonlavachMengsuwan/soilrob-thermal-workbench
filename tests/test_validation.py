import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from soilrob import validation as v


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.sha=hashlib.sha256(b"original").hexdigest()
        self.prof=hashlib.sha256(b"settings").hexdigest()
        self.row=dict(filename="img.jpg",image_sha256=self.sha.upper(),reference_mean_c="23.8",
                      reference_kind="camera_overlay_first_box_mean",pilot_order="01",
                      overlay_tilde_seen="yes",workbook_mean_c="24.9",obs_id="obs-001")

    def write(self,path,rows):
        with path.open("w",encoding="utf-8",newline="") as f:
            w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)

    def test_digest_join_and_unused(self):
        file=self.root/"lookup.csv"
        self.write(file,[self.row])
        lookup=v.ReferenceTable.load(file)
        self.assertEqual(lookup.match(self.sha)["obs_id"],"obs-001")
        self.assertEqual(lookup.match_reason(self.sha,"renamed.jpg"),"FULL_SHA256")
        self.assertEqual(lookup.match_reason("0"*64,"img.jpg"),"FILENAME_MATCH_HASH_MISMATCH")
        self.assertIsNone(lookup.match("0"*64))
        self.assertEqual(len(lookup.unused(set())),1)
        self.assertEqual(lookup.unused({self.sha}),[])
        self.write(file,[self.row,self.row,dict(self.row,image_sha256="bad")])
        duplicate=v.ReferenceTable.load(file)
        self.assertIsNone(duplicate.match(self.sha))
        self.assertEqual({i["reason"] for i in duplicate.issues},{"INVALID_REFERENCE_SHA256","DUPLICATE_REFERENCE"})

    def test_pilot_box_scope_and_flags(self):
        opts=dict(geometry_verified=True, as_recorded=True, settings_equivalent=True)
        check=v.box_check(self.row,23.84,**opts)
        self.assertEqual(check["evidence"],"Box checked")
        self.assertEqual(check["agreement"],"descriptive only")
        self.assertAlmostEqual(check["signed_difference_c"],.04)
        self.assertTrue(check["agrees_at_displayed_tenth"])
        self.assertTrue(check["tilde_warning"])
        self.assertEqual(check["field_accuracy"],"unassessed")
        self.assertEqual(check["workbook_mean_c"],"24.9")
        for key in opts:
            self.assertEqual(v.box_check(self.row,23.84,**dict(opts,**{key:False}))["paired_count"],0)
        shape_error=v.box_check(dict(self.row,thermal_width="640",thermal_height="480"),23.84,
                                **opts,native_shape=(60,80))
        self.assertEqual(shape_error["reason"],"REFERENCE_GEOMETRY_MISMATCH")
        self.assertEqual(shape_error["paired_count"],0)
        self.assertIsNone(shape_error["signed_difference_c"])
        holdout=dict(self.row,pilot_order="")
        self.assertEqual(v.box_check(holdout,23.84,**opts)["reason"],"EVALUATION_HELD_OUT")
        fail=v.box_check(holdout,23.84,**opts,evaluation_frozen=True,tolerance=.01,justification="Test oracle")
        self.assertEqual(fail["evidence"],"Discrepancy")
        with self.assertRaises(ValueError):
            v.box_check(self.row,23.84,**opts,tolerance=.1)
        source=v.report_html([check,fail])
        self.assertIn("data:image/png;base64,",source)
        self.assertIn("diagnostic",source)
        self.assertIn("evaluation",source)

    def test_reference_extent_units_and_metrics(self):
        p=self.root/"native.csv"
        p.write_text("row;a;b;c\nr1;288,15;;293,15\nr2;281,15;283,15;285,15\n",encoding="utf-8")
        ref=v.read_grid(p,delimiter=";",decimal=",",skip_rows=1,skip_columns=1,unit="K")
        np.testing.assert_allclose(ref,[[15,np.nan,20],[8,10,12]],atol=1e-12)
        a=np.array([[1.,17.,99.,17.],[99.,9.,8.,np.nan]])
        checked=v.grid_check(a,ref,extent=(1,0,4,2))
        self.assertEqual(checked["evidence"],"Selected pixels checked")
        self.assertEqual(checked["paired_count"],4)
        self.assertEqual((checked["max_abs_x"],checked["max_abs_y"]),(3,0))
        self.assertEqual(checked["reference_missing"],1)
        self.assertEqual(checked["computed_missing"],1)
        self.assertAlmostEqual(checked["mean_difference_c"],-.5)
        self.assertAlmostEqual(checked["mae_c"],2.)
        self.assertAlmostEqual(checked["rmse_c"],(18/4)**.5)
        np.testing.assert_allclose(checked["residual"],[[2,np.nan,-3],[1,-2,np.nan]],atol=1e-10)
        for opts in ({},{"orientation":"bottom-left"},{"extent":(0,0,2,2)}):
            with self.assertRaises(ValueError):
                v.grid_check(a,ref,**opts)
        self.assertEqual(v.grid_check(ref,ref)["evidence"],"Grid checked")
        dest=v.write_grid_bundle(self.root,a,ref,checked,{"source_sha256":self.sha,"profile_hash":self.prof})
        self.assertTrue((dest/"validation.html").is_file())
        self.assertEqual(json.loads((dest/"comparison.json").read_text())["paired_count"],4)
        self.assertTrue((dest/"checksums.csv").is_file())
        p.write_text("1,2\n3,4,5\n")
        with self.assertRaisesRegex(ValueError,"ragged"):
            v.read_grid(p)

    def test_pilot_report_counts_unique_as_recorded_and_display_agreement(self):
        opts=dict(geometry_verified=True, as_recorded=True, settings_equivalent=True)
        first=v.box_check(self.row,23.84,**opts)
        missed=dict(self.row,image_sha256="b"*64)
        second=v.box_check(missed,None,**opts)
        alternative=dict(first,profile_name="Sensitivity",signed_difference_c=5)
        groups,totals=v._strata([first,first,second,alternative])
        self.assertEqual(len(groups),1)
        r=totals[0]
        self.assertEqual((r["rows"],r["units"],r["paired"],r["excluded"]),(4,2,1,1))
        self.assertEqual((r["displayed_agree"],r["displayed_compared"]),(1,1))
        self.assertAlmostEqual(r["mae_c"],.04)

    def test_worksheet_checked_geometry(self):
        path=self.root/"worksheet.csv"
        v.write_worksheet_template(path)
        with self.assertRaises(FileExistsError):
            v.write_worksheet_template(path)
        row=dict.fromkeys(v.WORKSHEET_COLUMNS,"")
        row.update(source_sha256=self.sha,software="Independent viewer",software_version="example",
                   profile_hash=self.prof,settings_equivalent="yes",settings="example as recorded",
                   orientation="native",reference_type="spot",x0="1",y0="0",statistic="single_pixel",
                   value="50",unit="F",display_resolution=".1",date="2026-01-01")
        self.write(path,[row,dict(row,source_sha256="0"*64),dict(row,orientation="unknown"),
                         dict(row,reference_type="box",x0=0,y0=0,x1=2,y1=2,statistic="mean",value="41"),
                         dict(row,profile_hash="0"*64)])
        checks=v.worksheet_checks(path,np.array([[0.,10.],[0.,10.]]),self.sha,self.prof)
        self.assertEqual(checks[0]["evidence"],"Selected pixels checked")
        self.assertTrue(checks[0]["agrees_at_displayed_precision"])
        self.assertEqual(checks[3]["evidence"],"Box checked")
        self.assertEqual(checks[3]["signed_difference_c"],0.)
        self.assertEqual([checks[i]["paired_count"] for i in (1,2,4)],[0,0,0])
        self.assertEqual(checks[3]["region_valid_count"],4)
        dest=v.write_worksheet_bundle(self.root,checks,{"scope":"unit test"})
        self.assertTrue((dest/"validation.html").is_file())
