# Export data dictionary

All coordinates, masks, measurements and numerical temperature grids use the sensor array. Index as `grid[y,x]`, with origin at the top left. For standard AX8 geometry x runs from 0 through 79 and y from 0 through 59. RGB, display and thermal coordinates are independent. Distances are metres, temperatures are °C unless the tag or unit field specifies otherwise, humidity in a profile is percent, and digital counts are unsigned 16-bit integers. All CSVs use UTF-8. Scientific tables use comma separators and dot decimals. A missing scalar is an empty field. Missing matrix cells are `NaN`.

## Run tables

| File | Row unit and interpretation |
|---|---|
| `run.json` | Run UUID and dates, selected paths, inputs and SHA-256, auxiliary-input hashes, exact configuration, decoder and software versions, code fingerprint, checkpoints, stage counts and completion state. Source paths are private and local. |
| `manifest.csv` | One selected input occurrence. `occurrence_id` distinguishes repeated paths/content, `source_sha256` identifies exact bytes and `relative_path` is relative to the selected root. `duplicate_group` equals the full hash for repeated content. `output_path` is relative to the run. Capability states cover display, RGB, raw, calibration, conversion, geometry and reference. `container_grid_decoded` records complete container words. `sensor_counts_resolved` records established word interpretation. |
| `metadata.csv` | Common source fields, normalized as-recorded environmental inputs, capture-time candidates and independent capabilities for each occurrence. `lookup_*` columns come from the optional manual campaign table. `obs_id`, `point_id`, `session_id` and `image_id` come from an exact, unique pilot digest match. |
| `image_summary.csv` | One input and physical profile, including invalid profiles and failed files. `frame_*` statistics cover the full native array. `camera_first_box_mean_c` is a recomputed pixel mean in verified camera geometry. `reviewed_first_box_mean_c` is the reviewed overlay. `workbook_mean_c` preserves the workbook value. `profile_directory` is relative to the occurrence folder. |
| `measurements.csv` | One occurrence/profile/region. `source` distinguishes the frame, camera and user tools. `geometry` includes the region and original camera parameters. `selected_pixel_count` covers the mask before thermal validity filtering. `camera_reported_c` is reserved for a decoded camera reading. Unavailable readings remain empty. |
| `validation.csv`, `validation.html` | Rows carry the source, profile, reference provenance, comparisons or exclusion reason and evidence scope. For a first box, residual equals computed mean minus reviewed reference mean in °C. Stratification preserves ten diagnostic vs held-out evaluation hashes and tilde flags. Paired count, tolerance, justification and outcome distinguish coverage from agreement. Independent grids also have per-cell pairs, residual maps and plots. |
| `issues.csv` | Source, profile, product and reason for each failure or requested product omitted. A damaged image can fail while the rest of the batch finishes. |
| `checksums.csv` | Relative path and SHA-256 of every run artifact except this table itself. Run `python -m soilrob verify RUN_DIRECTORY` after copying results. |
| `image_summary_excel.csv` | Optional extra summary with a UTF-8 BOM and semicolon field separator. The scientific CSV and numeric grids retain their standard dialect. |

## Source and profile files

Each source lives in a separate occurrence directory. Its name combines the occurrence ID, a readable safe stem and a digest prefix. The full digest is authoritative. `record.json` holds the immutable per-occurrence results used to rebuild summary tables on resume.

| File | Contents |
|---|---|
| `metadata.json`, `exif.json`, optional `metadata_long.csv` | Numeric and formatted grouped tag readings, EXIF, original unit fields, camera/calibration records, payload hashes, decoder transformations and evidence. The long table uses view/group/tag/value/unit fields. EXIF tool filesystem values describe the extraction stream. Capture-time interpretation uses the separately preserved camera tags. |
| `display.png` | Full native camera presentation. Camera captions, palettes and overlays remain visible. |
| `embedded.*`, `visible_rgb.png` | Original embedded payload and a verified or explicitly mapped visible-light image if available. Role, dimensions and decoding are recorded in metadata. |
| `raw_payload.*`, `raw_original.bin` | Extracted thermal payload. If the reader exports ExifTool's TIFF wrapper, original FFF word bytes are also retained. |
| `raw_counts.tif` | Verified single-channel uint16 signal counts. With unresolved byte order, separately labelled `candidate_container_words.tif` and `candidate_swapped_words.tif` preserve the alternatives. |
| `profile.json`, `regions.json`, `region_*_mask.png` | Original and effective physical inputs, units and sources, method, profile hash, native orientation, geometry provenance and evidence. Region PNGs use 255 for included pixels and 0 elsewhere. |
| `grid_sidecar.json` | Travels with a grid. Contains source and profile hashes, native shape, orientation, unit, missing-data convention, reason-code legend, method, status and evidence. |
| `temperature_c.csv`, `temperature_c.tif`, `temperature_c.npy` | Headerless full-precision text matrix, single-channel float32 scientific TIFF and float64 NumPy array. Valid inputs retain native resolution and order. The TIFF has no assumed CRS, ground transform or invented GPS. |
| `valid_mask.png` | One uint8 reason code per native cell. 0 valid, 1 missing, 2 invalid Planck domain, 3 documented detector/saturation flag. Decoder-specific confirmation is required to identify saturation. |
| `pixels.csv` | Optional streamed long table with IDs, x, y, raw count, °C and mask reason. Missing temperatures are empty. Unresolved candidate words are excluded. |
| `difference_from_recorded_c.npy` | Alternative minus as-recorded temperature, in °C, using the common valid-pixel mask. The summary records the difference of the two means and the difference of the two medians on that mask. |
| `thermal.png`, `figure.png`, `figure.pdf`, `display_settings.json` | Native clean false-colour image, labelled figures and their display choices. Invalid pixels use cyan. Scale settings and clipped-pixel counts describe display only. |
| `independent/` | Replayed independent reference bundles for the matching image, profile, grid, geometry and method. Contains reference provenance, quantitative comparison and a local HTML report. |

`provisional/` contains computed products pending full native-grid agreement within a declared tolerance. `checked/` contains profiles with such an independently compared grid. `profiles/` contains source settings and region records when °C conversion is unavailable. Field accuracy remains a separate question.

## Statistics and time

`total_count` includes every native pixel selected by a region. `valid_count` counts finite temperatures, `invalid_count` the remainder. `valid_percent` is 100 × valid / total. `min_c`, `max_c`, `mean_c`, `median_c`, `sd_c`, `p05_c`, `p25_c`, `p75_c`, `p95_c` and `iqr_c` use unrounded valid values. SD is the population SD. Percentiles use linear interpolation. Extrema coordinates are the first tied position in row-major order. Empty regions and all-invalid regions have distinct reasons and missing statistics.

Time candidates have separate fields for filename time, ordinary EXIF, epoch, subsecond word, stored offset, interpreted local time, UTC candidate, timezone source and uncertainty. The as-recorded offset is retained. Historical lookup offsets remain separate from directly decoded times. No folder name establishes camera acquisition time.

## Run protection and replay

Input selection accepts repeated names and Unicode paths. The processing code opens input bytes for reading, writes into a fresh output directory for each run, and publishes completed image transactions by rename. Hashes, config, software and auxiliary evidence are checked during resume. An ordinary rerun creates a fresh ID. Interrupted or cancelled work can be resumed with unchanged inputs and configuration. Completed runs are immutable to the batch writer. Application data, private paths, original images, generated runs and local environments are excluded from project version control.

Directory data can be joined in R by `occurrence_id`, `source_sha256` and `profile_hash`. Join a campaign table only by the full `source_sha256`. Use the pilot `obs_id`, `session_id`, `point_id` and `image_id` for downstream research joins when present. [R example](read_grid.R) · [Manual mapping header](campaign_template.csv)
