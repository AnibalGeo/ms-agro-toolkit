# ms-agro-toolkit

Turns a drone orthomosaic (multispectral or RGB) into vegetation-index maps,
colorized renders and management-zone polygons. A CLI engine does the work; a
desktop GUI (tkinter) only writes a project config and launches that engine.

## Architecture — files combine

| File | Role |
|---|---|
| `drones/*.yaml` | **Sensor profile.** Bands and their order in the exported mosaic, which indices are computable, sensor data for GSD. |
| `configs/*.yaml` | **Project.** Orthomosaic path, drone profile, source (`multispectral` \| `rgb`), active indices, zone mode, optional per-index thresholds, `min_area_m2`, flight height, output folder. |
| `project_setup.py` | **Shared logic** (CLI + GUI): index metadata (required bands + short descriptor), drone-profile loading, mosaic reading (real pixel → name suffix), config build/validate/write. Single validation gate, so CLI and GUI cannot diverge. |
| `run_indices.py` | **Engine.** Reads both YAMLs, validates via `project_setup`, generates. Holds the formulas — and nothing else does. |
| `agro_gui.py` | **GUI.** Writes the config and runs the engine as a subprocess. No formulas, no band positions, no index logic. |
| `lanzar_agro.bat` | Launcher: activates the conda env named in `environment.yml`, then opens the GUI. |

Golden rule: the code contains no band positions, availability rules or
project paths. The drone profile says what is *possible*; the config says
what is *requested*. If a config asks for an index the profile does not list
under `indices_available` for the chosen source, the run fails with a clear
error before any processing.

## Usage

```bash
conda env create -f environment.yml
conda activate ms-agro-toolkit
python run_indices.py configs/my_field.yaml            # generate
python run_indices.py configs/my_field.yaml --dry-run  # validate + list outputs, touch nothing
```

### GUI

Double-click `lanzar_agro.bat` (or `python agro_gui.py` inside the env). Three
zones: **project** (tabs: drone / input / indices / zones), **execution**
(dry-run, generate, cancel) and a live **log**.

- The **Indices** tab lists *only* what the loaded drone profile declares under
  `indices_available` for the chosen source — pick `rgb` on the Mavic 3M and the
  red-edge indices (NDRE, LCI, CI-RE, MCARI) are simply not there.
- Loading an existing config from the dropdown repopulates every tab (edit mode).
- Saving validates through the same gate the CLI uses (`project_setup.validate_project`):
  readable mosaic, requested indices ⊆ the profile's `indices_available`, thresholds
  strictly increasing.
- The engine runs as a subprocess with output streamed live (the window never
  freezes); **Cancel** kills the whole process tree. Green = exit 0, amber =
  finished with `[WARN]`, red = failure.

Outputs per active index (name suffix `<mosaic>_<INDEX>_<Ncm>`, where N is
the mosaic's **real pixel size** read from the GeoTIFF transform — the name
describes what the file *is*):

1. `*.tif` — float32 index raster, same grid/CRS/extent as the mosaic
2. `*_color.tif` — RGBA render (RdYlGn), transparent where no data
3. `*_zonas.gpkg` — dissolved zone polygons with label and area (ha)

Plus `reporte_indices.md` (absolute statistics, % area per zone, GSD) and
`manifest.json` (library versions, config hash, GSD, generated indices).
Mosaics are processed in windows, so multi-GB files are fine. The valid-data
mask excludes nodata, all-zero pixels (DJI fill) and alpha-band transparency.

## Indices

| Index | Formula | What it measures | Typical crop use |
|---|---|---|---|
| NDVI | (NIR−R)/(NIR+R) | General canopy vigor / green biomass | Season-long vigor mapping in most crops |
| NDRE | (NIR−RE)/(NIR+RE) | Chlorophyll / nitrogen status | Late-season N in cereals, maize; dense canopies where NDVI saturates |
| GNDVI | (NIR−G)/(NIR+G) | Canopy vigor, less saturation than NDVI | Mid/late season monitoring, irrigation zones |
| OSAVI | 1.16·(NIR−R)/(NIR+R+0.16) | Vigor with soil-background correction | Row crops and early stages with exposed soil |
| LCI | (NIR−RE)/(NIR+R) | Leaf chlorophyll content | Orchards, vineyards; nutrition follow-up |
| CI-RE | (NIR/RE)−1 | Chlorophyll (red-edge index) | N management in maize, wheat |
| MCARI | ((RE−R)−0.2·(RE−G))·(RE/R) | Chlorophyll variation, soil-resistant | Stress detection with heterogeneous background |
| NDWI-G | (G−NIR)/(G+NIR) | Water / canopy moisture proxy | Irrigation issues, waterlogging |
| TGI | −0.5·(190·(R−G)−120·(R−B)) | Chlorophyll from RGB only | RGB-only flights; quick vigor scouting |
| ExG | 2·G−R−B | Green fraction from RGB only | Vegetation/soil separation, weed pressure |

TGI and ExG are only available with `source: rgb`. The multispectral indices
use no blue band (the Mavic 3M MS sensor has none).

## Zones are relative — read this

By default zones are **quartiles of this field** (p25/p50/p75 →
`bajo/medio/alto/muy_alto`): they show *internal variability*, not absolute
crop condition. A uniformly poor field will still show a "muy_alto" zone.
Use the absolute index values in `reporte_indices.md` for diagnosis, or set
explicit per-index `thresholds` in the config to get absolute zoning.

## Resolution suffix and GSD: multispectral vs RGB

The filename suffix uses the mosaic's **real pixel size** (from the GeoTIFF
transform). Rounding rule: ≥ 1 cm → nearest integer (0.152 m → `15cm`);
< 1 cm → one decimal (`0.8cm`).

The *theoretical capture GSD* is informative only:
`gsd_cm = (height_m · sensor_width_mm · 100) / (focal_mm · image_width_px)`,
computed for the sensor selected by `source` when `flight_height_m` is set
(optional), and stored in manifest/report as `gsd_teorico_captura_cm` next
to `pixel_real_cm`. If they disagree by more than ~20% the run warns — a
useful sign the mosaic was resampled on export. On the Mavic 3M the RGB
camera's GSD is ~4× finer than the multispectral one at the same height —
never mix grids from both sources.

## Adding a new drone

Copy `drones/m3m.yaml`, rename it (e.g. `drones/altum_pt.yaml`) and edit:
band list and `band_order` as exported in the mosaic, sensor width, focal
length and image width (for GSD), and `indices_available` per source (a
drone without red-edge must not list ndre/lci/ci_re/mcari). Then point
`project.drone` in your config to the new profile. No code changes.
