# ms-agro-toolkit

Turns a drone orthomosaic (multispectral or RGB) into vegetation-index maps,
colorized renders and management-zone polygons. A CLI engine does the work; a
desktop GUI (tkinter) only writes a project config and launches that engine.

*Convierte un ortomosaico de dron (multiespectral o RGB) en mapas de índices de
vegetación, renders coloreados y polígonos de zonas de manejo. Un motor CLI hace
el trabajo; una GUI de escritorio (tkinter) solo escribe el config del proyecto y
lanza ese motor.*

---

## EN

### Architecture — files combine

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

### Usage

```bash
conda env create -f environment.yml
conda activate ms-agro-toolkit
python run_indices.py configs/my_field.yaml            # generate
python run_indices.py configs/my_field.yaml --dry-run  # validate + list outputs, touch nothing
```

#### GUI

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

### Indices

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

### Zones are relative — read this

By default zones are **quartiles of this field** (p25/p50/p75 →
`bajo/medio/alto/muy_alto`): they show *internal variability*, not absolute
crop condition. A uniformly poor field will still show a "muy_alto" zone.
Use the absolute index values in `reporte_indices.md` for diagnosis, or set
explicit per-index `thresholds` in the config to get absolute zoning.

### Resolution suffix and GSD: multispectral vs RGB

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

### Adding a new drone

Copy `drones/m3m.yaml`, rename it (e.g. `drones/altum_pt.yaml`) and edit:
band list and `band_order` as exported in the mosaic, sensor width, focal
length and image width (for GSD), and `indices_available` per source (a
drone without red-edge must not list ndre/lci/ci_re/mcari). Then point
`project.drone` in your config to the new profile. No code changes.

---

## ES

### Arquitectura — los archivos se combinan

| Fichero | Rol |
|---|---|
| `drones/*.yaml` | **Perfil de sensor.** Bandas y su orden en el mosaico exportado, qué índices son calculables, datos del sensor para el GSD. |
| `configs/*.yaml` | **Proyecto.** Ruta del ortomosaico, perfil de dron, source (`multispectral` \| `rgb`), índices activos, modo de zonas, umbrales opcionales por índice, `min_area_m2`, altura de vuelo, carpeta de salida. |
| `project_setup.py` | **Lógica compartida** (CLI + GUI): metadata de índices (bandas requeridas + descriptor corto), carga del perfil de dron, lectura del mosaico (píxel real → sufijo del nombre), build/validate/write del config. Puerta única de validación, así CLI y GUI no pueden divergir. |
| `run_indices.py` | **Motor.** Lee ambos YAML, valida vía `project_setup`, genera. Contiene las fórmulas — y nada más las contiene. |
| `agro_gui.py` | **GUI.** Escribe el config y corre el motor como subproceso. Sin fórmulas, sin posiciones de banda, sin lógica de índices. |
| `lanzar_agro.bat` | Lanzador: activa el env conda nombrado en `environment.yml` y abre la GUI. |

Regla de oro: el código no contiene posiciones de banda, reglas de
disponibilidad ni rutas de proyecto. El perfil de dron dice qué es *posible*;
el config dice qué se *pide*. Si un config pide un índice que el perfil no
lista bajo `indices_available` para el source elegido, la corrida falla con un
error claro antes de procesar nada.

### Uso

```bash
conda env create -f environment.yml
conda activate ms-agro-toolkit
python run_indices.py configs/mi_campo.yaml            # genera
python run_indices.py configs/mi_campo.yaml --dry-run  # valida + lista salidas, no toca nada
```

#### GUI

Doble clic en `lanzar_agro.bat` (o `python agro_gui.py` dentro del env). Tres
zonas: **proyecto** (pestañas: dron / entrada / índices / zonas), **ejecución**
(dry-run, generar, cancelar) y un **log** en vivo.

- La pestaña **Índices** lista *solo* lo que el perfil de dron cargado declara
  bajo `indices_available` para el source elegido — elige `rgb` en el Mavic 3M y
  los índices de red edge (NDRE, LCI, CI-RE, MCARI) simplemente no están.
- Cargar un config existente desde el dropdown repuebla todas las pestañas (modo
  edición).
- Guardar valida por la misma puerta que usa el CLI (`project_setup.validate_project`):
  mosaico legible, índices pedidos ⊆ los `indices_available` del perfil, umbrales
  estrictamente crecientes.
- El motor corre como subproceso con salida en vivo (la ventana nunca se
  congela); **Cancelar** mata el árbol de procesos completo. Verde = exit 0,
  ámbar = terminó con `[WARN]`, rojo = falla.

Salidas por índice activo (sufijo de nombre `<mosaico>_<INDICE>_<Ncm>`, donde N
es el **tamaño de píxel real** del mosaico leído del transform del GeoTIFF — el
nombre describe lo que el archivo *es*):

1. `*.tif` — ráster de índice float32, misma grilla/CRS/extensión que el mosaico
2. `*_color.tif` — render RGBA (RdYlGn), transparente donde no hay dato
3. `*_zonas.gpkg` — polígonos de zona disueltos con etiqueta y área (ha)

Más `reporte_indices.md` (estadísticas absolutas, % de área por zona, GSD) y
`manifest.json` (versiones de librerías, hash del config, GSD, índices
generados). Los mosaicos se procesan por ventanas, así que archivos de varios GB
no son problema. La máscara de dato válido excluye nodata, píxeles todo-cero
(relleno DJI) y la transparencia de la banda alpha.

### Índices

| Índice | Fórmula | Qué mide | Uso típico en cultivo |
|---|---|---|---|
| NDVI | (NIR−R)/(NIR+R) | Vigor general del dosel / biomasa verde | Mapeo de vigor durante toda la temporada en la mayoría de cultivos |
| NDRE | (NIR−RE)/(NIR+RE) | Clorofila / estado nitrogenado | N tardío en cereales, maíz; doseles densos donde el NDVI satura |
| GNDVI | (NIR−G)/(NIR+G) | Vigor del dosel, satura menos que el NDVI | Monitoreo de media/tarde temporada, zonas de riego |
| OSAVI | 1.16·(NIR−R)/(NIR+R+0.16) | Vigor con corrección del fondo de suelo | Cultivos en hilera y etapas tempranas con suelo expuesto |
| LCI | (NIR−RE)/(NIR+R) | Contenido de clorofila foliar | Huertos, viñedos; seguimiento nutricional |
| CI-RE | (NIR/RE)−1 | Clorofila (índice de red edge) | Manejo de N en maíz, trigo |
| MCARI | ((RE−R)−0.2·(RE−G))·(RE/R) | Variación de clorofila, resistente al suelo | Detección de estrés con fondo heterogéneo |
| NDWI-G | (G−NIR)/(G+NIR) | Proxy de agua / humedad del dosel | Problemas de riego, anegamiento |
| TGI | −0.5·(190·(R−G)−120·(R−B)) | Clorofila solo desde RGB | Vuelos solo-RGB; scouting rápido de vigor |
| ExG | 2·G−R−B | Fracción verde solo desde RGB | Separación vegetación/suelo, presión de malezas |

TGI y ExG solo están disponibles con `source: rgb`. Los índices multiespectrales
no usan banda azul (el sensor MS del Mavic 3M no la tiene).

### Las zonas son relativas — léelo

Por defecto las zonas son **cuartiles de este campo** (p25/p50/p75 →
`bajo/medio/alto/muy_alto`): muestran *variabilidad interna*, no condición
absoluta del cultivo. Un campo uniformemente malo igual mostrará una zona
"muy_alto". Usa los valores absolutos del índice en `reporte_indices.md` para
diagnóstico, o define `thresholds` explícitos por índice en el config para
obtener una zonificación absoluta.

### Sufijo de resolución y GSD: multiespectral vs RGB

El sufijo del nombre usa el **tamaño de píxel real** del mosaico (del transform
del GeoTIFF). Regla de redondeo: ≥ 1 cm → entero más cercano (0.152 m → `15cm`);
< 1 cm → un decimal (`0.8cm`).

El *GSD teórico de captura* es solo informativo:
`gsd_cm = (altura_m · ancho_sensor_mm · 100) / (focal_mm · ancho_imagen_px)`,
calculado para el sensor que selecciona `source` cuando `flight_height_m` está
definido (opcional), y guardado en manifest/reporte como
`gsd_teorico_captura_cm` junto a `pixel_real_cm`. Si difieren en más de ~20% la
corrida avisa — una señal útil de que el mosaico fue remuestreado al exportar. En
el Mavic 3M el GSD de la cámara RGB es ~4× más fino que el de la multiespectral a
la misma altura — nunca mezcles grillas de ambas fuentes.

### Agregar un dron nuevo

Copia `drones/m3m.yaml`, renómbralo (p. ej. `drones/altum_pt.yaml`) y edita:
lista de bandas y `band_order` tal como se exportan en el mosaico, ancho del
sensor, distancia focal y ancho de imagen (para el GSD), e `indices_available`
por source (un dron sin red edge no debe listar ndre/lci/ci_re/mcari). Luego
apunta `project.drone` de tu config al perfil nuevo. Cero cambios de código.
