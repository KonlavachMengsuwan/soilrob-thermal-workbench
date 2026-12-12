import hashlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from soilrob import demo, fff, reader


class ReaderTests(unittest.TestCase):
    def setUp(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.root = Path(context.name)
        self.path = self.root / "Bödén Δ field POINT  3.JPEG"
        self.missing = str(self.root / "missing.exe")

    def read(self, data, **kwargs):
        self.path.write_bytes(data)
        return reader.read_image(self.path, exiftool=self.missing, **kwargs)

    def test_synthetic_grids_have_declared_native_corner_counts(self):
        expected = np.array([14300,15916,14713,15034], dtype=np.uint16)
        for container in ("png","words"):
            with self.subTest(container=container):
                image = demo.make_fixture(container)
                frame = self.read(image)
                self.assertEqual(frame.statuses["conversion"], "READY")
                self.assertTrue(frame.metadata["synthetic"])
                self.assertEqual(frame.counts.shape,(60,80))
                np.testing.assert_array_equal(frame.counts[[0,0,-1,-1],[0,-1,0,-1]], expected)
                self.assertEqual(frame.sha256, hashlib.sha256(self.path.read_bytes()).hexdigest())
                self.assertEqual(self.path.read_bytes(), image)
                self.assertEqual(frame.calibration["o"],-6200)
                self.assertAlmostEqual(frame.settings["humidity_pct"],48.,places=4)
                self.assertAlmostEqual(frame.settings["reflected_c"],17.,places=4)
                self.assertAlmostEqual(frame.settings["atmospheric_c"],21.,places=4)
                self.assertEqual(frame.statuses["geometry"],"VERIFIED")
                first = frame.tools[0]
                self.assertEqual(first["geometry"],{"kind":"rectangle","x0":7,"y0":9,"x1":24,"y1":18})
                self.assertTrue(first["is_first_box"])
                self.assertFalse(frame.tools[1]["is_first_box"])
                self.assertEqual(frame.times["epoch_seconds"],1700000000)

    def test_optional_exiftool_numeric_and_formatted_and_binary(self):
        backend = reader.diagnostics()
        if backend["status"] != "AVAILABLE":
            self.skipTest("Optional ExifTool executable unavailable")
        for container in ("png","words"):
            with self.subTest(container=container):
                data = demo.make_fixture(container)
                self.path.write_bytes(data)
                frame = reader.read_image(self.path)
                self.assertEqual(frame.statuses["conversion"],"READY")
                self.assertFalse(frame.warnings,frame.warnings)
                self.assertTrue(frame.metadata["numeric"])
                tags = frame.metadata["numeric"]
                rhkey = next(k for k in tags if k.endswith(":RelativeHumidity"))
                self.assertAlmostEqual(tags[rhkey],0.48,places=5)
                self.assertIn("%",frame.metadata["formatted"][rhkey])
                self.assertEqual(frame.raw_ext, "png" if container=="png" else "tif")
                np.testing.assert_array_equal(frame.counts, demo.demo_counts())
                self.assertEqual(frame.metadata["assets"]["raw"]["exiftool_output"]["bytes"],len(frame.raw_payload))
                if container == "words":
                    self.assertEqual(frame.raw_original, demo.demo_counts().astype("<u2").tobytes())

    def test_colour_decoding_keeps_embedded_role_unknown(self):
        frame = self.read(demo.make_fixture())
        self.assertEqual(frame.statuses["rgb"],"RGB_UNCONFIRMED")
        self.assertIsNone(frame.visible)
        self.assertEqual(frame.embedded_preview.mode,"RGB")
        self.assertEqual(frame.embedded_preview.getpixel((115,88)),
                         Image.new("YCbCr",(1,1),(102,140,170)).convert("RGB").getpixel((0,0)))
        self.assertEqual(frame.embedded_ext,"png")
        self.assertEqual(self.read(demo.make_fixture(embedded=False)).statuses["rgb"],"NO_VISIBLE_PAYLOAD")

    def test_digest_bound_optical_role_confirmation(self):
        image = demo.make_fixture()
        frame = self.read(image)
        p = self.root / "role.json"
        spec = dict(schema=1,source_sha256=frame.sha256,embedded_sha256=frame.metadata["assets"]["embedded"]["sha256"],
                    role="visible-light",operator="Test",checked_date="2026-01-01",software="Fixture QA",
                    version="1",basis="Synthetic optical role for the test only")
        p.write_text(json.dumps(spec))
        checked = self.read(image,companion=p)
        self.assertEqual(checked.statuses["rgb"],"VERIFIED_EMBEDDED_VISIBLE")
        np.testing.assert_array_equal(np.asarray(checked.visible),np.asarray(frame.embedded_preview))
        spec["embedded_sha256"] = "0"*64
        p.write_text(json.dumps(spec))
        self.assertIsNone(self.read(image,companion=p).visible)

    def test_tiff_dimensions_compression_and_bounds_preflight(self):
        stream = io.BytesIO()
        Image.new("RGB",(2,3)).save(stream,"TIFF",compression="tiff_lzw")
        with self.assertRaisesRegex(ValueError,"compression"):
            reader._image(stream.getvalue(),["TIFF"])
        stream = io.BytesIO()
        Image.new("RGB",(2,3)).save(stream,"TIFF",compression="raw")
        data = bytearray(stream.getvalue())
        self.assertEqual(reader._image(data,["TIFF"]).size,(2,3))
        data[4:8] = bytes([255])*4
        with self.assertRaisesRegex(ValueError,"directory offset"):
            reader._image(data,["TIFF"])

    def test_saved_preview_jpeg_explicit_companion_and_corrupt_file(self):
        preview = self.root / "preview.jpeg"
        Image.new("RGB",(30,24),(12,32,55)).save(preview)
        plain = reader.read_image(preview,exiftool=self.missing)
        self.assertEqual(plain.statuses["raw"],"NO_THERMAL_PAYLOAD")
        self.assertEqual(plain.metadata["exiftool"]["status"],"DECODER_MISSING")
        self.assertIsNotNone(plain.display)
        frame = self.read(demo.make_fixture(),companion=preview)
        self.assertEqual(frame.visible.size,(30,24))
        self.assertEqual(frame.metadata["assets"]["visible"]["sha256"],plain.sha256)
        self.assertIsNone(self.read(preview.read_bytes(),companion=preview).visible)
        self.assertIsNone(self.read(b"\xff\xd8\xff\xe1\xff\xff").display)
        self.assertEqual(self.read(b"something else").statuses["raw"], "DAMAGED_JPEG")

    def test_malformed_chunk_directory_and_record_bounds(self):
        data = bytearray(demo.make_fixture())
        pos = data.find(b"FLIR\0",20)
        data[pos+6] = 0
        self.assertEqual(self.read(data).statuses["raw"],"MALFORMED_OR_UNSUPPORTED_FFF")
        data = bytearray(demo.make_fixture(split=False))
        start = data.index(b"FFF\0")
        struct.pack_into(">I",data,start+64+16,2**31)
        frame = self.read(data)
        self.assertIsNotNone(frame.display)
        self.assertIsNone(frame.counts)
        self.assertIn("Invalid FFF record bounds",frame.warnings)
        payload = bytearray(fff.extract_fff(demo.make_fixture())[0])
        struct.pack_into(">I",payload,64+12,64)
        with self.assertRaisesRegex(ValueError,"Overlapping"):
            fff.parse_directory(payload)

    def test_missing_camera_keeps_raw(self):
        frame = self.read(demo.make_fixture("words",calibration=False))
        self.assertEqual(frame.statuses["calibration"],"MISSING_CALIBRATION")
        self.assertEqual(frame.statuses["conversion"],"MISSING_CALIBRATION")
        self.assertIsNotNone(frame.counts)
        frame = self.read(demo.make_fixture("png",calibration=False))
        self.assertEqual(frame.statuses["raw"],"BYTE_ORDER_UNRESOLVED")
        self.assertIsNotNone(frame.candidate_counts)
        self.assertIsNone(frame.counts)

    def test_unknown_camera_info_layout_preserves_counts_but_blocks_temperature(self):
        data = bytearray(demo.make_fixture("words",split=False).replace(b"SYNTHETIC AX8",b"FLIR AX8"+bytes(5)))
        # CameraInfo is the second directory entry of the generated FFF.
        struct.pack_into(">I",data,data.index(b"FFF\0")+64+32+4,2000)
        frame = self.read(data)
        self.assertIsNotNone(frame.counts)
        self.assertEqual(frame.statuses["conversion"],"UNSUPPORTED_ENCODING")

    def test_exact_digest_bound_evidence_for_frozen_png_rule(self):
        data = demo.make_fixture(split=False).replace(b"SYNTHETIC AX8",b"FLIR AX8"+bytes(5))
        frame = self.read(data)
        self.assertEqual(frame.statuses["conversion"], "BYTE_ORDER_UNRESOLVED")
        self.assertFalse(frame.tools[0]["verified"])
        ref = self.root / "independent-counts.json"
        evidence = {"schema":1,"source_sha256":frame.sha256,"orientation":"native-top-left",
                    "unit":"digital counts","software":"fixture oracle","version":"1",
                    "samples":[{"x":0,"y":0,"count":14300},{"x":79,"y":0,"count":15916},
                               {"x":0,"y":59,"count":14713}]}
        ref.write_text(json.dumps(evidence))
        checked = self.read(data,raw_reference=ref)
        self.assertEqual(checked.statuses["conversion"],"READY",checked.warnings)
        self.assertEqual(checked.metadata["raw_reference"]["paired_count"],3)
        self.assertEqual(checked.statuses["reference"],"UNCHECKED")
        evidence["samples"][1]["count"] += 1
        ref.write_text(json.dumps(evidence))
        self.assertIsNone(self.read(data,raw_reference=ref).counts)
        evidence.pop("samples")
        evidence["counts"] = demo.demo_counts().tolist()
        ref.write_text(json.dumps(evidence))
        self.assertEqual(self.read(data,raw_reference=ref).metadata["raw_reference"]["paired_count"],4800)
        wrong_digest = data.replace(b"SOILROB DEMO",b"DIFFERENTTAG")
        self.assertIsNone(self.read(wrong_digest,raw_reference=ref).counts)

    def test_raw_png_damage_local(self):
        data = bytearray(demo.make_fixture(split=False))
        data[data.index(b"IDAT")+8] ^= 0x80
        frame = self.read(data)
        self.assertIsNotNone(frame.raw_payload)
        self.assertIsNone(frame.counts)
        self.assertIsNotNone(frame.display)
        self.assertIsNotNone(frame.embedded_preview)

    def test_digest_bound_real_first_box_geometry_and_settings(self):
        data = demo.make_fixture(split=False).replace(b"SYNTHETIC AX8",b"FLIR AX8"+bytes(5))
        frame = self.read(data)
        first = frame.tools[0]
        ref = self.root / "camera-geometry.json"
        evidence = dict(schema=1,software="Fixture oracle",version="1",operator="Test",
                        checked_date="2026-01-01",verified_label=first["label"],
                        source_sha256=frame.sha256,orientation="native-top-left", native_shape=[60,80],
                        source_tool_id=first["id"],record_sha256=first["record_sha256"],
                        first_box_confirmed=True,verification_notes="Independent fixture geometry",
                        local_settings_equivalent=False,bounds_xyxy_half_open=[7,9,24,18])
        ref.write_text(json.dumps(evidence))
        checked = self.read(data,camera_geometry=ref)
        self.assertEqual(checked.statuses["geometry"],"FIRST_BOX_VERIFIED")
        self.assertFalse(checked.tools[0]["local_settings_verified"])
        self.assertFalse(checked.tools[1]["verified"])
        evidence["local_settings_equivalent"] = True
        ref.write_text(json.dumps(evidence))
        self.assertTrue(self.read(data,camera_geometry=ref).tools[0]["local_settings_verified"])
        evidence["bounds_xyxy_half_open"][-1] += 1
        ref.write_text(json.dumps(evidence))
        rejected = self.read(data, camera_geometry=ref)
        self.assertFalse(rejected.tools[0]["verified"])
        self.assertTrue(any("evidence rejected" in w for w in rejected.warnings))
        # Preserve the opaque source when a compatible program understands a
        # record layout outside our parser's supported subset.
        original_dir = fff.extract_fff(data)[0]
        _, records = fff.parse_directory(original_dir)
        record = next(r for r in records if r.kind == 33)
        changed = bytearray(data)
        struct.pack_into("<H",changed,data.index(b"FFF\0")+record.start+12,0)
        opaque = self.read(changed)
        evidence.update(bounds_xyxy_half_open=[7,9,24,18],source_sha256=opaque.sha256,
                        source_tool_id=opaque.tools[0]["id"],record_sha256=opaque.tools[0]["record_sha256"])
        ref.write_text(json.dumps(evidence))
        checked = self.read(changed,camera_geometry=ref)
        self.assertEqual(len(checked.tools),2)
        self.assertFalse(checked.tools[0]["verified"])
        self.assertTrue(checked.tools[1]["verified"])
        self.assertIn("External",checked.tools[1]["source"])

    def test_generator_refuses_overwrite(self):
        paths = reader.write_demo(self.root)
        self.assertEqual(len(paths),3)
        with self.assertRaises(FileExistsError):
            reader.write_demo(self.root)
