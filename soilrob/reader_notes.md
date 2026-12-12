# JPEG and FLIR reader

Reader revision `soilrob-fff/1.0` supports still JPEGs with FLIR APP1 chunks and a bounded FFF directory. It opens each selected path for binary reading, hashes its contents and supplies the same bytes to all decoders. It enforces a 48 MiB input limit, a 16 million pixel decode limit, a 4,096-entry directory limit and a 16-second timeout per ExifTool process. Data processing needs no network. Unknown record types remain indexed with offsets, lengths, versions and SHA-256. Full measurement record bytes are retained as base64 in metadata. Changing the reader requires a fresh run or a version-compatible resume.

## What the backend does

ExifTool 13.68 was exercised on Windows with grouped numeric and formatted JSON and separate binary image requests. The application adds group family 0 to `-G1:4` so APP1, EXIF and MakerNotes groups stay identifiable. Both views keep instance numbers. The local FFF reader verifies marker numbering, record bounds, overlapping ranges and dimensions, checks PNG data and compares the embedded bytes with ExifTool output. It independently reads camera inputs, including signed Planck O. Unverified or malformed structures block dependent products and appear in issues. If ExifTool is unavailable, the native path can still recover supported records and Pillow EXIF. The ExifTool diagnostics field records this reduced metadata coverage. Streams and rendered screenshots can contain only the camera display. [ExifTool FLIR record definitions](https://github.com/exiftool/exiftool/blob/13.68/lib/Image/ExifTool/FLIR.pm) · [FLIR on AX8 streams and alarm JPEGs](https://www.flir.com/en-gb/support/instruments2/is-it-possible-to-view-the-radiometric-stream-of-the-flir-ax8/)

The numeric ExifTool humidity value on the public AX8 example was 0.5. Its formatted value was 50.0%. The FFF reader uses the stored field directly. Values from 0 to 1 follow the fraction convention, and values greater than 2 through 100 follow ExifTool's alternate stored-percent convention. Values in the gap are ambiguous. A sub-1% value recorded by a device using percentage storage would need separate documentation. Each normalized value has its original field in `camera_info`. The reader converts stored kelvin values to °C once, reads distance from FFF ObjectDistance and records effective window state from transmission. Unit transmission has no physical window-emission correction. Missing fields are left absent. Firmware, serial, calibration, recorded limits and grouped tags are retained where present. [ExifTool CameraInfo source](https://github.com/exiftool/exiftool/blob/13.68/lib/Image/ExifTool/FLIR.pm)

The display is the full JPEG pixel raster as encoded. EXIF orientation remains metadata. Thermal array index order is `[y,x]` with the origin at top left. The reader applies no orientation transform or image registration. For a three-channel PNG in an EmbeddedImage record it reinterprets the three stored channels as Y, Cb and Cr before converting to RGB. For an embedded JPEG, Pillow decodes its colour encoding. Image content and optical role are independent. Unconfirmed embedded assets retain their bytes, size, mode, decoded colour interpretation and a preview. An explicit visible companion mapping stores the chosen photo's SHA-256. [ExifTool embedded image notes](https://github.com/exiftool/exiftool/blob/13.68/lib/Image/ExifTool/FLIR.pm)

Use the existing visible companion mapping for either a separately identified image or a reviewed embedded-layer declaration. For the latter, save a JSON object with `schema: 1`, `role: "visible-light"`, `source_sha256`, `embedded_sha256`, `operator`, `checked_date`, `software`, `version` and `basis`. The two digests must match the source JPEG and its embedded payload. Record how you established that the embedded view comes from the optical camera. The workbench exports the reviewed layer with its native resolution, colour transform and review provenance. For external TIFF companions the reader accepts single-page uncompressed strips of up to 16 bits per sample and four channels. It checks TIFF field lengths, offsets, dimensions and depth before pixel decoding.

## Count decoding and evidence

| Source | Count interpretation | Temperature eligibility |
|---|---|---|
| Little-endian uncompressed FFF RawData subtype 1 | Record marker, dimensions and exact byte length define row-major uint16 words. If ExifTool wraps the bytes in TIFF, TIFF-decoded counts must match the directly decoded words exactly. The manifest distinguishes original bytes from the wrapper. | Requires compatible AX8 model, 80 × 60 geometry, camera record, calibration and physical settings. Export remains provisional pending independent temperature checks. |
| AX8 FFF v100, subtype 3 RawData v101, little-endian RawData header and 80 × 60 grayscale uint16 PNG | Decode PNG once. Preserve unmodified and swapped word candidates. The only proposed correction for this variant is one word-byte swap. | An exact, independently sourced native-count check against this digest is required to activate the fixed rule. Contradictions or missing evidence keep °C blocked. |
| Labelled synthetic demo PNG | The declared fixture's asymmetric generator grid must match all 4,800 corrected counts. | Exercises conversion and export on synthetic data. |
| Other PNG variants | Retain complete original payload and decoded word candidates whenever the native plane can be read. | Byte order or encoding unresolved. |

No file is selected for swapping by optimizing its temperatures or its reference-box residual. A stored range and median provide diagnostics. Whole-frame statistics cannot establish spatial orientation. For real AX8 stills, the v1 Planck-signal gate requires FFF v100, RawData v101, little-endian camera record subtype 1 v115 declaring FLIR AX8, and a little-endian 80 × 60 RawData header. Other record versions can retain directly interpretable count products while temperature equivalence is investigated. The stored camera clip and saturation temperatures are camera-range fields. A per-pixel detector saturation flag has yet to be verified for this variant. The native mask distinguishes absent samples and undefined mathematics, and the raw metadata records saturation as unassessed. Extending to another camera, temperature-linear payload or FFF variant requires independent evidence for encoding, orientation and calibration. [ExifTool discussion of FLIR RawData](https://github.com/exiftool/exiftool/blob/13.68/lib/Image/ExifTool/FLIR.pm) · [FLIR AX8 specifications](https://www.flir.com/products/ax8-automation/)

### Public AX8 check

An AX8 example from FlirImageExtractor, commit `abf48d359fddd42c3165bc6cd6caac2ad8304853`, SHA-256 `6cb40ab3967ca890fc90b2f4a53e6c4974d1865b4274f15fc8710da684591409`, was read during development. This camera file is independent of the SoilRob pilot. Upstream makes the image available in its repository. It is omitted from this distribution. [Public AX8 test file](https://github.com/nationaldronesau/FlirImageExtractor/blob/abf48d359fddd42c3165bc6cd6caac2ad8304853/examples/ax8.jpg)

| Observation | Result |
|---|---|
| Envelope | FFF v100, little-endian RawData subtype 3 v101, CameraInfo subtype 1 v115, camera firmware 30.0.0 |
| Decoded layers | 640 × 480 display JPEG, 3,761-byte PNG holding 80 × 60 samples, 19,496-byte 640 × 480 embedded JPEG of unconfirmed optical role |
| Container word min / median / max | 18,241 / 43,841 / 60,481 |
| Swapped word min / median / max | 16,711 / 16,811 / 16,876 |
| Recorded raw range bounds / median tag | 8,556 to 59,303 / 16,804 |
| Decision | Only the swapped range brackets the recorded median. A count-by-count independent reference was unavailable. The reader withheld °C. |
| Measurement evidence | A 60-byte camera measurement record with an unsupported layout was retained byte-for-byte. The reader withheld inferred geometry. |

The two synthetic FFF files exercise split APP1, direct uncompressed words or the PNG swap, signed O, differing environmental temperatures and asymmetric native positions. ExifTool's TIFF wrapper and original Python word decoding agreed on every synthetic count. Asymmetric corner values in row-major corner order were 14,300, 15,916, 14,713 and 15,034. Synthetic means demonstrate calculation and export only.

### Import independent count evidence

Save UTF-8 JSON with `schema` equal to 1, the full `source_sha256`, `orientation` equal to `native-top-left`, `unit` equal to `digital counts`, and the decoder's `software` and `version`. Include either `counts` as an array of arrays holding the complete row-major native unsigned integer grid or `samples` as a list of objects with integer `x`, `y` and `count`. Obtain the counts independently from a compatible vendor decoder or other verified source. Using the workbench's candidate TIFFs as the reference would be circular.

For the smaller check, supply at least three distinct, non-collinear asymmetric locations. The counts must distinguish the fixed correction from unswapped words, either axis flip, both flips and a transposed row sequence. All supplied counts must agree exactly. If the scene is too uniform, add a point in a gradient or supply the complete grid. Record the evidence path under `raw_references[source_sha256]` in run settings. Accepted evidence has a digest, sample count and scope in metadata. It validates count interpretation at the specified locations. Temperature-equivalence checks use their own reference, profile, tolerance and scope.

### Verify the first camera box

Open the original in compatible reference software and inspect the first saved box, position, native extent, coordinate origin, pixel inclusion and local physical settings. Record the source image SHA-256 and the original camera tool ID and measurement record SHA-256 from the workbench. Use a vendor tool export or direct measurements to verify the box. A reference mean, screenshot bounds in the camera display or a fitted rectangle cannot supply this geometry.

The following is a field example. Replace the illustrative coordinates, labels, versions and identifiers with the actual independent observations.

```json
{
  "schema": 1,
  "source_sha256": "<64 lowercase hexadecimal characters>",
  "source_tool_id": "Meas1",
  "record_sha256": "<SHA-256 of the original FFF measurement record>",
  "software": "<reference program>",
  "version": "<version>",
  "operator": "<operator>",
  "checked_date": "<YYYY-MM-DD>",
  "verification_notes": "<how native bounds, box identity, inclusive/exclusive edges and local settings were checked>",
  "orientation": "native-top-left",
  "native_shape": [60, 80],
  "verified_label": "Box 1",
  "first_box_confirmed": true,
  "local_settings_equivalent": true,
  "bounds_xyxy_half_open": [7, 9, 24, 18]
}
```

Set `local_settings_equivalent` to false if they differ or remain uncertain. The region can then be inspected, with camera-reference agreement withheld. Add the file under `camera_geometry[source_sha256]` in run settings. Bounds must fall inside the exact native grid. A decoded tool must have matching bounds and label. For an opaque record use its retained `Record-…` ID and digest. An external verified first-box entry is then added alongside the preserved record. A conflicting first-box identity or evidence from another file is rejected. This evidence applies only to its source digest.

## Candidate package evaluation

FlirImageExtractor 1.5.11 (MIT) lists the AX8 among tested cameras. Its Python package declares OpenCV, keyring, requests, Pillow below 11, Matplotlib, NumPy, logging packages, Sphinx and tqdm. Inspection of the published source distribution showed that the ExifTool extraction branch reads a Pillow/NumPy thermal array, has a byte-swap switch initially true for PNG, uses SubjectDistance with a default of one metre, and implements a raw2temp function with fallback calibration and environmental constants. The thermal extraction branch has no independent native-coordinate calibration check. These conventions differ from the per-file FFF object distance, mandatory calibration and digest-bound count checks used here. The workbench does not depend on this package. The public AX8 was used for container and count-candidate diagnostics. The candidate package was source-reviewed rather than installed or used as an independent vendor numerical oracle. [Published package and license](https://pypi.org/project/flirimageextractor/1.5.11/) · [Upstream source](https://github.com/nationaldronesau/FlirImageExtractor)
