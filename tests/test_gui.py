"""Exercise the actual desktop widgets, worker callbacks and public CLI on synthetic inputs."""
import csv
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")

import numpy as np
from PySide6 import QtCore as C, QtWidgets as W
from PySide6.QtTest import QTest

from soilrob import demo
from soilrob import validation, science
from soilrob.gui import Workbench


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        prefs=C.QSettings(str(self.base/"test-local.ini"),C.QSettings.IniFormat)
        with patch("soilrob.gui.C.QSettings",return_value=prefs):
            self.win=Workbench()
        self.win.show()
        self.win.tool_path=str(self.base/"missing_exiftool.exe")
        self.messages=[]
        self.win.error=self.messages.append
        self.win.output_dir=str(self.base/"results")
        Path(self.win.output_dir).mkdir()
        self.app.processEvents()

    def wait(self,test,seconds=25):
        stop=time.monotonic()+seconds
        while not test() and time.monotonic()<stop:
            self.app.processEvents()
            QTest.qWait(8)
        self.assertTrue(test(),f"Desktop operation timed out; {self.messages}")
        self.assertFalse(self.messages,self.messages)

    def tearDown(self):
        self.win.pool.waitForDone(30000)
        self.app.processEvents()
        self.win.close()
        self.app.processEvents()
        self.temp.cleanup()

    def test_native_canvas_profile_and_cli_produce_identical_grids(self):
        win=self.win
        paths=demo.write_demo(self.base/"originals")
        win.scan([paths[0]])
        self.wait(lambda: win.job is None and win.grid is not None)
        original=win.grid.copy()
        win.view_mode.setCurrentText("Temperature")
        win.side.setChecked(True)
        win.side_mode.setCurrentText("Raw signal")
        win.grid_lines.setChecked(True)
        win.reverse.setChecked(True)
        win.palette.setCurrentText("viridis")
        win.labels.setChecked(False)
        win.scale_mode.setCurrentText("Manual")
        win.lo.setValue(-9)
        win.hi.setValue(87)
        win.dpi.setValue(120)
        win.zoom_views(1.25)
        win.fit_views()
        self.app.processEvents()
        np.testing.assert_array_equal(original,win.grid)
        self.assertIn("Digital counts", win.legend2.text())
        center=win.viewer.mapFromScene(C.QPointF(7.5,10.5))
        self.assertEqual(win.viewer.pixel_at(center),(7,10))
        self.assertIsNone(win.viewer.pixel_at(win.viewer.mapFromScene(C.QPointF(-5,-5))))
        win.draw_tool.setCurrentText("Spot")
        QTest.mouseClick(win.viewer.viewport(),C.Qt.LeftButton,pos=center)
        region=win.user_regions[win.frame.sha256][0]
        self.assertEqual((region["x"],region["y"]),(7,10))
        win.profile_name.setText("Soil sensitivity")
        cb,spin=win.editors["emissivity"]
        cb.setChecked(True)
        spin.setValue(.82)
        win.apply_profile()
        self.assertFalse(self.messages)
        self.assertEqual(win.active_profile["name"],"Soil sensitivity")
        np.testing.assert_array_equal(win.recorded_grid,original)
        alternative=win.grid.copy()
        self.assertFalse(np.array_equal(original,alternative))
        win.view_mode.setCurrentText("Profile difference")
        self.assertIn("difference",win.legend.text())
        conf=win.batch_config()
        cfgpath=self.base/"parameters.json"
        cfgpath.write_text(json.dumps(conf),encoding="utf-8")
        cliout=self.base/"cli"
        command=[sys.executable,"-m","soilrob","process",str(paths[0]),"--output",str(cliout),"--config",str(cfgpath)]
        proc=subprocess.run(command,capture_output=True,text=True,cwd=Path(__file__).resolve().parents[1],timeout=45)
        self.assertEqual(proc.returncode,0,proc.stderr)
        win.export_batch()
        self.wait(lambda: win.last_run is not None,seconds=40)
        grids=sorted(win.last_run.rglob("temperature_c.npy"))
        external=sorted(cliout.rglob("temperature_c.npy"))
        self.assertEqual(len(grids),2)
        for actual,other,expected in zip(grids,external,[original,alternative],strict=True):
            np.testing.assert_array_equal(np.load(actual),expected)
            np.testing.assert_array_equal(np.load(actual),np.load(other))
        with (win.last_run/"image_summary.csv").open(newline="",encoding="utf-8") as f:
            report=list(csv.DictReader(f))
        self.assertEqual(float(report[1]["frame_median_c"]),np.nanmedian(alternative))
        win.reset_profile()
        np.testing.assert_array_equal(win.grid,original)

    def test_mixed_folder_queue_preview_and_source_protection(self):
        win=self.win
        paths=demo.write_demo(self.base/"source")
        (paths[0].parent/"corrupt.JPEG").write_bytes(b"damaged")
        dup=paths[0].parent/"replicate"
        dup.mkdir()
        (dup/paths[0].name).write_bytes(paths[0].read_bytes())
        win.recursive.setChecked(True)
        win.scan([paths[0].parent])
        self.wait(lambda: win.job is None and win.queue.count()==5 and win.frame is not None)
        self.assertEqual(sum(r["counts"] for r in win.inventory.values()),3)
        self.assertIn("NO_THERMAL_PAYLOAD",win.skips.toPlainText())
        win.filter_box.setCurrentText("Duplicate content")
        self.assertEqual(sum(not win.queue.item(i).isHidden() for i in range(win.queue.count())),2)
        with self.assertRaises(ValueError):
            win.guard_output(paths[0].parent/"nested"/"results")
        self.assertIn(str(paths[0].parent),win.batch_config()["input_roots"])
        win.scale_mode.setCurrentText("Manual")
        win.lo.setValue(100)
        win.hi.setValue(0)
        self.assertIn("unused_display_issue",win.batch_config()["render"])
        win.product_boxes["figure"].setChecked(True)
        with self.assertRaisesRegex(ValueError,"Correct the display limits"):
            win.batch_config()
        win.product_boxes["figure"].setChecked(False)
        win.export_batch()
        self.wait(lambda: win.last_run is not None,seconds=40)
        self.assertIn("1 failed",win.export_result.text())
        self.assertIn("Temperature results: 3",win.export_result.text())
        win.clear_queue()
        self.assertFalse(win.inventory)
        self.assertFalse(win.export_button.isEnabled())

    def test_digest_bound_box_and_independent_grid_labels(self):
        win=self.win
        path=demo.write_demo(self.base/"source")[0]
        win.scan([path])
        self.wait(lambda: win.job is None and win.grid is not None)
        tool=next(t for t in win.frame.tools if t.get("is_first_box"))
        mean=science.stats(win.grid,science.region_mask(win.grid.shape,tool["geometry"]))["mean_c"]
        row={"image_sha256":win.frame.sha256,"filename":"renamed.jpg","pilot_order":"01",
             "reference_kind":"camera_overlay_first_box_mean","thermal_width":"80","thermal_height":"60",
             "overlay_tilde_seen":"yes","reference_mean_c":str(round(mean,1))}
        lookup=self.base/"synthetic_ref.csv"
        with lookup.open("w",newline="",encoding="utf-8") as file:
            writer=csv.DictWriter(file,list(row))
            writer.writeheader()
            writer.writerow(row)
        win.refs=validation.ReferenceTable.load(lookup)
        win.ref_path=str(lookup)
        win.refresh()
        self.assertEqual(win.evidence,"Box checked")
        self.assertTrue(win.check_row["tilde_warning"])
        self.assertEqual(win.check_row["computed_first_box_mean_c"],mean)
        self.assertNotEqual(win.frame_stats["mean_c"],mean)
        key=win.independent_key()
        report=dict(zip(("source_sha256","profile_hash","computed_grid_sha256","reader_version","method_version"),key[:5]))
        report.update(evidence="Grid checked",coverage="native grid",paired_count=4800,agreement="descriptive only")
        with patch("soilrob.validation_ui.open_checks",return_value=report):
            win.open_independent()
        self.assertEqual(win.evidence,"Grid checked")
        win.profile_name.setText("Alternative")
        cb,spin=win.editors["emissivity"]
        cb.setChecked(True)
        spin.setValue(.91)
        win.apply_profile()
        self.assertEqual(win.evidence,"Computed, unchecked")
        spin.setValue(.93)
        win.apply_profile()
        self.assertEqual(win.active_profile["name"],"Alternative (2)")
        self.assertEqual(len(win.profiles_by_hash[win.frame.sha256]),2)


if __name__=="__main__":
    unittest.main()

