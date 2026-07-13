#!/usr/bin/env python3
"""
run_indices.py — Motor CLI del ms-agro-toolkit.

Combina dos archivos YAML:
  drones/<id>.yaml   perfil de SENSOR: bandas, orden, indices disponibles,
                     datos para GSD. El codigo NO sabe nada de bandas.
  configs/<x>.yaml   PROYECTO: ortomosaico, dron, source, indices activados,
                     modo de zonas, umbrales opcionales, min_area, altura.

Uso:
    python run_indices.py configs/mi_proyecto.yaml

Salidas por indice activado (sufijo <mosaico>_<INDICE>_<Ncm>, donde N es
el pixel REAL del mosaico leido del GeoTIFF — ver pixel_suffix()):
    *.tif        indice float32, misma grilla/CRS que el mosaico
    *_color.tif  render RGBA (RdYlGn), transparente donde no hay dato
    *_zonas.gpkg poligonos disueltos con etiqueta de zona y area en ha
Ademas: reporte_indices.md y manifest.json en la carpeta de salida.

La GUI (etapa 2) solo escribe el config y lanza este script.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import rasterio
import yaml
from rasterio import features
from rasterio.enums import ColorInterp
from rasterio.windows import Window

__version__ = "0.1.0"

# ------------------------------------------------------------------ indices
# Formulas sobre nombres canonicos de banda (green, red, red_edge, nir, blue).
# QUE indices ofrece un dron lo dice su perfil (indices_available), no esto.
INDEX_DEFS = {
    "ndvi":   (("nir", "red"),
               lambda b: (b["nir"] - b["red"]) / (b["nir"] + b["red"])),
    "ndre":   (("nir", "red_edge"),
               lambda b: (b["nir"] - b["red_edge"]) / (b["nir"] + b["red_edge"])),
    "gndvi":  (("nir", "green"),
               lambda b: (b["nir"] - b["green"]) / (b["nir"] + b["green"])),
    "osavi":  (("nir", "red"),
               lambda b: 1.16 * (b["nir"] - b["red"]) / (b["nir"] + b["red"] + 0.16)),
    "lci":    (("nir", "red_edge", "red"),
               lambda b: (b["nir"] - b["red_edge"]) / (b["nir"] + b["red"])),
    "ci_re":  (("nir", "red_edge"),
               lambda b: b["nir"] / b["red_edge"] - 1.0),
    "mcari":  (("red_edge", "red", "green"),
               lambda b: ((b["red_edge"] - b["red"]) - 0.2 * (b["red_edge"] - b["green"]))
                         * (b["red_edge"] / b["red"])),
    "ndwi_g": (("green", "nir"),
               lambda b: (b["green"] - b["nir"]) / (b["green"] + b["nir"])),
    "tgi":    (("red", "green", "blue"),
               lambda b: -0.5 * (190.0 * (b["red"] - b["green"])
                                 - 120.0 * (b["red"] - b["blue"]))),
    "exg":    (("green", "red", "blue"),
               lambda b: 2.0 * b["green"] - b["red"] - b["blue"]),
}

ZONE_LABELS = {1: "bajo", 2: "medio", 3: "alto", 4: "muy_alto"}

QUARTILE_WARNING = (
    "**ADVERTENCIA**: las zonas son cuartiles relativos a este predio: "
    "muestran variabilidad interna, no estado absoluto; usar los valores "
    "del indice para diagnostico."
)

WINDOW_STEP = 2048
HIST_BINS = 65536


def fail(msg: str) -> None:
    sys.exit(f"[ERROR] {msg}")


# ------------------------------------------------------------ config/perfil

def load_yaml(path: Path) -> dict:
    if not path.exists():
        fail(f"No existe: {path}")
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve(base: Path, p: str) -> Path:
    q = Path(p)
    return q if q.is_absolute() else (base / q).resolve()


def validate(cfg: dict, profile: dict) -> dict:
    """Cruza config y perfil ANTES de procesar. Devuelve contexto listo."""
    proj = cfg.get("project") or {}
    source = proj.get("source")
    if source not in ("multispectral", "rgb"):
        fail("project.source debe ser 'multispectral' o 'rgb'")

    sensor = profile.get(source) or {}
    if not sensor.get("present", False):
        fail(f"El perfil '{profile['drone']['name']}' no tiene sensor {source}")

    available = (profile.get("indices_available") or {}).get(source) or []
    indices = cfg.get("indices") or []
    if not indices:
        fail("El config no activa ningun indice (clave 'indices')")
    for idx in indices:
        if idx not in INDEX_DEFS:
            fail(f"Indice desconocido '{idx}'. Soportados: {sorted(INDEX_DEFS)}")
        if idx not in available:
            fail(f"El indice '{idx}' no esta en indices_available.{source} del "
                 f"perfil {profile['drone']['name']}. Disponibles: {available}")

    # nombres de banda -> posicion 1-based en el mosaico, segun el perfil
    band_names = (sensor.get("band_order") if source == "multispectral"
                  else sensor.get("bands"))
    if not band_names:
        fail(f"El perfil no define el orden de bandas para '{source}'")
    band_pos = {name: i for i, name in enumerate(band_names, start=1)}
    for idx in indices:
        missing = set(INDEX_DEFS[idx][0]) - band_pos.keys()
        if missing:
            fail(f"'{idx}' necesita bandas {sorted(missing)} que el perfil "
                 f"no lista para '{source}'")

    # GSD teorico de captura (informativo): opcional, solo si hay altura.
    # El sufijo de nombre NO depende de esto: usa el pixel real del mosaico.
    h = proj.get("flight_height_m")
    gsd_cm = None
    if h:
        if h <= 0:
            fail("project.flight_height_m debe ser > 0")
        gsd_cm = (h * sensor["sensor_width_mm"] * 100.0
                  / (sensor["focal_length_mm"] * sensor["image_width_px"]))

    zones = cfg.get("zones") or {}
    thresholds = zones.get("thresholds") or {}
    for idx, thr in thresholds.items():
        if len(thr) != 3 or sorted(thr) != list(thr):
            fail(f"zones.thresholds.{idx} debe ser 3 valores crecientes")

    return {
        "source": source,
        "indices": indices,
        "band_pos": band_pos,
        "gsd_cm": gsd_cm,
        "min_area": float(zones.get("min_area_m2", 50.0)),
        "thresholds": thresholds,
    }


def pixel_suffix(px_cm: float) -> str:
    """Sufijo de resolucion desde el PIXEL REAL del mosaico (transform).
    Regla de redondeo: >= 1 cm -> entero mas cercano (0.152 m -> '15cm');
    < 1 cm -> un decimal ('0.8cm'). El nombre describe lo que el archivo ES,
    no el GSD teorico de vuelo (ese va al manifest/reporte)."""
    if px_cm < 1.0:
        return f"{round(px_cm, 1)}cm"
    return f"{int(round(px_cm))}cm"


# ---------------------------------------------------------------- colormap

def build_lut(name: str = "RdYlGn") -> np.ndarray:
    import matplotlib
    cmap = matplotlib.colormaps[name]
    return (cmap(np.linspace(0, 1, 256)) * 255).astype(np.uint8)  # (256, 4)


# ---------------------------------------------------------------- ventanas

def iter_windows(width: int, height: int, step: int = WINDOW_STEP):
    for row in range(0, height, step):
        for col in range(0, width, step):
            yield Window(col, row, min(step, width - col), min(step, height - row))


def read_valid_mask(src, win, band_pos, alpha_band) -> np.ndarray:
    """nodata + pixeles all-zero (relleno DJI) + banda alpha si existe."""
    arrs = [src.read(i, window=win).astype("float32") for i in band_pos.values()]
    valid = np.ones(arrs[0].shape, dtype=bool)
    if src.nodata is not None:
        for a in arrs:
            valid &= a != src.nodata
    valid &= sum(arrs) > 0
    if alpha_band is not None:
        valid &= src.read(alpha_band, window=win) > 0
    return valid


def hist_quantile(counts: np.ndarray, edges: np.ndarray, q: float) -> float:
    c = np.cumsum(counts)
    k = int(np.searchsorted(c, q * c[-1]))
    k = min(k, len(counts) - 1)
    return float((edges[k] + edges[k + 1]) / 2.0)


# ------------------------------------------------------------ un indice

def process_index(idx_name: str, src_path: Path, ctx: dict, out_dir: Path,
                  stem: str, lut: np.ndarray) -> dict:
    req, formula = INDEX_DEFS[idx_name]
    tag = f"{stem}_{idx_name.upper()}_{ctx['px_suffix']}"
    path_idx = out_dir / f"{tag}.tif"
    path_rgb = out_dir / f"{tag}_color.tif"
    path_vec = out_dir / f"{tag}_zonas.gpkg"

    with rasterio.open(src_path) as src:
        pos = {k: ctx["band_pos"][k] for k in req}
        alpha_band = next((i for i, ci in enumerate(src.colorinterp, start=1)
                           if ci == ColorInterp.alpha), None)
        px_area = abs(src.transform.a * src.transform.e)

        prof_idx = src.profile.copy()
        prof_idx.update(count=1, dtype="float32", nodata=np.nan,
                        compress="deflate", predictor=3, tiled=True,
                        blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER")
        prof_rgb = src.profile.copy()
        prof_rgb.update(count=4, dtype="uint8", nodata=None,
                        compress="deflate", tiled=True,
                        blockxsize=512, blockysize=512, BIGTIFF="IF_SAFER",
                        photometric="RGB", alpha="YES")

        # -- pasada 1: calcular indice por ventanas, escribir float32,
        #    acumular min/max/suma/cuenta (para histograma y reporte)
        vmin, vmax, total, count = np.inf, -np.inf, 0.0, 0
        with rasterio.open(path_idx, "w", **prof_idx) as dst:
            for win in iter_windows(src.width, src.height):
                bands = {k: src.read(i, window=win).astype("float32")
                         for k, i in pos.items()}
                valid = read_valid_mask(src, win, ctx["band_pos"], alpha_band)
                with np.errstate(divide="ignore", invalid="ignore"):
                    arr = formula(bands).astype("float32")
                arr[~valid] = np.nan
                arr[~np.isfinite(arr)] = np.nan
                dst.write(arr, 1, window=win)
                v = arr[np.isfinite(arr)]
                if v.size:
                    vmin = min(vmin, float(v.min()))
                    vmax = max(vmax, float(v.max()))
                    total += float(v.sum(dtype="float64"))
                    count += v.size
        if count == 0:
            fail(f"{idx_name}: ningun pixel valido en el mosaico")
        if vmax <= vmin:
            vmax = vmin + 1e-6

        # -- pasada 2: histograma sobre el tif del indice -> percentiles
        counts = np.zeros(HIST_BINS, dtype=np.int64)
        edges = np.linspace(vmin, vmax, HIST_BINS + 1)
        with rasterio.open(path_idx) as fidx:
            for win in iter_windows(fidx.width, fidx.height):
                v = fidx.read(1, window=win)
                v = v[np.isfinite(v)]
                if v.size:
                    counts += np.histogram(v, bins=HIST_BINS,
                                           range=(vmin, vmax))[0]
        q = {p: hist_quantile(counts, edges, p / 100.0)
             for p in (2, 25, 50, 75, 95, 98)}

        thr = ctx["thresholds"].get(idx_name)
        mode = "umbrales del config" if thr else "cuartiles (p25/p50/p75)"
        thr = tuple(thr) if thr else (q[25], q[50], q[75])

        # -- pasada 3: render color + raster de zonas
        stretch_lo, stretch_hi = q[2], q[98]
        if stretch_hi <= stretch_lo:
            stretch_lo, stretch_hi = vmin, vmax
        zones = np.zeros((src.height, src.width), dtype=np.uint8)
        with rasterio.open(path_idx) as fidx, \
             rasterio.open(path_rgb, "w", **prof_rgb) as dst_c:
            for win in iter_windows(src.width, src.height):
                arr = fidx.read(1, window=win)
                norm = np.clip((arr - stretch_lo) / (stretch_hi - stretch_lo), 0, 1)
                norm = np.nan_to_num(norm, nan=0.0)
                rgba = lut[(norm * 255).astype(np.uint8)]
                rgba[..., 3] = np.where(np.isfinite(arr), 255, 0)
                dst_c.write(np.moveaxis(rgba, -1, 0), window=win)
                z = (np.digitize(arr, thr) + 1).astype(np.uint8)
                z[~np.isfinite(arr)] = 0
                zones[int(win.row_off):int(win.row_off) + int(win.height),
                      int(win.col_off):int(win.col_off) + int(win.width)] = z

        # -- vectorizar: sieve, poligonizar, disolver, filtrar min_area
        min_px = max(1, int(round(ctx["min_area"] / px_area)))
        zones = features.sieve(zones, size=min_px)
        import geopandas as gpd
        from shapely.geometry import shape
        geoms, classes = [], []
        for geom, val in features.shapes(zones, mask=zones > 0,
                                         transform=src.transform):
            geoms.append(shape(geom))
            classes.append(int(val))
        gdf = gpd.GeoDataFrame({"clase": classes, "geometry": geoms}, crs=src.crs)
        gdf = gdf.dissolve(by="clase", as_index=False).explode(ignore_index=True)
        gdf["etiqueta"] = gdf["clase"].map(ZONE_LABELS)
        gdf["area_ha"] = gdf.geometry.area / 10_000.0
        gdf = gdf[gdf["area_ha"] * 10_000 >= ctx["min_area"]]
        gdf.to_file(path_vec, layer=f"zonas_{idx_name}", driver="GPKG")

        area_by_zone = gdf.groupby("etiqueta")["area_ha"].sum()
        area_total = float(area_by_zone.sum())
        zone_pct = {ZONE_LABELS[c]: round(100.0 * float(area_by_zone.get(ZONE_LABELS[c], 0.0))
                                          / area_total, 1) if area_total else 0.0
                    for c in sorted(ZONE_LABELS)}

    for p in (path_idx, path_rgb, path_vec):
        print(f"[OK] {p.name}")
    return {
        "index": idx_name,
        "files": [path_idx.name, path_rgb.name, path_vec.name],
        "stats": {"min": round(vmin, 4), "media": round(total / count, 4),
                  "mediana": round(q[50], 4), "p95": round(q[95], 4),
                  "max": round(vmax, 4)},
        "zone_mode": mode,
        "thresholds": [round(t, 4) for t in thr],
        "zone_area_ha": {k: round(float(v), 2) for k, v in area_by_zone.items()},
        "zone_area_pct": zone_pct,
        "polygons": len(gdf),
    }


# ------------------------------------------------------------------ salidas

def write_report(path: Path, results: list[dict], ctx: dict, meta: dict) -> None:
    lines = [
        "# Reporte de indices de vegetacion",
        "",
        f"- Proyecto: **{meta['project']}** | Dron: {meta['drone']} | "
        f"Fuente: {ctx['source']}",
        f"- Mosaico: `{meta['ortho']}`",
        f"- Pixel real del mosaico: **{ctx['px_cm']:.2f} cm/px** "
        f"(sufijo `{ctx['px_suffix']}`)",
        (f"- GSD teorico de captura: {ctx['gsd_cm']:.2f} cm/px "
         f"(altura {meta['flight_height_m']} m)"
         if ctx["gsd_cm"] is not None
         else "- GSD teorico de captura: no calculado (sin flight_height_m)"),
        f"- Fecha: {meta['timestamp']}",
        "",
        QUARTILE_WARNING,
        "",
    ]
    for r in results:
        s = r["stats"]
        lines += [
            f"## {r['index'].upper()}",
            "",
            f"- Estadisticas absolutas del predio: min {s['min']} | media "
            f"{s['media']} | mediana {s['mediana']} | p95 {s['p95']} | max {s['max']}",
            f"- Zonas: {r['zone_mode']} -> umbrales {r['thresholds']}",
            "",
            "| Zona | Area (ha) | % del area valida |",
            "|---|---|---|",
        ]
        for c in sorted(ZONE_LABELS):
            lab = ZONE_LABELS[c]
            lines.append(f"| {lab} | {r['zone_area_ha'].get(lab, 0.0)} | "
                         f"{r['zone_area_pct'].get(lab, 0.0)}% |")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[OK] {path.name}")


def write_manifest(path: Path, results: list[dict], ctx: dict, meta: dict) -> None:
    import geopandas, matplotlib, shapely
    manifest = {
        "tool": "ms-agro-toolkit/run_indices.py",
        "version": __version__,
        "timestamp": meta["timestamp"],
        "config": meta["config_path"],
        "config_sha256": meta["config_sha256"],
        "drone_profile": meta["drone"],
        "source": ctx["source"],
        "ortho": meta["ortho"],
        "flight_height_m": meta["flight_height_m"],
        "pixel_real_cm": round(ctx["px_cm"], 3),
        "pixel_suffix": ctx["px_suffix"],
        "gsd_teorico_captura_cm": (round(ctx["gsd_cm"], 3)
                                   if ctx["gsd_cm"] is not None else None),
        "min_area_m2": ctx["min_area"],
        "indices": results,
        "versions": {
            "python": sys.version.split()[0],
            "rasterio": rasterio.__version__,
            "numpy": np.__version__,
            "geopandas": geopandas.__version__,
            "shapely": shapely.__version__,
            "matplotlib": matplotlib.__version__,
            "pyyaml": yaml.__version__,
        },
    }
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False),
                    encoding="utf-8")
    print(f"[OK] {path.name}")


# --------------------------------------------------------------------- main

def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Uso: python run_indices.py <config.yaml>")
    cfg_path = Path(sys.argv[1]).resolve()
    cfg = load_yaml(cfg_path)
    cfg_dir = cfg_path.parent
    script_dir = Path(__file__).resolve().parent

    proj = cfg.get("project") or {}
    drone = proj.get("drone") or fail("Falta project.drone")
    dp = Path(drone)
    profile_path = (resolve(cfg_dir, drone) if dp.suffix == ".yaml"
                    else script_dir / "drones" / f"{drone}.yaml")
    profile = load_yaml(profile_path)

    ctx = validate(cfg, profile)

    ortho = resolve(cfg_dir, proj.get("ortho") or fail("Falta project.ortho"))
    if not ortho.exists():
        fail(f"No existe el mosaico: {ortho}")
    out_dir = resolve(cfg_dir, (cfg.get("output") or {}).get("dir", "."))
    out_dir.mkdir(parents=True, exist_ok=True)

    with rasterio.open(ortho) as src:
        if src.count < len(ctx["band_pos"]):
            fail(f"El mosaico tiene {src.count} banda(s); el perfil espera "
                 f"{len(ctx['band_pos'])} ({list(ctx['band_pos'])})")
        if src.crs is None or not src.crs.is_projected:
            print("[WARN] CRS ausente o geografico: las areas en ha seran "
                  "erroneas. Exportar el mosaico en CRS proyectado (UTM).")
        px_cm = src.res[0] * 100.0
        ctx["px_cm"] = px_cm
        ctx["px_suffix"] = pixel_suffix(px_cm)
        if (ctx["gsd_cm"] is not None
                and abs(px_cm - ctx["gsd_cm"]) / px_cm > 0.2):
            print(f"[WARN] GSD teorico de captura ({ctx['gsd_cm']:.2f} cm) "
                  f"difiere del pixel real del mosaico ({px_cm:.2f} cm): el "
                  "mosaico fue remuestreado o la altura de vuelo no corresponde.")

    meta = {
        "project": proj.get("name", ortho.stem),
        "drone": profile["drone"]["name"],
        "ortho": str(ortho),
        "flight_height_m": proj.get("flight_height_m"),
        "config_path": str(cfg_path),
        "config_sha256": hashlib.sha256(cfg_path.read_bytes()).hexdigest(),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }

    print(f"== {meta['project']} | {meta['drone']} | source={ctx['source']} | "
          f"pixel real {ctx['px_cm']:.2f} cm -> sufijo {ctx['px_suffix']} ==")
    lut = build_lut()
    results = [process_index(idx, ortho, ctx, out_dir, ortho.stem, lut)
               for idx in ctx["indices"]]

    write_report(out_dir / "reporte_indices.md", results, ctx, meta)
    write_manifest(out_dir / "manifest.json", results, ctx, meta)


if __name__ == "__main__":
    main()
