#!/usr/bin/env python3
"""
agro_gui.py — GUI de escritorio (tkinter) del ms-agro-toolkit.

La GUI NO calcula indices ni sabe de bandas: solo (1) arma un config de
proyecto usando project_setup y (2) lanza run_indices.py como subproceso,
mostrando su salida en vivo. Que indices se pueden activar lo dice el PERFIL
del dron (indices_available); los descriptores salen de project_setup.INDEX_INFO.
Si manana cambia una formula, aqui no se toca nada.

Lanzar con lanzar_agro.bat (activa el env conda) o:
    python agro_gui.py
"""

from __future__ import annotations

import os
import platform
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import project_setup as ps
from project_setup import ConfigError

ENGINE = ps.ROOT / "run_indices.py"
NEW_CONFIG = "<nuevo proyecto>"

COLOR_OK = "#1e7a34"
COLOR_WARN = "#b26a00"
COLOR_ERR = "#b00020"
COLOR_RUN = "#0a4d8c"


class AgroGUI(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("ms-agro-toolkit — indices de vegetacion y zonas")
        self.geometry("1020x780")
        self.minsize(900, 640)

        # estado de ejecucion
        self.proc: subprocess.Popen | None = None
        self.log_queue: queue.Queue[str | None] = queue.Queue()
        self.saw_warn = False
        self.out_dir_last: Path | None = None

        # estado de proyecto
        self.profile: dict | None = None
        self.profile_path: Path | None = None
        self.ortho_info: dict | None = None
        self.index_vars: dict[str, tk.BooleanVar] = {}
        self.thr_vars: dict[str, tk.StringVar] = {}

        self.var_config = tk.StringVar(value=NEW_CONFIG)
        self.var_drone = tk.StringVar()
        self.var_source = tk.StringVar()
        self.var_name = tk.StringVar(value="mi_predio")
        self.var_ortho = tk.StringVar()
        self.var_out = tk.StringVar()
        self.var_height = tk.StringVar()
        self.var_mode = tk.StringVar(value="quartiles")
        self.var_min_area = tk.StringVar(value=f"{ps.MIN_AREA_DEFAULT:g}")
        self.var_status = tk.StringVar(value="Listo.")

        self._build_ui()
        self._refresh_configs()
        self._refresh_drones()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self._drain_log)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        top = ttk.Frame(self, padding=(10, 8, 10, 0))
        top.pack(fill="x")
        ttk.Label(top, text="Config:").pack(side="left")
        self.cmb_config = ttk.Combobox(top, textvariable=self.var_config,
                                       state="readonly", width=38)
        self.cmb_config.pack(side="left", padx=6)
        self.cmb_config.bind("<<ComboboxSelected>>", self.on_pick_config)
        ttk.Button(top, text="Cargar", command=self.on_load_config).pack(side="left")
        ttk.Button(top, text="Guardar config",
                   command=lambda: self.save_config(verbose=True)).pack(side="left", padx=6)

        # ---------------- A) PROYECTO
        nb = ttk.Notebook(self, padding=6)
        nb.pack(fill="both", expand=False, padx=6)
        self._tab_drone(nb)
        self._tab_input(nb)
        self._tab_indices(nb)
        self._tab_zones(nb)

        # ---------------- B) EJECUCION
        exe = ttk.LabelFrame(self, text="Ejecucion", padding=8)
        exe.pack(fill="x", padx=10, pady=(4, 0))
        self.btn_dry = ttk.Button(exe, text="Dry-run", command=self.on_dry_run)
        self.btn_dry.pack(side="left")
        self.btn_run = ttk.Button(exe, text="GENERAR", command=self.on_run)
        self.btn_run.pack(side="left", padx=6)
        self.btn_cancel = ttk.Button(exe, text="Cancelar", command=self.on_cancel,
                                     state="disabled")
        self.btn_cancel.pack(side="left")
        self.progress = ttk.Progressbar(exe, mode="determinate", length=260)
        self.progress.pack(side="left", padx=12)
        self.lbl_status = ttk.Label(exe, textvariable=self.var_status)
        self.lbl_status.pack(side="left")

        # ---------------- C) LOG
        logf = ttk.LabelFrame(self, text="Salida del motor", padding=6)
        logf.pack(fill="both", expand=True, padx=10, pady=8)
        bar = ttk.Frame(logf)
        bar.pack(fill="x", pady=(0, 4))
        ttk.Button(bar, text="Abrir carpeta de salida",
                   command=self.open_out_dir).pack(side="left")
        ttk.Button(bar, text="Abrir reporte",
                   command=self.open_report).pack(side="left", padx=6)
        ttk.Button(bar, text="Limpiar log",
                   command=lambda: self._set_log("")).pack(side="left")
        wrap = ttk.Frame(logf)
        wrap.pack(fill="both", expand=True)
        self.txt = tk.Text(wrap, wrap="word", height=14, state="disabled",
                           background="#101418", foreground="#e6e6e6",
                           insertbackground="#e6e6e6")
        sb = ttk.Scrollbar(wrap, command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        self.txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for tag, col in (("ok", "#6ee787"), ("warn", "#ffd166"),
                         ("err", "#ff6b6b"), ("info", "#7fb2ff")):
            self.txt.tag_configure(tag, foreground=col)

    def _tab_drone(self, nb: ttk.Notebook) -> None:
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Dron")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Perfil de dron:").pack(side="left")
        self.cmb_drone = ttk.Combobox(row, textvariable=self.var_drone,
                                      state="readonly", width=30)
        self.cmb_drone.pack(side="left", padx=6)
        self.cmb_drone.bind("<<ComboboxSelected>>", lambda e: self.on_pick_drone())
        ttk.Button(row, text="Cargar perfil...",
                   command=self.on_import_profile).pack(side="left")
        self.lbl_sensor = ttk.Label(f, text="(sin perfil cargado)",
                                    justify="left", foreground="#333")
        self.lbl_sensor.pack(anchor="w", pady=(10, 0))
        ttk.Label(f, foreground="#666", justify="left", wraplength=900,
                  text="El perfil define bandas, orden en el mosaico e indices "
                       "calculables. Para agregar otro dron: copia drones/m3m.yaml, "
                       "editalo y cargalo aqui. No se toca codigo.").pack(
            anchor="w", pady=(8, 0))

    def _tab_input(self, nb: ttk.Notebook) -> None:
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Entrada")
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Nombre del proyecto:").grid(row=0, column=0, sticky="w")
        e = ttk.Entry(f, textvariable=self.var_name)
        e.grid(row=0, column=1, sticky="ew", padx=6, pady=3)
        self.var_name.trace_add("write", lambda *_: self._sync_default_out())

        ttk.Label(f, text="Ortomosaico:").grid(row=1, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.var_ortho).grid(row=1, column=1, sticky="ew",
                                                       padx=6, pady=3)
        ttk.Button(f, text="Examinar...", command=self.on_pick_ortho).grid(row=1, column=2)

        self.lbl_ortho = ttk.Label(f, text="(sin mosaico)", foreground="#0a4d8c")
        self.lbl_ortho.grid(row=2, column=1, sticky="w", padx=6)

        ttk.Label(f, text="Source (sensor):").grid(row=3, column=0, sticky="w")
        self.cmb_source = ttk.Combobox(f, textvariable=self.var_source,
                                       state="readonly", width=18)
        self.cmb_source.grid(row=3, column=1, sticky="w", padx=6, pady=3)
        self.cmb_source.bind("<<ComboboxSelected>>", lambda e: self.refresh_indices())

        ttk.Label(f, text="Carpeta de salida:").grid(row=4, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.var_out).grid(row=4, column=1, sticky="ew",
                                                     padx=6, pady=3)
        ttk.Button(f, text="Examinar...", command=self.on_pick_out).grid(row=4, column=2)

        ttk.Label(f, text="Altura de vuelo (m):").grid(row=5, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.var_height, width=12).grid(row=5, column=1,
                                                                  sticky="w", padx=6)
        ttk.Label(f, foreground="#666", justify="left", wraplength=900,
                  text="Altura OPCIONAL: solo calcula el GSD teorico de captura "
                       "(informativo). El sufijo del nombre usa el PIXEL REAL del "
                       "mosaico, no la altura.").grid(row=6, column=0, columnspan=3,
                                                      sticky="w", pady=(8, 0))
        self.var_out.set(str(ps.ROOT / "salidas" / self.var_name.get()))

    def _tab_indices(self, nb: ttk.Notebook) -> None:
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Indices")
        bar = ttk.Frame(f)
        bar.pack(fill="x")
        ttk.Button(bar, text="Todos",
                   command=lambda: self._set_all_indices(True)).pack(side="left")
        ttk.Button(bar, text="Ninguno",
                   command=lambda: self._set_all_indices(False)).pack(side="left", padx=6)
        self.lbl_idx_hint = ttk.Label(bar, foreground="#666",
                                      text="Solo se listan los indices que el perfil "
                                           "declara para el source elegido.")
        self.lbl_idx_hint.pack(side="left", padx=10)
        self.frm_indices = ttk.Frame(f)
        self.frm_indices.pack(fill="both", expand=True, pady=(8, 0))

    def _tab_zones(self, nb: ttk.Notebook) -> None:
        f = ttk.Frame(nb, padding=10)
        nb.add(f, text="Zonas")
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Modo:").pack(side="left")
        ttk.Radiobutton(row, text="Cuartiles", value="quartiles",
                        variable=self.var_mode,
                        command=self.refresh_thresholds).pack(side="left", padx=6)
        ttk.Radiobutton(row, text="Umbrales", value="thresholds",
                        variable=self.var_mode,
                        command=self.refresh_thresholds).pack(side="left")

        area = ttk.Frame(f)
        area.pack(fill="x", pady=(10, 0))
        ttk.Label(area, text="Area minima de poligono (m2):").pack(side="left")
        ttk.Entry(area, textvariable=self.var_min_area, width=8).pack(side="left", padx=6)
        ttk.Label(area, foreground="#666",
                  text=f"(default {ps.MIN_AREA_DEFAULT:g})").pack(side="left")
        ttk.Label(f, foreground="#555", justify="left", wraplength=900,
                  text=ps.MIN_AREA_HELP).pack(anchor="w", pady=(2, 0))

        ttk.Label(f, foreground=COLOR_WARN, justify="left", wraplength=900,
                  text="ADVERTENCIA: " + ps.QUARTILE_WARNING_SHORT).pack(
            anchor="w", pady=(10, 4))
        self.frm_thr = ttk.LabelFrame(f, text="Umbrales por indice (3 valores "
                                             "crecientes, ej. 0.2, 0.4, 0.6)",
                                      padding=8)
        self.frm_thr.pack(fill="both", expand=True)

    # ------------------------------------------------------------ perfiles
    def _refresh_drones(self) -> None:
        profiles = ps.list_drone_profiles()
        self.cmb_drone["values"] = [p.stem for p in profiles]
        if profiles and not self.var_drone.get():
            self.var_drone.set(profiles[0].stem)
            self.on_pick_drone()

    def on_pick_drone(self, keep_source: bool = False) -> None:
        try:
            self.profile, self.profile_path = ps.load_drone_profile(self.var_drone.get())
        except ConfigError as e:
            messagebox.showerror("Perfil de dron", str(e))
            return
        sources = ps.profile_sources(self.profile)
        self.cmb_source["values"] = sources
        if not keep_source or self.var_source.get() not in sources:
            # autodeteccion: el tipo declarado del dron manda si esta presente
            declared = (self.profile.get("drone") or {}).get("type")
            self.var_source.set(declared if declared in sources
                                else (sources[0] if sources else ""))
        resumen = "\n".join(ps.sensor_summary(self.profile, s) for s in sources)
        avail = {s: ps.available_indices(self.profile, s) for s in sources}
        detalle = "\n".join(f"  indices {s}: {', '.join(v) if v else '(ninguno)'}"
                            for s, v in avail.items())
        self.lbl_sensor.config(text=f"{resumen}\n{detalle}")
        self.refresh_indices()

    def on_import_profile(self) -> None:
        p = filedialog.askopenfilename(title="Perfil de dron (.yaml)",
                                       filetypes=[("YAML", "*.yaml *.yml")])
        if not p:
            return
        try:
            dst = ps.import_drone_profile(Path(p))
        except ConfigError as e:
            messagebox.showerror("Perfil de dron", str(e))
            return
        self._refresh_drones()
        self.var_drone.set(dst.stem)
        self.on_pick_drone()
        self.log(f"[GUI] Perfil agregado: drones/{dst.name}", "info")

    # ------------------------------------------------------------- indices
    def refresh_indices(self) -> None:
        """Reconstruye el checklist: SOLO los indices que el perfil declara para
        el source elegido. Conserva lo ya marcado si sigue disponible."""
        for w in self.frm_indices.winfo_children():
            w.destroy()
        if not self.profile or not self.var_source.get():
            self.thr_vars.clear()
            self.refresh_thresholds()
            return
        prev = {k for k, v in self.index_vars.items() if v.get()}
        avail = ps.available_indices(self.profile, self.var_source.get())
        self.index_vars = {}
        for i, idx in enumerate(avail):
            var = tk.BooleanVar(value=idx in prev)
            var.trace_add("write", lambda *_: self.refresh_thresholds())
            self.index_vars[idx] = var
            ttk.Checkbutton(self.frm_indices, text=idx.upper(), variable=var,
                            width=10).grid(row=i, column=0, sticky="w")
            ttk.Label(self.frm_indices, text=ps.INDEX_INFO[idx]["desc"],
                      foreground="#555", wraplength=760, justify="left").grid(
                row=i, column=1, sticky="w", pady=1)
        if not avail:
            ttk.Label(self.frm_indices, foreground=COLOR_ERR,
                      text="El perfil no declara indices para este source.").grid(
                row=0, column=0, sticky="w")
        self.refresh_thresholds()

    def _set_all_indices(self, value: bool) -> None:
        for v in self.index_vars.values():
            v.set(value)

    def active_indices(self) -> list[str]:
        return [k for k, v in self.index_vars.items() if v.get()]

    def refresh_thresholds(self) -> None:
        for w in self.frm_thr.winfo_children():
            w.destroy()
        if self.var_mode.get() != "thresholds":
            ttk.Label(self.frm_thr, foreground="#666",
                      text="Modo cuartiles: los umbrales se calculan del propio "
                           "predio (p25/p50/p75).").grid(row=0, column=0, sticky="w")
            return
        act = self.active_indices()
        if not act:
            ttk.Label(self.frm_thr, foreground="#666",
                      text="Activa al menos un indice en la pestana Indices.").grid(
                row=0, column=0, sticky="w")
            return
        for i, idx in enumerate(act):
            self.thr_vars.setdefault(idx, tk.StringVar())
            ttk.Label(self.frm_thr, text=idx.upper(), width=10).grid(row=i, column=0,
                                                                     sticky="w")
            ttk.Entry(self.frm_thr, textvariable=self.thr_vars[idx], width=28).grid(
                row=i, column=1, sticky="w", pady=2)
            ttk.Label(self.frm_thr, foreground="#666",
                      text="vacio = cuartiles para este indice").grid(row=i, column=2,
                                                                      sticky="w", padx=8)

    # -------------------------------------------------------------- rutas
    def on_pick_ortho(self) -> None:
        p = filedialog.askopenfilename(title="Ortomosaico",
                                       filetypes=[("GeoTIFF", "*.tif *.tiff"),
                                                  ("Todos", "*.*")])
        if p:
            self.var_ortho.set(p)
            self._read_ortho()

    def _read_ortho(self) -> None:
        try:
            self.ortho_info = ps.read_ortho_info(Path(self.var_ortho.get()))
        except ConfigError as e:
            self.ortho_info = None
            self.lbl_ortho.config(text=str(e), foreground=COLOR_ERR)
            return
        i = self.ortho_info
        crs = i["crs"] or "SIN CRS"
        aviso = "" if i["crs_projected"] else "  [CRS no proyectado: areas erroneas]"
        self.lbl_ortho.config(
            text=f"{i['width']}x{i['height']} px | {i['count']} bandas | {crs} | "
                 f"pixel real {i['px_cm']:.2f} cm/px -> sufijo _{i['px_suffix']}"
                 f"{aviso}",
            foreground=COLOR_ERR if not i["crs_projected"] else COLOR_RUN)

    def on_pick_out(self) -> None:
        p = filedialog.askdirectory(title="Carpeta de salida")
        if p:
            self.var_out.set(p)

    def _sync_default_out(self) -> None:
        """La salida por defecto sigue al nombre mientras el usuario no la fije."""
        cur = self.var_out.get()
        base = str(ps.ROOT / "salidas")
        if not cur or cur.startswith(base):
            self.var_out.set(str(ps.ROOT / "salidas" / (self.var_name.get() or "salida")))

    # ------------------------------------------------------------- config
    def _refresh_configs(self) -> None:
        self.cmb_config["values"] = [NEW_CONFIG] + [p.name for p in ps.list_configs()]

    def on_pick_config(self, _evt=None) -> None:
        if self.var_config.get() != NEW_CONFIG:
            self.on_load_config()

    def on_load_config(self) -> None:
        """Modo edicion: un config existente puebla TODAS las pestanas."""
        sel = self.var_config.get()
        if sel == NEW_CONFIG:
            return
        path = ps.CONFIGS_DIR / sel
        try:
            cfg = ps.load_yaml(path)
        except ConfigError as e:
            messagebox.showerror("Config", str(e))
            return
        proj = cfg.get("project") or {}
        drone = str(proj.get("drone", ""))
        self.var_drone.set(Path(drone).stem if drone.endswith(".yaml") else drone)
        self.on_pick_drone(keep_source=True)
        self.var_source.set(proj.get("source", self.var_source.get()))
        self.var_name.set(proj.get("name", ""))
        self.var_ortho.set(str(ps.resolve(path.parent, proj.get("ortho", ""))))
        self.var_height.set(str(proj.get("flight_height_m") or ""))
        out = (cfg.get("output") or {}).get("dir", "")
        self.var_out.set(str(ps.resolve(path.parent, out)) if out else "")
        self._read_ortho()

        self.refresh_indices()
        wanted = cfg.get("indices") or []
        for idx, var in self.index_vars.items():
            var.set(idx in wanted)
        faltantes = [i for i in wanted if i not in self.index_vars]

        zones = cfg.get("zones") or {}
        thr = zones.get("thresholds") or {}
        self.var_mode.set("thresholds" if thr else zones.get("mode", "quartiles"))
        self.var_min_area.set(f"{float(zones.get('min_area_m2', ps.MIN_AREA_DEFAULT)):g}")
        self.refresh_thresholds()
        for idx, vals in thr.items():
            if idx in self.thr_vars:
                self.thr_vars[idx].set(", ".join(str(v) for v in vals))
        self.log(f"[GUI] Config cargado: {path.name}", "info")
        if faltantes:
            messagebox.showwarning(
                "Config",
                f"El config pide indices que el perfil no ofrece para "
                f"source={self.var_source.get()}: {faltantes}. Quedaron desmarcados.")

    def collect_config(self) -> tuple[dict, dict]:
        """Arma el dict del config desde la GUI y lo valida contra el perfil.
        Lanza ConfigError. Misma puerta que usa el CLI (ps.validate_project)."""
        if not self.profile:
            raise ConfigError("Elegi un perfil de dron.")
        name = self.var_name.get().strip()
        if not name:
            raise ConfigError("Falta el nombre del proyecto.")
        ortho = self.var_ortho.get().strip()
        if not ortho:
            raise ConfigError("Falta el ortomosaico.")
        info = ps.read_ortho_info(Path(ortho))     # legible? -> ConfigError si no
        out = self.var_out.get().strip()
        if not out:
            raise ConfigError("Falta la carpeta de salida.")

        height = self.var_height.get().strip()
        try:
            height_f = float(height.replace(",", ".")) if height else None
        except ValueError:
            raise ConfigError(f"Altura de vuelo invalida: '{height}'")

        raw_area = self.var_min_area.get().strip()
        try:
            min_area = float(raw_area.replace(",", "."))
        except ValueError:
            raise ConfigError(f"Area minima de poligono invalida: '{raw_area}'. "
                              "Debe ser un numero en m2 (ej. 50).")
        if min_area <= 0:
            raise ConfigError(f"Area minima de poligono debe ser > 0 m2; "
                              f"recibi {min_area:g}.")

        indices = self.active_indices()
        if not indices:
            raise ConfigError("No activaste ningun indice.")

        thresholds: dict[str, list[float]] = {}
        if self.var_mode.get() == "thresholds":
            for idx in indices:
                raw = self.thr_vars.get(idx, tk.StringVar()).get().strip()
                if not raw:
                    continue
                partes = [p for p in raw.replace(";", ",").split(",") if p.strip()]
                try:
                    vals = [float(p.strip().replace(" ", "")) for p in partes]
                except ValueError:
                    raise ConfigError(f"Umbrales de {idx.upper()} no numericos: '{raw}'")
                if len(vals) != 3 or sorted(vals) != vals:
                    raise ConfigError(
                        f"Umbrales de {idx.upper()} deben ser 3 valores crecientes "
                        f"(ej. 0.2, 0.4, 0.6); recibi: {vals}")
                thresholds[idx] = vals

        cfg = ps.build_config(
            name=name, ortho=ortho, drone=self.var_drone.get(),
            source=self.var_source.get(), indices=indices,
            mode=self.var_mode.get(), thresholds=thresholds,
            min_area_m2=min_area, flight_height_m=height_f, out_dir=out)
        ps.validate_project(cfg, self.profile)     # misma validacion que el CLI
        return cfg, info

    def save_config(self, verbose: bool = False) -> Path | None:
        try:
            cfg, _ = self.collect_config()
        except ConfigError as e:
            messagebox.showerror("Config invalido", str(e))
            return None
        path = ps.CONFIGS_DIR / f"{cfg['project']['name']}.yaml"
        ps.write_config(path, cfg)
        self._refresh_configs()
        self.var_config.set(path.name)
        self.log(f"[GUI] Config guardado: configs/{path.name}", "info")
        if verbose:
            messagebox.showinfo("Config", f"Guardado en configs/{path.name}")
        return path

    # ---------------------------------------------------------- ejecucion
    def on_dry_run(self) -> None:
        self._launch(dry_run=True)

    def on_run(self) -> None:
        self._launch(dry_run=False)

    def _launch(self, dry_run: bool) -> None:
        if self.proc is not None:
            messagebox.showwarning("Ejecucion", "Ya hay una corrida en curso.")
            return
        path = self.save_config()
        if path is None:
            return
        out = self.var_out.get().strip()
        self.out_dir_last = Path(out) if out else None
        self.saw_warn = False
        self._set_log("")
        n = len(self.active_indices())
        self.progress.config(mode="determinate", maximum=max(n, 1), value=0)

        cmd = [sys.executable, "-u", str(ENGINE), str(path)]
        if dry_run:
            cmd.append("--dry-run")
        self.log(f"[GUI] $ {' '.join(cmd)}", "info")
        self._set_state("Ejecutando...", COLOR_RUN, running=True)

        flags = 0
        if platform.system() == "Windows":
            # sin consola negra; grupo propio para poder matar el arbol completo
            flags = (subprocess.CREATE_NO_WINDOW
                     | subprocess.CREATE_NEW_PROCESS_GROUP)
        try:
            self.proc = subprocess.Popen(
                cmd, cwd=str(ps.ROOT), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", bufsize=1, creationflags=flags)
        except OSError as e:
            self.proc = None
            self._set_state(f"No se pudo lanzar el motor: {e}", COLOR_ERR, running=False)
            return
        threading.Thread(target=self._reader, args=(self.proc, dry_run),
                         daemon=True).start()

    def _reader(self, proc: subprocess.Popen, dry_run: bool) -> None:
        """Hilo lector: el stdout del motor va a la cola; la GUI nunca se bloquea."""
        try:
            for line in proc.stdout:            # type: ignore[union-attr]
                self.log_queue.put(line.rstrip("\n"))
        finally:
            code = proc.wait()
            self.log_queue.put(f"\x00DONE {code} {int(dry_run)}")

    def _drain_log(self) -> None:
        try:
            while True:
                line = self.log_queue.get_nowait()
                if isinstance(line, str) and line.startswith("\x00DONE "):
                    _, code, dry = line.split()
                    self._finish(int(code), bool(int(dry)))
                else:
                    self._handle_line(line)
        except queue.Empty:
            pass
        self.after(100, self._drain_log)

    def _handle_line(self, line: str) -> None:
        tag = ""
        if line.startswith("[ERROR]") or "Traceback" in line:
            tag = "err"
        elif line.startswith("[WARN]"):
            tag = "warn"
            self.saw_warn = True
        elif line.startswith("[OK]"):
            tag = "ok"
        elif line.startswith(("[PROGRESO]", "[DRY-RUN]", "==", "[GUI]")):
            tag = "info"
        if line.startswith("[PROGRESO] "):
            # "[PROGRESO] 1/2 tgi" -> barra + estado
            try:
                pos, idx = line.split(" ", 2)[1:]
                i, n = (int(x) for x in pos.split("/"))
                self.progress.config(maximum=n, value=i - 1)
                self._set_state(f"Procesando {idx.upper()} ({i}/{n})...",
                                COLOR_RUN, running=True)
            except (ValueError, IndexError):
                pass
        self.log(line, tag)

    def _finish(self, code: int, dry_run: bool) -> None:
        self.proc = None
        if code == 0:
            self.progress.config(value=self.progress["maximum"])
            if self.saw_warn:
                self._set_state("Terminado con advertencias (revisa el log).",
                                COLOR_WARN, running=False)
            else:
                self._set_state("Dry-run OK." if dry_run else "Listo. Salidas generadas.",
                                COLOR_OK, running=False)
        elif code in (1, -1, 3221225786, 4294967295):
            self._set_state(f"Fallo (exit {code}). Revisa el log.", COLOR_ERR,
                            running=False)
        else:
            self._set_state(f"Terminado con exit {code}.", COLOR_ERR, running=False)
        if getattr(self, "_cancelled", False):
            self._set_state("Cancelado por el usuario.", COLOR_WARN, running=False)
            self.progress.config(value=0)
            self._cancelled = False

    def on_cancel(self) -> None:
        if self.proc is None:
            return
        self._cancelled = True
        self.log("[GUI] Cancelando: matando el arbol de procesos...", "warn")
        self._kill_tree(self.proc)

    def _kill_tree(self, proc: subprocess.Popen) -> None:
        """Terminacion segura del ARBOL: rasterio/GDAL pueden dejar hijos, y
        matar solo el padre deja zombies. En Windows: taskkill /T /F."""
        try:
            if platform.system() == "Windows":
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                               capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.killpg(os.getpgid(proc.pid), 15)
        except Exception as e:
            self.log(f"[GUI] No se pudo matar el proceso: {e}", "err")
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    def _set_state(self, msg: str, color: str, running: bool) -> None:
        self.var_status.set(msg)
        self.lbl_status.config(foreground=color)
        self.btn_run.config(state="disabled" if running else "normal")
        self.btn_dry.config(state="disabled" if running else "normal")
        self.btn_cancel.config(state="normal" if running else "disabled")

    # ------------------------------------------------------------- salida
    def log(self, msg: str, tag: str = "") -> None:
        self.txt.config(state="normal")
        self.txt.insert("end", msg + "\n", tag or ())
        self.txt.see("end")
        self.txt.config(state="disabled")

    def _set_log(self, content: str) -> None:
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        if content:
            self.txt.insert("end", content)
        self.txt.config(state="disabled")

    def _open(self, path: Path) -> None:
        if not path.exists():
            messagebox.showwarning("Abrir", f"No existe todavia:\n{path}")
            return
        system = platform.system()
        if system == "Windows":
            os.startfile(str(path))            # type: ignore[attr-defined]
        elif system == "Darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def open_out_dir(self) -> None:
        out = self.out_dir_last or (Path(self.var_out.get())
                                    if self.var_out.get() else None)
        if out is None:
            messagebox.showwarning("Abrir", "No hay carpeta de salida definida.")
            return
        self._open(out)

    def open_report(self) -> None:
        out = self.out_dir_last or (Path(self.var_out.get())
                                    if self.var_out.get() else None)
        if out is None:
            messagebox.showwarning("Abrir", "No hay carpeta de salida definida.")
            return
        self._open(out / "reporte_indices.md")

    # -------------------------------------------------------------- cierre
    def on_close(self) -> None:
        if self.proc is not None:
            if not messagebox.askyesno(
                    "Salir", "Hay una corrida en curso. Si sales ahora se cancela "
                             "y las salidas quedaran incompletas.\n\n Salir igual?"):
                return
            self._kill_tree(self.proc)
        self.destroy()


if __name__ == "__main__":
    AgroGUI().mainloop()
