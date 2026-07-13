#!/usr/bin/env python3
"""
project_setup.py — Logica compartida entre el motor CLI (run_indices.py) y la
GUI (agro_gui.py).

Aqui vive TODO lo que ambos necesitan saber y que no puede duplicarse:
  - INDEX_INFO: que bandas pide cada indice y su descriptor corto (UNA fuente;
    la GUI no redacta descriptores aparte). Las FORMULAS viven solo en el
    motor (run_indices.INDEX_FORMULAS); aqui no se calcula nada.
  - perfiles de dron: listarlos, cargarlos, importar uno nuevo, saber que
    indices ofrece cada uno por source.
  - configs de proyecto: leer, construir, validar y escribir el YAML.
  - lectura del ortomosaico: pixel real -> sufijo de nombre, y GSD teorico.

Regla de oro (igual que en el motor): el codigo no sabe de bandas concretas
ni de que dron tiene que. Eso lo dice el perfil YAML.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
DRONES_DIR = ROOT / "drones"
CONFIGS_DIR = ROOT / "configs"

SOURCES = ("multispectral", "rgb")

QUARTILE_WARNING_SHORT = (
    "Cuartiles = variabilidad RELATIVA a este predio, no estado absoluto: "
    "un predio uniformemente malo igual tendra su zona 'muy_alto'. Para "
    "diagnostico absoluto usa umbrales."
)

MIN_AREA_DEFAULT = 50.0

# Descriptor de zones.min_area_m2 (fuente unica: la GUI lo lee de aqui).
MIN_AREA_HELP = (
    "Area minima de poligono: las zonas mas chicas se absorben en la vecina. "
    "Las zonas contiguas del mismo nivel ya se disuelven en un solo poligono, "
    "asi que subirlo limpia el mapa de manchas fragmentadas. Subelo en campos "
    "grandes (500-1000 m2) para un mapa legible; bajalo en ensayos o viveros "
    "donde importa el detalle fino."
)


class ConfigError(Exception):
    """Config o perfil invalido. El CLI la convierte en '[ERROR] ...' y sale;
    la GUI la muestra en un messagebox."""


# ------------------------------------------------------------------ indices
# requires: nombres canonicos de banda que el indice necesita.
# desc:     descriptor corto (que mide / uso en cultivo). UNICA fuente: la GUI
#           lo lee de aqui para el checklist, el README lo repite en tabla.
INDEX_INFO = {
    "ndvi": {
        "requires": ("nir", "red"),
        "desc": "Vigor general del dosel / biomasa verde. Mapeo de vigor en casi cualquier cultivo.",
    },
    "ndre": {
        "requires": ("nir", "red_edge"),
        "desc": "Clorofila / estado de nitrogeno. N tardio en cereales y maiz; doseles densos donde NDVI satura.",
    },
    "gndvi": {
        "requires": ("nir", "green"),
        "desc": "Vigor del dosel, satura menos que NDVI. Monitoreo medio/tardio, zonas de riego.",
    },
    "osavi": {
        "requires": ("nir", "red"),
        "desc": "Vigor con correccion del suelo de fondo. Cultivos en hilera y estados tempranos con suelo expuesto.",
    },
    "lci": {
        "requires": ("nir", "red_edge", "red"),
        "desc": "Contenido de clorofila foliar. Huertos y vinedos; seguimiento nutricional.",
    },
    "ci_re": {
        "requires": ("nir", "red_edge"),
        "desc": "Clorofila via red edge. Manejo de nitrogeno en maiz y trigo.",
    },
    "mcari": {
        "requires": ("red_edge", "red", "green"),
        "desc": "Variacion de clorofila, resistente al fondo de suelo. Estres con fondo heterogeneo.",
    },
    "ndwi_g": {
        "requires": ("green", "nir"),
        "desc": "Proxy de agua / humedad del dosel. Problemas de riego, anegamiento.",
    },
    "tgi": {
        "requires": ("red", "green", "blue"),
        "desc": "Clorofila estimada solo desde RGB. Vuelos RGB, scouting rapido de vigor.",
    },
    "exg": {
        "requires": ("green", "red", "blue"),
        "desc": "Fraccion verde solo desde RGB. Separacion vegetacion/suelo, presion de malezas.",
    },
}


# -------------------------------------------------------------------- yaml

def load_yaml(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"No existe: {path}")
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ConfigError(f"YAML invalido (se esperaba un mapa): {path}")
    return data


def resolve(base: Path, p: str) -> Path:
    """Ruta absoluta tal cual; relativa se resuelve contra base (dir del config)."""
    q = Path(p)
    return q if q.is_absolute() else (Path(base) / q).resolve()


# ------------------------------------------------------------ perfiles dron

def list_drone_profiles() -> list[Path]:
    if not DRONES_DIR.exists():
        return []
    return sorted(DRONES_DIR.glob("*.yaml"))


def load_drone_profile(ident: str) -> tuple[dict, Path]:
    """ident = id ('m3m' -> drones/m3m.yaml) o ruta a un .yaml."""
    p = Path(ident)
    path = p if p.suffix == ".yaml" else DRONES_DIR / f"{ident}.yaml"
    profile = load_yaml(path)
    if "drone" not in profile:
        raise ConfigError(f"El perfil {path.name} no tiene seccion 'drone'")
    return profile, path


def import_drone_profile(src: Path) -> Path:
    """Copia un .yaml de dron a drones/ (para el boton 'Cargar perfil...')."""
    src = Path(src)
    profile = load_yaml(src)                       # valida antes de copiar
    if "drone" not in profile or "indices_available" not in profile:
        raise ConfigError(
            f"{src.name} no parece un perfil de dron: faltan 'drone' y/o "
            "'indices_available'.")
    DRONES_DIR.mkdir(parents=True, exist_ok=True)
    dst = DRONES_DIR / src.name
    if dst.resolve() != src.resolve():
        shutil.copy2(src, dst)
    return dst


def profile_sources(profile: dict) -> list[str]:
    """Sensores que el dron declara present: true."""
    return [s for s in SOURCES if (profile.get(s) or {}).get("present", False)]


def available_indices(profile: dict, source: str) -> list[str]:
    """Lo que el PERFIL declara calculable para ese source. La GUI muestra
    solo esto en el checklist: si el dron no tiene red edge, ndre/lci/ci_re/
    mcari ni aparecen."""
    return list((profile.get("indices_available") or {}).get(source) or [])


def band_names(profile: dict, source: str) -> list[str]:
    """Orden de bandas en el mosaico exportado, segun el perfil."""
    sensor = profile.get(source) or {}
    names = sensor.get("band_order") if source == "multispectral" else sensor.get("bands")
    return list(names or [])


def band_positions(profile: dict, source: str) -> dict[str, int]:
    """nombre de banda -> posicion 1-based en el mosaico."""
    return {name: i for i, name in enumerate(band_names(profile, source), start=1)}


def sensor_summary(profile: dict, source: str) -> str:
    """Resumen del sensor para la GUI (una linea)."""
    sensor = profile.get(source) or {}
    if not sensor.get("present", False):
        return f"{profile['drone']['name']}: sin sensor {source}"
    names = band_names(profile, source)
    mp = sensor.get("resolution_mp")
    tipo = "MS" if source == "multispectral" else "RGB"
    partes = [f"{profile['drone']['name']} [{tipo}]",
              f"{len(names)} bandas: {', '.join(names)}"]
    if mp:
        partes.append(f"{mp} MP")
    return " | ".join(partes)


def compute_gsd_cm(profile: dict, source: str, height_m: float | None) -> float | None:
    """GSD teorico de captura (cm/px). Informativo: el sufijo del nombre usa
    el pixel REAL del mosaico, no esto. None si no hay altura."""
    if not height_m:
        return None
    if height_m <= 0:
        raise ConfigError("project.flight_height_m debe ser > 0")
    s = profile.get(source) or {}
    try:
        return (float(height_m) * float(s["sensor_width_mm"]) * 100.0
                / (float(s["focal_length_mm"]) * float(s["image_width_px"])))
    except (KeyError, TypeError, ZeroDivisionError):
        raise ConfigError(
            f"El perfil no tiene datos de sensor completos para calcular el GSD "
            f"de '{source}' (sensor_width_mm, focal_length_mm, image_width_px).")


# ---------------------------------------------------------------- mosaico

def pixel_suffix(px_cm: float) -> str:
    """Sufijo de resolucion desde el PIXEL REAL del mosaico (transform).
    Regla de redondeo: >= 1 cm -> entero mas cercano (0.152 m -> '15cm');
    < 1 cm -> un decimal ('0.8cm'). El nombre describe lo que el archivo ES,
    no el GSD teorico de vuelo (ese va al manifest/reporte)."""
    if px_cm < 1.0:
        return f"{round(px_cm, 1)}cm"
    return f"{int(round(px_cm))}cm"


def read_ortho_info(path: Path) -> dict:
    """Abre el mosaico y devuelve lo que la GUI muestra en vivo y el motor usa
    para el sufijo. Lanza ConfigError si no es legible."""
    import rasterio
    path = Path(path)
    if not path.exists():
        raise ConfigError(f"No existe el mosaico: {path}")
    try:
        with rasterio.open(path) as src:
            px_cm = src.res[0] * 100.0
            return {
                "path": str(path),
                "width": src.width,
                "height": src.height,
                "count": src.count,
                "crs": str(src.crs) if src.crs else None,
                "crs_projected": bool(src.crs and src.crs.is_projected),
                "px_cm": px_cm,
                "px_suffix": pixel_suffix(px_cm),
                "dtype": src.dtypes[0],
            }
    except ConfigError:
        raise
    except Exception as e:
        raise ConfigError(f"No se pudo leer el mosaico {path.name}: {e}")


# ------------------------------------------------------ config de proyecto

def list_configs() -> list[Path]:
    if not CONFIGS_DIR.exists():
        return []
    return sorted(p for p in CONFIGS_DIR.glob("*.yaml") if p.name != "template.yaml")


def build_config(name: str, ortho: str, drone: str, source: str,
                 indices: list[str], mode: str = "quartiles",
                 thresholds: dict | None = None, min_area_m2: float = MIN_AREA_DEFAULT,
                 flight_height_m: float | None = None,
                 out_dir: str = "") -> dict:
    """Arma el dict del config con el mismo esquema que configs/template.yaml."""
    project = {
        "name": name,
        "ortho": ortho,
        "drone": drone,
        "source": source,
    }
    if flight_height_m:
        project["flight_height_m"] = float(flight_height_m)
    return {
        "project": project,
        "indices": list(indices),
        "zones": {
            "mode": mode,
            "thresholds": dict(thresholds or {}),
            "min_area_m2": float(min_area_m2),
        },
        "output": {"dir": out_dir},
    }


def write_config(path: Path, cfg: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True,
                       default_flow_style=False)
    return path


def validate_project(cfg: dict, profile: dict) -> dict:
    """Cruza config y perfil ANTES de procesar. Devuelve el contexto listo para
    el motor. Unica puerta de validacion: la usan el CLI y el boton Guardar de
    la GUI, para que no puedan divergir."""
    proj = cfg.get("project") or {}
    source = proj.get("source")
    if source not in SOURCES:
        raise ConfigError("project.source debe ser 'multispectral' o 'rgb'")

    sensor = profile.get(source) or {}
    if not sensor.get("present", False):
        raise ConfigError(f"El perfil '{profile['drone']['name']}' no tiene "
                          f"sensor {source}")

    available = available_indices(profile, source)
    indices = cfg.get("indices") or []
    if not indices:
        raise ConfigError("El config no activa ningun indice (clave 'indices')")
    for idx in indices:
        if idx not in INDEX_INFO:
            raise ConfigError(f"Indice desconocido '{idx}'. Soportados: "
                              f"{sorted(INDEX_INFO)}")
        if idx not in available:
            raise ConfigError(
                f"El indice '{idx}' no esta en indices_available.{source} del "
                f"perfil {profile['drone']['name']}. Disponibles: {available}")

    band_pos = band_positions(profile, source)
    if not band_pos:
        raise ConfigError(f"El perfil no define el orden de bandas para '{source}'")
    for idx in indices:
        missing = set(INDEX_INFO[idx]["requires"]) - band_pos.keys()
        if missing:
            raise ConfigError(f"'{idx}' necesita bandas {sorted(missing)} que el "
                              f"perfil no lista para '{source}'")

    gsd_cm = compute_gsd_cm(profile, source, proj.get("flight_height_m"))

    zones = cfg.get("zones") or {}
    thresholds = zones.get("thresholds") or {}
    for idx, thr in thresholds.items():
        if idx not in indices:
            raise ConfigError(f"zones.thresholds.{idx}: '{idx}' no esta entre los "
                              f"indices activados {indices}")
        if len(thr) != 3 or sorted(thr) != list(thr):
            raise ConfigError(f"zones.thresholds.{idx} debe ser 3 valores crecientes")

    min_area = float(zones.get("min_area_m2", MIN_AREA_DEFAULT))
    if min_area <= 0:
        raise ConfigError("zones.min_area_m2 debe ser > 0")

    return {
        "source": source,
        "indices": indices,
        "band_pos": band_pos,
        "gsd_cm": gsd_cm,
        "min_area": min_area,
        "thresholds": thresholds,
    }
