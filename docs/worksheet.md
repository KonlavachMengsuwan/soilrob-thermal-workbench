# Check an independent reference

In the desktop workbench, select an image and a physical profile, open **Check against FLIR**, then open the independent comparison dialog. Its header shows the selected original SHA-256, active profile SHA-256 and conversion version.

## Native-grid CSV

1. In the reference software, open that exact original. Verify the physical settings, sensor orientation and native pixel dimensions. Record the software edition and version.
2. Select the CSV, specify its units, separators, header rows, label columns and missing-value tokens. The importer supports degrees Celsius, kelvin and degrees Fahrenheit. It converts reference values to °C once. Set the actual half-open bounds for a region export.
3. Use **Preview reference** to inspect the skipped headers, top-left values, origin, dimensions and missing count. Confirm the top-left sensor origin, x to the right, and y down. Supply the reference original's SHA-256 and the reference settings. A cropped CSV needs an explicitly located extent.
4. An optional tolerance is a predeclared maximum absolute difference in °C across paired cells. Record its justification before interpreting agreement. With no tolerance, results are descriptive.
5. Use **Compare**, then **Save report** to create a fresh check folder. The report includes the signed residual map, scatterplot, coordinates of the largest error and missingness on both sides. The CSV pairs retain original sensor coordinates. The output also records the source, profile, reference CSV and computed-grid digests.

A matching shape alone cannot verify orientation. Inspect asymmetrically placed locations and multiple scenes. A repeated check uses the current input and profile. Previously exported checks remain tied to their recorded data.

## Spot and box worksheet

Select **Spot and box worksheet**, then **Save blank worksheet**. Duplicate the column headings only once. Enter one observed measurement per row. Use a central point, several near-corner positions, a high-gradient location and at least one box. Repeat on multiple images. In the reference application confirm whether a displayed spot is a single pixel or an average.

| Column | Entry |
|---|---|
| source_sha256, profile_hash | Full 64-character source and effective-profile digests |
| software, software_version | The program and version that produced the independent reading |
| settings | The physical settings used by the independent program, or an identifier tied to a preserved settings record |
| settings_equivalent | Enter `yes` after confirming the independent and computed physical settings match |
| orientation | Enter `native` after verifying top-left sensor origin, x right and y down |
| reference_type | `spot` or `box` |
| x0, y0 | Zero-based pixel indices for a single-pixel spot, or top-left corner of a rectangle |
| x1, y1 | For a box, first excluded column and row. Leave both blank for a spot |
| statistic | `single_pixel` for a spot. For a box choose `mean`, `median`, `min` or `max` |
| value, unit | The reading and its unit. Use `C`, `K` or `F` |
| display_resolution | Positive temperature increment in the reference unit, such as 0.1 |
| operator_notes, date | Record the operator, screenshot identifier, visible flags, uncertainties and observation date |

Record a point in the display's 640 × 480 coordinates only after the reference program establishes its native coordinate mapping. The worksheet expects thermal coordinates. Box means from the pilot CSV have a separate digest-matched workflow. That lookup contains no box extents.

## Reading the comparison

Signed difference means computed minus reference in °C. MAE averages absolute paired differences. RMSE is the square root of the average squared paired difference. The largest-error coordinate uses the first row-major tie. Missing values are excluded from paired metrics and counted separately. Missingness mismatches are reported even when every paired value meets tolerance. Display agreement rounds to the supplied increment with decimal half-ties away from zero. The actual firmware's tie rule remains unverified.

**Box checked** denotes a comparison at the specified box statistic. **Selected pixels checked** denotes identified sample locations or an extent smaller than the full frame. **Grid checked** requires a full native extent, matching finite masks and at least one paired location. **Discrepancy** requires a stated tolerance exceeded by a paired value. Evidence coverage and the comparison outcome are separate fields. Field accuracy stays unassessed.
