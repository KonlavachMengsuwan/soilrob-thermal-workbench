# SoilRob radiometry and native-grid measurements

## Evidence and scope

Method identifier `soilrob-split-path-planck/1.0` denotes a float64 scene-signal inversion. The reader must identify uncorrected FLIR Planck counts, the file variant, and the pixel-word interpretation. Missing required coefficients, ambiguous words, temperature-linear encodings and unsupported correction modes block the calculation. The camera display and its palette are separate image products. See [reader notes](../soilrob/reader_notes.md) for the file-level evidence.

The two-segment atmospheric model follows the numerical equations in Thermimage. All physical parameters and camera-specific constants in production come from the file or a labelled user override. The external-window model assumes a nonreflecting, emitting window halfway between the camera and target. Applying a non-unity window transmission is experimental. The fitted atmospheric coefficients also have an empirical domain. Only data with independent reference agreement can establish equivalence for a specific setup. [Thermimage method](https://rdrr.io/cran/Thermimage/man/raw2temp.html), [reference equations](https://github.com/gtatters/Thermimage/blob/master/R/raw2temp.R), [FLIR measurement parameters](https://support.flir.com/docdownload/assets/web/2p5q/en-us/T505000.xml.html).

## Signal balance

Let `e` be emissivity, `w` external-window transmission, `d` total object distance in metres, `h` relative humidity in percent, and `a` atmospheric temperature in °C. With `w = 1` the optics do not attenuate or emit. In the supported FFF variant, temperatures are stored in kelvin and converted to °C once at intake. Raw humidity and its interpreted unit remain in metadata. Focus distance does not enter the calculation.

For each half-path, compute water-vapour factor `H` and transmission `t` from the recorded coefficients.

```text
H = (h / 100) exp(1.5587 + 0.06939 a − 0.00027816 a² + 0.00000068455 a³)
L = sqrt(d / 2)
t = X exp(−L (alpha1 + beta1 sqrt(H))) + (1−X) exp(−L (alpha2 + beta2 sqrt(H)))
```

Zero distance gives unity transmission. A path outside `0 < t <= 1` blocks the conversion. The reader retains the FFF temperature, humidity and window-state provenance under the camera information metadata.

Define the equivalent camera signal emitted by a blackbody at `u` °C as

```text
P(u) = R1 / (R2 (exp(B / (u + 273.15)) − F)) − O
```

Use signed `O` exactly as recorded. The object first emits and reflects, the first atmospheric segment attenuates and emits, the window transmits and emits, then the second segment attenuates and emits. In measured digital-count units,

```text
gain       = e t w t
background = (1−e) t w t P(reflected apparent °C)
           + (1−t) (w t + 1) P(atmospheric °C)
           + (1−w) t P(window °C)
S_object   = (observed − background) / gain
T_C        = B / ln(R1 / (R2 (S_object + O)) + F) − 273.15
```

Raw integer counts remain intact. Conversion masks a nonpositive offset-adjusted signal, invalid logarithm argument, missing sample or nonfinite result. The public conversion API also accepts a detector-invalid boolean mask when an independently documented detector flag is available. The AX8 reader currently has no verified per-pixel saturation flag. Minimum or maximum counts and colours do not identify saturation by themselves.

| Mask code | Meaning |
|---|---|
| 0 | Valid temperature |
| 1 | Missing or nonfinite raw sample |
| 2 | Invalid mathematical domain |
| 3 | Externally documented invalid or saturated detector sample |

The temperature grid uses NaN for every invalid sample. The PNG valid-mask file contains these integer codes. A profile stores per-input original and effective values, units, scope and source. Its SHA-256 covers name, effective settings and method version. Link it with the source digest and software record to identify the calculation. Profile sensitivity uses the common finite-pixel mask. The map is alternative minus as-recorded. The reported change in median subtracts the two medians computed on that common support.

## Native coordinates and statistics

Use `grid[y,x]`, with the top-left sensor pixel at `x=0, y=0`. Half-open rectangles include the starting row and column and exclude the ending row and column. For polygons, vertex coordinates refer to native pixel edges. A centre at `(x+0.5,y+0.5)` inside the even–odd polygon or on its boundary is selected. Spots select a single native pixel. Camera spot averaging requires independent verification before equivalence can be claimed. Each template includes shape, sensor orientation, geometry and a bit-packed, row-major copy of each mask.

Frame and region summaries use unrounded finite pixels. SD divides by the valid count. Percentiles use NumPy's linear interpolation at `(n−1)q`. Extrema ties select the first row-major occurrence. One valid pixel gives an SD of zero. Empty selections and entirely invalid selections have missing statistics and a reason. Fields for the whole frame and the first camera box stay distinct.

## Numerical checks

Two regression oracles were evaluated independently in R 4.4.0 with the upstream Thermimage function. The retrieved UTF-8 source had SHA-256 `2c1744363d8f36318d06955f1004dd98329e5277a9a6fd23d725e1b4850b8916`. The inputs below use the SC660 example coefficients from that source only inside the tests. The production calculation contains no default camera constants. [Thermimage source](https://github.com/gtatters/Thermimage/blob/master/R/raw2temp.R).

| Raw count | Emissivity | Distance m | Reflected °C | Air °C | Window °C | Window transmission | RH % | Expected °C |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 18109 | 1 | 0 | 20 | 20 | 20 | 1 | 50 | 23.624326499793597 |
| 18109 | 0.87 | 4 | 12 | 24 | 18 | 0.91 | 67 | 25.847275682119573 |

These are numerical regression checks for the stated equations. For a pilot file, an independent native grid from a compatible vendor decoder and identical physical settings can check decoding, orientation and conversion together. A correctly located camera box checks only its regional statistic. Physical field accuracy needs traceable reference temperatures observed under documented field conditions.

## Extending support

For a new variant, preserve its original payload and grouped tags. Document the encoding, native shape, orientation, byte order, measurement convention, environmental units and correction mode. Add a fixture with known asymmetric values and independent native counts or decoder reference readings bound to that source hash. Freeze variant recognition, evidence rules, measurement bounds and tolerance policy before examining the evaluation set. Keep a distinct method or reader version for a changed interpretation.
