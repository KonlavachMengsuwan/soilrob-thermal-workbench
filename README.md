# SoilRob Thermal Workbench

SoilRob Thermal Workbench turns a supported FLIR AX8 radiometric JPEG into a temperature grid for soil research. A researcher can see which pixels contributed to a reported soil surface temperature, inspect their distribution and reproduce the measurement from the original camera file.

The Windows app opens the original JPEG read-only, extracts its thermal signal, and uses the recorded calibration and environmental settings to calculate °C on the native sensor grid. Whole-frame statistics, camera boxes and user-drawn regions have separate measurements. Each export records the source file's SHA-256 digest, the physical settings and the conversion version, so a table in R can be traced back to the image and pixels that produced it.

![Windows workbench showing an 80 × 60 synthetic temperature map with Box 1 outlined, a spot marker and a whole-frame histogram](docs/figures/synthetic-workbench.png)

*Figure 1. In this synthetic scene, the median across all 4,800 pixels is 16.33 °C. The outlined Box 1 has a mean of 14.17 °C in the measurement export. Both values describe the same frame and answer different measurement questions.*

## Check the temperature calculation

For one synthetic scene with known counts and calibration, an independent R script regenerated the detector counts and calculated temperatures with Thermimage. All **4,800 native pixel positions** were paired. The largest absolute difference between the workbench and R was **5.68 × 10⁻¹⁴ °C**. [Reproducible R example](docs/verify_synthetic.R) · [Verification record](docs/verification.md)

![Workbench temperatures plotted against R reference values beside a residual map on the native sensor grid](docs/figures/synthetic-r-comparison.png)

*Figure 2. Each point on the left pairs the workbench and R temperatures for one pixel. The map on the right shows their difference, calculated as workbench minus R, at the same sensor coordinates. Its colour scale is in units of 10⁻¹⁴ °C.*

The synthetic comparison checks the numerical implementation. On a separate public AX8 JPEG, the reader recovered the embedded thermal plane and withheld °C values because pixel byte order was unresolved. **Agreement with the SoilRob pilot and absolute field accuracy remain unassessed.** The original pilot JPEGs were unavailable for comparison with the reviewed camera-box readings. [Reader audit](soilrob/reader_notes.md)

## Install and try the demo on Windows

1. Clone or extract the project to a writable local folder outside your research inputs. Install **64-bit Python 3.12** with the Windows Python launcher. [Python for Windows](https://www.python.org/downloads/windows/)
2. Double-click **Install.cmd**. It creates `.venv` inside the project, installs the tested dependency lock and runs dependency and Qt startup checks. Installation requires internet access or a local wheelhouse. For a specific interpreter, run `.\Install.ps1 -Python 'C:\path to Python\python.exe'` in PowerShell.
3. For full grouped metadata, run the optional command below from the extracted directory. It installs ExifTool 13.68 locally and verifies the downloaded Windows archive against its published SHA-256. You can also select your own executable in **File → Diagnostics**. Keep the executable beside its companion directory. [ExifTool installation](https://exiftool.org/install.html) · [Release checksums](https://exiftool.org/checksums-13.68.txt)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\InstallExifTool.ps1
```

After installation, double-click **Demo.cmd** to generate and open the three labelled example JPEGs. Select the first image and choose **Temperature** in the viewer to explore Figure 1. Open **Measure** to inspect Box 1. For your own images, double-click **Start.cmd**. Processing runs offline.

The native reader and ordinary JPEG/EXIF viewer also work with ExifTool absent. The diagnostics screen identifies the active backend. An offline installation can use wheels downloaded on a connected Windows x64 Python 3.12 machine with `python -m pip download --only-binary=:all: -r requirements.lock -d wheels`. Transfer that folder and run `.\Install.ps1 -Wheelhouse .\wheels`. Install the optional ExifTool distribution separately.

## Process a campaign

1. Select **Add folder…** and choose the original JPEG directory. Select **Include subfolders** first for nested sessions. **Add files…** also accepts one or multiple JPEGs. Filters show duplicates, blocked conversion, missing RGB and failed displays.
2. Select a thumbnail. Choose the camera display, embedded preview, visible RGB, counts or temperature. Cursor readings on a thermal plane use native coordinates. **Side by side** gives each view its own camera coordinates. **File → Diagnostics** shows dependency status.
3. Keep **As recorded**, or preview and apply a named physical override under **Profile**. Save settings to a new JSON file for reuse. The original profile stays available. **Measure** supports camera tools, points, rectangles, polygons and native-grid templates.
4. If you have the optional SoilRob pilot reference CSV, open **Check against FLIR → Open first-box reference CSV…** and select your local copy. The app matches images by full digest. Verify native counts, first-box geometry and local settings before comparing the computed box mean with a reviewed reading. The pilot has ten diagnostic cases and 129 held-out cases. Enter the freeze note documenting the fixed comparison criteria before evaluating the held-out cases.
5. Under **Export**, choose a separate results directory and **Research data**. Review the counts and skipped items, select **Export batch**, then **Open results folder**. Each export creates a unique run. **Everything available** adds figures, PDF, long pixel data and an Excel-friendly summary. **Inspect only** still writes a traceable inventory and summaries.
6. Start with `manifest.csv`, `image_summary.csv`, `issues.csv` and `validation.html`. Numerical grids include a sidecar, source and profile digests, conversion version, unit and mask legend. A full grid that agrees with an independent reference under a documented tolerance is identified separately from provisional results.

For an independent grid or spot/box comparison, open **Check → Independent grid or worksheet…**. Preview the delimiter, decimal symbol, extent, coordinates, units and missing values before comparing. If a viewer cannot export digital counts, its °C grid can check the final conversion after count decoding has been established. A displayed box mean alone cannot resolve word order. The worksheet describes the minimum information to record. [Independent validation guide](docs/worksheet.md) · [Reader evidence formats](soilrob/reader_notes.md)

## Command line

Run from the program folder in PowerShell. Substitute your own input and output paths in the examples.

```powershell
$python = '.\.venv\Scripts\python.exe'
& $python -m soilrob diagnostics
& $python -m soilrob demo '.\my_demo\inputs'
& $python -m soilrob scan '.\my_demo\inputs'
& $python -m soilrob process '.\my_demo\inputs' -o '.\my_demo\runs' --preset 'Research data'
& $python -m soilrob references 'D:\Campaign QA\AX8_Box1_References.csv'
& $python -m soilrob validate 'D:\Camera originals' --recursive --references 'D:\Campaign QA\AX8_Box1_References.csv' --subset diagnostic -o 'D:\Thermal results'
& $python -m soilrob process 'D:\Camera originals' --recursive --config '.\docs\batch.example.json' -o 'D:\Thermal results'
& $python -m soilrob verify 'D:\Thermal results\<run folder>'
& $python -m soilrob resume 'D:\Thermal results\<cancelled run folder>'
& $python -m soilrob worksheet-template '.\new_worksheet.csv'
& $python -m soilrob grid-check --help
& $python -m pytest -q
```

`scan` only reads the selected inputs and prints per-file JSON. `validate` uses the same pipeline as the GUI. A deliberate holdout evaluation uses `--subset evaluation --freeze-note '…'` with your actual decoder version and comparison criteria. Set `--tolerance` with `--justification` to apply a declared tolerance. Command-line exit code 2 for processing indicates a completed run with failed files. Per-product exclusions have reasons in `issues.csv`.

For CLI independent checks, select a checksummed `temperature_c.npy`, the external CSV and a separate output directory. With `grid-check`, also supply `--unit C` and `--context reference_context.json`. Its keys are `source_sha256`, `profile_hash`, `software`, `software_version`, `settings`, `settings_equivalent` (confirmed true) and `orientation` (`native`). Set `--extent X0 Y0 X1 Y1` for a cropped grid. `worksheet-check` reads each row's own reference context. Neither operation modifies an existing export.

## Interpreting a result

| State | Interpretation and next step |
|---|---|
| `NO_THERMAL_PAYLOAD` | Display is available on an ordinary JPEG. Locate a radiometric still from the camera for counts. |
| `DECODER_MISSING` | Read diagnostics. Installing ExifTool enables grouped metadata and an independent extraction path. |
| `RGB_UNCONFIRMED` | An embedded colour rendition may be available. Review its optical role or map a separate visible companion. |
| `BYTE_ORDER_UNRESOLVED` | The extracted 16-bit plane may be complete. Candidate count TIFFs preserve both interpretations. Independent native counts can verify the fixed rule for a supported source. |
| `MISSING_CALIBRATION` or unsupported encoding | Preserve the payload, settings and other available products. A compatible, evidenced signal model is required for °C. |
| Provisional | The calculation has a supported decoding path. Check its evidence and scope. A box or selected points cover only those measurements. |
| Grid checked | An independent native grid was compared. Check paired count, missingness, tolerance, residuals and outcome. Field accuracy requires separate physical evidence. |

The method notes document the radiometric equations and their assumptions. The data dictionary and R example accompany the research exports. [Scientific method](docs/science.md) · [Data dictionary](docs/data_dictionary.md) · [R readback example](docs/read_grid.R) · [Third-party notices](docs/licenses.md)
