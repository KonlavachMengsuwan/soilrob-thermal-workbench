# Verification record · 12 December 2026

SoilRob Thermal Workbench 1.0.0 was installed and exercised on Windows 11 x64 with Python 3.12.16, PySide6 6.12.1 and ExifTool 13.68. A fresh project-local installation also succeeded in a path containing a space and a non-ASCII character. Dependency checks, desktop startup, grouped metadata extraction and a three-JPEG batch completed there. The native Windows workbench was opened at 1440 × 900. Offscreen tests exercised the same controls and workers. A second launch requires only Start.cmd.

## Input and output checks

| Set | Available inputs | Decoded camera displays | Complete 16-bit container grids | Resolved count grids | As-recorded °C grids | Independent temperature coverage |
|---|---:|---:|---:|---:|---:|---|
| SoilRob diagnostic set | 0 of 10 | 0 | 0 | 0 | 0 | 0 of 10 first boxes compared |
| SoilRob evaluation set | 0 of 129 | 0 | 0 | 0 | 0 | 0 of 129 first boxes compared |
| Public non-pilot AX8 example | 1 | 1 | 1 | 0 | 0 | No temperature reference |
| Labelled synthetic demo | 3 | 3 | 2 | 2 | 2 | All 4,800 locations of one generated scene compared with R |

The locally supplied pilot lookup contained 139 unique image digests, five flagged overlay readings and two corrected workbook entries. Each reviewed temperature refers to the first camera box. The original pilot JPEGs were unavailable. The public AX8 example had a different digest and the report left all 139 pilot references unused.

The real public example contained a 640 × 480 display, a complete 80 × 60 PNG thermal payload and a 640 × 480 embedded JPEG. The reader retained both possible word interpretations, the opaque camera measurement record and the optical-role uncertainty. Its export had 21 verified artifacts and zero °C products. Details include the file digest, recorded raw median evidence and image provenance. [Reader audit](../soilrob/reader_notes.md)

The synthetic batch contained one split-APP1 PNG payload, one uncompressed word payload independently decoded through ExifTool's TIFF wrapper, and one display-only JPEG. Both radiometric files had 4,800 known asymmetric counts each. The two profiles yielded four provisional numerical grids. All 94 exported artifacts in the demonstration run verified. All three source digests remained unchanged. For the first synthetic JPEG, the whole-frame mean was 17.46788937 °C, the whole-frame median 16.33071992 °C and the first camera box mean 14.16507350 °C.

## Independent numerical comparison

R 4.4.0 generated the synthetic count pattern by native coordinate and evaluated Thermimage's `raw2temp.R` independently with the generator's binary32 physical inputs and calibration. The R script reads neither an exported SoilRob temperature grid nor decoded counts. The workbench then compared the R CSV with the as-recorded NumPy export. Observed differences use °C and the sign computed minus R.

| Paired cells | Missing in either | Mean difference | MAE | RMSE | Largest absolute difference | First tied maximum at x, y |
|---:|---:|---:|---:|---:|---:|---|
| 4,800 | 0 | −8.53 × 10⁻¹⁶ | 7.91 × 10⁻¹⁵ | 2.12 × 10⁻¹⁴ | 5.68 × 10⁻¹⁴ | 6, 0 |

This tests software agreement for the declared model and supported synthetic file variant. No scientific tolerance was specified for the pilot. The synthetic comparison is descriptive. Field accuracy remains unassessed. To reproduce the reference, use the local R script and a reviewed copy of `raw2temp.R` with SHA-256 `2c1744363d8f36318d06955f1004dd98329e5277a9a6fd23d725e1b4850b8916`. Run `Rscript --vanilla docs/verify_synthetic.R raw2temp.R new_reference.csv`. The separate regression suite also includes independent ideal and corrected-window R examples. [Synthetic R fixture](verify_synthetic.R) · [Scientific method](science.md) · [Upstream R implementation](https://github.com/gtatters/Thermimage/blob/master/R/raw2temp.R)

## Automated checks

**40 tests and 25 subtests passed** on Windows. The suite exercised JPEG/FFF segmentation and bounds, byte-order and orientation fixtures, real ExifTool calls, missing backend and metadata, camera and user geometry, physical units, invalid samples, reference joins, profile changes, GUI/CLI parity, native cursor mapping, ROI templates, duplicate content, Unicode paths, TIFF/NumPy/CSV readback, cancellation, tamper detection and recovery after an interrupted image transaction. Section-specific checks cover proof that a box comparison cannot validate an entire grid and that stale evidence cannot promote an unchecked profile. Windows rename retries were exercised during export and comparison-bundle testing.

Re-run the suite from the installed project folder with `.\.venv\Scripts\python.exe -m pytest -q`. The optional ExifTool integration case requires an installed backend. Run `python -m soilrob verify` on a specific exported run to verify its artifacts.

## Evidence still needed for the pilot

| Question | Smallest useful next evidence |
|---|---|
| Does the actual pilot use this supported container and encoding? | The first original diagnostic JPEG, verified by its full digest. A new encoding needs its own identified signal representation and independently known values. |
| Which word order and native orientation are correct? | For the supported PNG variant, independent raw digital counts at three distinct, non-collinear positions that discriminate byte order and orientation. Some scenes require additional positions or a full native count grid. This verification is bound to the exact source. |
| Is the first box comparable? | The identified saved tool, verified native bounds and inclusion convention, plus confirmation of local physical settings. The reader accepts a per-source geometry record with reference software, operator and provenance. |
| Does raw-to-°C conversion agree with the reference software? | A vendor grid for the same source, settings and native extent. An asymmetric worksheet of known spots and a box checks those measurements if a grid is unavailable. Agree a tolerance and its scientific justification before interpreting pass/fail. |
| Is the embedded asset visible-light RGB? | Review its optical role for the source, or supply an explicitly mapped visible companion. An embedded colour JPEG alone establishes neither optical role nor registration. |
| Is absolute field temperature accurate? | A traceable physical temperature reference observed under documented conditions appropriate to the target, emissivity, atmosphere and optics. |
| Which capture-time interpretation is correct? | An independently dated event or contemporaneous camera clock/configuration record, ideally for both offset groups. The application preserves all candidates. |

The historical observations of 16 sessions, record-length variation, point labels and timezone groups remain checks for matching originals. None has been re-established from the pilot JPEGs in this delivery.
