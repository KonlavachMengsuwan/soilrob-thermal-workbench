import copy
import math
import unittest
import struct
from pathlib import Path

import numpy as np

from soilrob import science as s


# Thermimage's public SC660 documentation example. Only a test fixture.
CAL = dict(r1=21106.77, r2=0.012545258, b=1501, f=1, o=-7340,
           alpha1=.006569, alpha2=.01262, beta1=-.002276, beta2=-.00667, x=1.9)
IDEAL = dict(emissivity=1., distance_m=0., reflected_c=20., atmospheric_c=20.,
             humidity_pct=50., window_enabled=False)
CORRECTED = dict(emissivity=.87, distance_m=4., reflected_c=12., atmospheric_c=24.,
                 humidity_pct=67., window_enabled=True, window_transmission=.91, window_c=18.)


class RadiometryTests(unittest.TestCase):
    def test_fraction_percent_and_kelvin_at_camera_boundary(self):
        from soilrob import fff, reader
        for stored,expected in [(.5,50.),(50.,50.),(0.,0.),(1.,100.)]:
            with self.subTest(stored=stored):
                payload=bytearray(0x40)
                struct.pack_into("<H",payload,0,2)
                for pos,value in [(0x28,300.),(0x2c,290.),(0x30,280.),(0x34,1.),(0x3c,stored)]:
                    struct.pack_into("<f",payload,pos,value)
                frame=reader.Frame(Path("fixture"))
                fff.camera_info(fff.Record(32,0,100,1,0,bytes(payload)),frame)
                self.assertEqual(frame.settings["humidity_pct"],expected)
                self.assertAlmostEqual(frame.settings["reflected_c"],26.85)
                self.assertAlmostEqual(frame.settings["atmospheric_c"],16.85)
                self.assertAlmostEqual(frame.settings["window_c"],6.85)
                self.assertFalse(frame.settings["window_enabled"])

    def test_external_r_oracles(self):
        # Upstream raw2temp.R, evaluated separately by R 4.4.0. See docs/science.md.
        raw=np.array([[18109]],dtype=np.uint16)
        settings=copy.deepcopy(CORRECTED)
        for inputs,expected in [(IDEAL,23.624326499793597),(settings,25.847275682119573)]:
            temp,reasons=s.convert(raw,CAL,inputs)
            self.assertAlmostEqual(temp[0,0],expected,places=11)
            self.assertEqual(temp.dtype,np.float64)
            self.assertEqual(reasons[0,0],0)
        np.testing.assert_array_equal(raw,[[18109]])
        self.assertEqual(settings,CORRECTED)

    def test_signed_offset_domain_and_detector_flag(self):
        raw=np.array([[7340, 7341, np.nan, 18109]])
        temp,mask=s.convert(raw,CAL,IDEAL,detector_invalid=np.array([[False,False,False,True]]))
        np.testing.assert_array_equal(mask,[[2,0,1,3]])
        self.assertTrue(np.all(np.isnan(temp[mask!=0])))
        expected=1501/math.log(21106.77/(.012545258*1)+1)-273.15
        self.assertAlmostEqual(temp[0,1],expected)
        bad,_=s.convert(np.array([[20000.]]),dict(CAL,f=-1000),IDEAL)
        self.assertTrue(np.isnan(bad).all())

    def test_guardrails_and_unit_transmission(self):
        src=np.array([[18109]],dtype=np.uint16)
        np.testing.assert_array_equal(s.convert(src,CAL,dict(IDEAL,window_enabled=True,window_transmission=1))[0],
                                      s.convert(src,CAL,IDEAL)[0])
        for change in (dict(emissivity=0),dict(emissivity=1.01),dict(humidity_pct=101),
                       dict(humidity_pct=-1),dict(window_enabled="false"),dict(reflected_c=-273.15),
                       dict(window_enabled=None),dict(distance_m=-.2),dict(window_enabled=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                s.convert(src,CAL,dict(IDEAL,**change))
        for key in ("r1","o","alpha1"):
            with self.subTest(key=key),self.assertRaisesRegex(ValueError,"MISSING_CALIBRATION"):
                s.convert(src,{k:v for k,v in CAL.items() if k != key},CORRECTED)
        with self.assertRaisesRegex(ValueError,"UNSUPPORTED_ENCODING"):
            s.convert(src,CAL,IDEAL,encoding="temperature-linear")

    def test_profiles_and_common_mask(self):
        original=s.profile(IDEAL)
        modified=s.profile(IDEAL,{"emissivity":.91},"Soil sensitivity","session")
        self.assertNotEqual(original["profile_hash"],modified["profile_hash"])
        self.assertEqual(original["effective"]["emissivity"],1.)
        self.assertEqual(modified["fields"]["emissivity"]["source"],"user override")
        self.assertEqual(s.profile(IDEAL),original)
        for changes in ({"emissivity":0},{"window_c":10},{"f":1.0}):
            with self.assertRaises(ValueError):
                s.profile(IDEAL,changes,"alternative")
        incomplete = s.profile(dict(IDEAL, emissivity=0))
        self.assertIsNone(incomplete["effective"]["emissivity"])
        self.assertIn("invalid recorded",incomplete["fields"]["emissivity"]["validation"])
        with self.assertRaisesRegex(ValueError,"MISSING_SETTINGS"):
            s.convert([[18109]],CAL,incomplete["effective"])
        out=s.compare_profiles([[4.,9.,np.nan,11.]],[[5.,0.,99.,np.nan]])
        np.testing.assert_array_equal(out["difference"], [[1.,-9.,np.nan,np.nan]])
        self.assertEqual(out["delta_median_c"],-4.)
        self.assertEqual(out["delta_mean_c"],-4.)
        self.assertEqual(out["valid_count"],2)


class RegionTests(unittest.TestCase):
    def test_native_statistics(self):
        a=np.array([[6.,1.,np.nan],[3.,5.,1.]])
        summary=s.stats(a)
        self.assertEqual((summary["min_x"],summary["min_y"]),(1,0))
        self.assertEqual((summary["max_x"],summary["max_y"]),(0,0))
        self.assertEqual(summary["valid_count"],5)
        self.assertEqual(summary["invalid_count"],1)
        self.assertEqual(summary["total_count"],6)
        self.assertEqual(summary["median_c"],3)
        self.assertAlmostEqual(summary["mean_c"],16/5)
        self.assertAlmostEqual(summary["sd_c"],math.sqrt(72/5-(16/5)**2))
        self.assertEqual(summary["p25_c"],1.)
        self.assertEqual(summary["p75_c"],5.)
        self.assertEqual(summary["iqr_c"],4.)
        self.assertAlmostEqual(summary["p95_c"],5.8)
        box={"kind":"rectangle","x0":2,"y0":0,"x1":3,"y1":2}
        roi=s.stats(a,s.region_mask(a.shape,box))
        self.assertEqual((roi["valid_count"],roi["mean_c"],roi["sd_c"]),(1,1.,0.))
        self.assertEqual(s.stats(a,np.zeros(a.shape,bool))["reason"],"EMPTY_REGION")
        self.assertEqual(s.stats(a,s.region_mask(a.shape,{"kind":"spot","x":2,"y":0}))["reason"],"NO_VALID_PIXELS")
        with self.assertRaises(ValueError):
            s.region_mask(a.shape,dict(box,x1=4))

    def test_polygon_centres_templates(self):
        region={"kind":"polygon","points":[[0,0],[3,0],[0,3]]}
        mask=s.region_mask((3,4),region)
        np.testing.assert_array_equal(mask,[[1,1,1,0],[1,1,0,0],[1,0,0,0]])
        template=s.region_template((3,4),[region])
        self.assertEqual(s.restore_template(template,(3,4)),[region])
        for shape,orientation in [((4,3),s.ORIENTATION),((3,4),"rotated")]:
            with self.assertRaises(ValueError):
                s.restore_template(template,shape,orientation)
        template["entries"][0]["mask_row_major_packed_base64"]="AA=="
        with self.assertRaises(ValueError):
            s.restore_template(template,(3,4))
