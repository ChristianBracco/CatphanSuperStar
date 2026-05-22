"""
analysis_notebook.py
--------------------
Finestra principale di analisi Catphan 700 con 4 tab (CTP682, CTP714, CTP515, CTP712).

Sostituisce il pipeline sequenziale: invece di aprire una finestra alla volta,
tutti i moduli sono accessibili in parallelo tramite un notebook ttk.

Ogni tab può essere rieseguito indipendentemente.
Al termine, "Genera Report" raccoglie i risultati da tutti i tab.
"""

import math
import os
import traceback
import base64
import tkinter as tk
try:
    from analysis_log import LogCapture, append_module_log, flush_log
    _LOG_OK = True
except ImportError:
    # analysis_log.py non trovato — log disabilitato silenziosamente
    import contextlib as _cl
    @_cl.contextmanager
    def LogCapture():
        class _C: text = ""
        yield _C()
    def append_module_log(*a, **kw): pass
    def flush_log(*a, **kw): pass
    _LOG_OK = False
try:
    from PIL import Image as _PilImage, ImageTk as _ImageTk
    _PIL_OK = True
except ImportError:
    _PIL_OK = False
from tkinter import ttk, messagebox

import numpy as np
import matplotlib
matplotlib.use("TkAgg")
import matplotlib.pyplot as plt
from matplotlib.figure import Figure as MplFigure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.patches import Circle as MplCircle, Rectangle as MplRect, Polygon as MplPolygon


# ==============================================================================
# NOTEBOOK PRINCIPALE
# ==============================================================================

class AnalysisNotebook:
    """
    Finestra con ttk.Notebook a 4 tab:
      - CTP682: sensitometria, spessore, PSF/MTF
      - CTP714: MTF gauge per gauge
      - CTP515: low contrast contornamento manuale
      - CTP712: uniformità (solo risultato automatico)

    Uso:
        nb = AnalysisNotebook(root, selected, output_dir)
        root.wait_window(nb.win)
        results = nb.results   # dict {ctp682: r682, ...}
        images  = nb.images    # dict {ctp682: path, ...}
    """

    # Default Catphan 700 — restano disponibili come attributi di classe
    # per retro-compatibilità con codice che potrebbe leggerli senza
    # istanziare la classe.
    TAB_TITLES = {
        "ctp682": "CTP682 — Sensitometria",
        "ctp714": "CTP714 — MTF / Risoluzione",
        "ctp515": "CTP515 — Low Contrast",
        "ctp712": "CTP712 — Uniformità",
    }
    TAB_ORDER = ["ctp682", "ctp714", "ctp515", "ctp712"]

    # Configurazioni per fantoccio. Le chiavi tecniche del 600 corrispondono
    # ai nomi dei file in catphan600/modules/ (ctp404, ctp591, ctp528,
    # ctp486); le etichette mostrano le sigle ufficiali del manuale 600
    # (CTP404, CTP591, CTP528, CTP515, CTP486). Per CTP515 sul 600 si
    # riusa lo stesso modulo del 700 (stessa fisica, stesso analyzer).
    _CFG_700 = {
        "tab_order": ["ctp682", "ctp714", "ctp515", "ctp712"],
        "tab_titles": {
            "ctp682": "CTP682 — Sensitometria",
            "ctp714": "CTP714 — MTF / Risoluzione",
            "ctp515": "CTP515 — Low Contrast",
            "ctp712": "CTP712 — Uniformità",
        },
        "title_label": "Catphan 700 — Analisi QC",
    }
    _CFG_600 = {
        "tab_order": ["ctp404", "ctp591", "ctp528", "ctp515", "ctp486"],
        "tab_titles": {
            "ctp404": "CTP404 — Sensitometria",
            "ctp591": "CTP591 — Slice Thickness",
            "ctp528": "CTP528 — MTF / Risoluzione",
            "ctp515": "CTP515 — Low Contrast",
            "ctp486": "CTP486 — Uniformità",
        },
        "title_label": "Catphan 600 — Analisi QC",
    }

    def __init__(self, root: tk.Tk, selected: dict, output_dir: str,
                 meta_info: dict | None = None,
                 phantom_model: str = "catphan700"):

        # Normalizza e seleziona la configurazione moduli/tab
        self.phantom_model = str(phantom_model).lower().replace(" ", "")
        cfg = self._CFG_600 if self.phantom_model == "catphan600" else self._CFG_700

        # Sovrascrive gli attributi di classe a livello di istanza:
        # per il 700 i valori sono identici al default → comportamento invariato.
        self.TAB_ORDER  = list(cfg["tab_order"])
        self.TAB_TITLES = dict(cfg["tab_titles"])
        self._title_label = cfg["title_label"]

        # Import moduli condizionato al phantom: per il 700 si usano i moduli
        # di catphan700.modules; per il 600 si usano quelli di
        # catphan600.modules (con riuso di catphan700.modules.ctp515 per
        # il modulo low-contrast condiviso).
        if self.phantom_model == "catphan600":
            from catphan600.modules import ctp404 as _ctp404
            from catphan600.modules import ctp591 as _ctp591
            from catphan600.modules import ctp528 as _ctp528
            from catphan600.modules import ctp486 as _ctp486
            from catphan700.modules import ctp515 as _ctp515  # condiviso
            self._mods = {
                "ctp404": _ctp404,
                "ctp591": _ctp591,
                "ctp528": _ctp528,
                "ctp515": _ctp515,
                "ctp486": _ctp486,
            }
        else:
            from catphan700.modules import ctp682 as _ctp682
            from catphan700.modules import ctp712 as _ctp712
            from catphan700.modules import ctp515 as _ctp515
            from catphan700.modules import ctp714 as _ctp714
            self._mods = {
                "ctp682": _ctp682,
                "ctp714": _ctp714,
                "ctp515": _ctp515,
                "ctp712": _ctp712,
            }

        # Normalizzazione chiavi modulo (compatibility layer):
        # alcune utility esterne (catphan700_custom.select_slices_interactively)
        # producono ancora dict con le chiavi vecchie ctp763/ctp764, mentre
        # AnalysisNotebook ora usa esclusivamente i nomi corretti del manuale
        # Catphan 600 (ctp404 = sensitometria, ctp528 = MTF). Traduciamo qui
        # all'ingresso, una sola volta, così il resto del notebook resta pulito.
        _KEY_ALIASES = {"ctp763": "ctp404", "ctp764": "ctp528"}
        if selected:
            selected = {
                _KEY_ALIASES.get(k, k): v for k, v in selected.items()
            }
        if meta_info:
            # Normalizza anche eventuali chiavi-prefisso in meta_info
            # (es. "ctp764_gauges" → "ctp528_gauges").
            normalized_meta = {}
            for k, v in meta_info.items():
                new_k = k
                for old, new in _KEY_ALIASES.items():
                    if k.startswith(old):
                        new_k = new + k[len(old):]
                        break
                normalized_meta[new_k] = v
            meta_info = normalized_meta

        self.selected   = selected
        self.output_dir = output_dir
        self.meta_info  = meta_info or {}   # salvato, non viene richiesto di nuovo
        self.results    = {}
        self.images     = {}
        # Stato per ogni tab: "idle" | "running" | "done" | "error"
        self._status    = {k: "idle" for k in self.TAB_ORDER}
        # Callback widgets per aggiornare i tab
        self._tab_widgets = {}
        # Controlla quali moduli includere nel report (default: tutti)
        self._include_in_report = {k: tk.BooleanVar(value=True)
                                   for k in self.TAB_ORDER}

        self.win = tk.Toplevel(root)
        self.win.title(self._title_label)
        self.win.state("zoomed")   # massimizza su Windows
        self.win.resizable(True, True)
        self.win.grab_set()

        self._build_ui()

    # ── Costruzione UI ──────────────────────────────────────────────────────

    def _build_ui(self):
        # ── Barra stato — creata PRIMA dei tab perché _set_status la usa ──────
        frm_status = tk.Frame(self.win, bg="#0f172a", pady=3)
        frm_status.pack(fill=tk.X, side=tk.BOTTOM)
        self._status_labels = {}
        for key in self.TAB_ORDER:
            lbl = tk.Label(frm_status, text=f"{key.upper()}: —",
                           bg="#0f172a", fg="#64748b",
                           font=("Cascadia Code", 8), padx=10)
            lbl.pack(side=tk.LEFT)
            self._status_labels[key] = lbl
        tk.Label(frm_status,
                 text="© S.C.I. Fisica Sanitaria · A.O. Mauriziano · cbracco@mauriziano.it",
                 bg="#0f172a", fg="#334155",
                 font=("Segoe UI", 7, "italic")).pack(side=tk.RIGHT, padx=10)

        # Barra superiore
        frm_top = tk.Frame(self.win, bg="#0f172a", pady=4)
        frm_top.pack(fill=tk.X)

        # Logo Mauriziano (base64 embedded)
        _LOGO_B64 = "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c01ib29sAAAAAABDcm5DYm9vbAAAAAAAQ250Q2Jvb2wAAAAAAExibHNib29sAAAAAABOZ3R2Ym9vbAAAAAAARW1sRGJvb2wAAAAAAEludHJib29sAAAAAABCY2tnT2JqYwAAAAEAAAAAAABSR0JDAAAAAwAAAABSZCAgZG91YkBv4AAAAAAAAAAAAEdybiBkb3ViQG/gAAAAAAAAAAAAQmwgIGRvdWJAb+AAAAAAAAAAAABCcmRUVW50RiNSbHQAAAAAAAAAAAAAAABCbGQgVW50RiNSbHQAAAAAAAAAAAAAAABSc2x0VW50RiNQeGxAUgAAAAAAAAAAAAp2ZWN0b3JEYXRhYm9vbAEAAAAAUGdQc2VudW0AAAAAUGdQcwAAAABQZ1BDAAAAAExlZnRVbnRGI1JsdAAAAAAAAAAAAAAAAFRvcCBVbnRGI1JsdAAAAAAAAAAAAAAAAFNjbCBVbnRGI1ByY0BZAAAAAAAAAAAAEGNyb3BXaGVuUHJpbnRpbmdib29sAAAAAA5jcm9wUmVjdEJvdHRvbWxvbmcAAAAAAAAADGNyb3BSZWN0TGVmdGxvbmcAAAAAAAAADWNyb3BSZWN0UmlnaHRsb25nAAAAAAAAAAtjcm9wUmVjdFRvcGxvbmcAAAAAADhCSU0D7QAAAAAAEABIAAAAAQACAEgAAAABAAI4QklNBCYAAAAAAA4AAAAAAAAAAAAAP4AAADhCSU0D8gAAAAAACgAA////////AAA4QklNBA0AAAAAAAQAAAAeOEJJTQQZAAAAAAAEAAAAHjhCSU0D8wAAAAAACQAAAAAAAAAAAQA4QklNJxAAAAAAAAoAAQAAAAAAAAACOEJJTQP1AAAAAABIAC9mZgABAGxmZgAGAAAAAAABAC9mZgABAKGZmgAGAAAAAAABADIAAAABAFoAAAAGAAAAAAABADUAAAABAC0AAAAGAAAAAAABOEJJTQP4AAAAAABwAAD/////////////////////////////A+gAAAAA/////////////////////////////wPoAAAAAP////////////////////////////8D6AAAAAD/////////////////////////////A+gAADhCSU0ECAAAAAAAEAAAAAEAAAJAAAACQAAAAAA4QklNBB4AAAAAAAQAAAAAOEJJTQQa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OjM2KzAxOjAwIiB4bXA6TWV0YWRhdGFEYXRlPSIyMDIyLTAzLTAxVDE5OjE1OjM2KzAxOjAwIiB4bXA6Q3JlYXRvclRvb2w9IkFkb2JlIFBob3Rvc2hvcCBDQyAyMDE4IChNYWNpbnRvc2gpIiBkYzpmb3JtYXQ9ImltYWdlL2pwZWciIHBob3Rvc2hvcDpDb2xvck1vZGU9IjMiIHBob3Rvc2hvcDpJQ0NQcm9maWxlPSJzUkdCIElFQzYxOTY2LTIuMSIgeG1wTU06SW5zdGFuY2VJRD0ieG1wLmlpZDo4M2RhYjkzZC0yOTJkLTQ4ZjItOWIxMS03ZDlmMmM2MmQ4ZTYiIHhtcE1NOkRvY3VtZW50SUQ9ImFkb2JlOmRvY2lkOnBob3Rvc2hvcDphZjAyNGFjZS1kNTU2LTUzNDAtYjUzOC1mNWFlNmNmM2ZiZTEiIHhtcE1NOk9yaWdpbmFsRG9jdW1lbnRJRD0ieG1wLmRpZDo2ZDZiM2UxNi01ZDBjLTQzMzctOWNlOS05MTE0Yjc1NzFlM2YiPiA8eG1wTU06SGlzdG9yeT4gPHJkZjpTZXE+IDxyZGY6bGkgc3RFdnQ6YWN0aW9uPSJjcmVhdGVkIiBzdEV2dDppbnN0YW5jZUlEPSJ4bXAuaWlkOjZkNmIzZTE2LTVkMGMtNDMzNy05Y2U5LTkxMTRiNzU3MWUzZiIgc3RFdnQ6d2hlbj0iMjAyMi0wMy0wMVQxNzoxODozOCswMTowMCIgc3RFdnQ6c29mdHdhcmVBZ2VudD0iQWRvYmUgUGhvdG9zaG9wIENDIDIwMTggKE1hY2ludG9zaCkiLz4gPHJkZjpsaSBzdEV2dDphY3Rpb249InNhdmVkIiBzdEV2dDppbnN0YW5jZUlEPSJ4bXAuaWlkOmU5N2E1NmU1LTkzOWUtNDQ1MS1hNzE5LWJmNDhkNGFmMjRkMSIgc3RFdnQ6d2hlbj0iMjAyMi0wMy0wMVQxOToxNTozNiswMTowMCIgc3RFdnQ6c29mdHdhcmVBZ2VudD0iQWRvYmUgUGhvdG9zaG9wIENDIDIwMTggKE1hY2ludG9zaCkiIHN0RXZ0OmNoYW5nZWQ9Ii8iLz4gPHJkZjpsaSBzdEV2dDphY3Rpb249ImNvbnZlcnRlZCIgc3RFdnQ6cGFyYW1ldGVycz0iZnJvbSBpbWFnZS90aWZmIHRvIGltYWdlL2pwZWciLz4gPHJkZjpsaSBzdEV2dDphY3Rpb249ImRlcml2ZWQiIHN0RXZ0OnBhcmFtZXRlcnM9ImNvbnZlcnRlZCBmcm9tIGltYWdlL3RpZmYgdG8gaW1hZ2UvanBlZyIvPiA8cmRmOmxpIHN0RXZ0OmFjdGlvbj0ic2F2ZWQiIHN0RXZ0Omluc3RhbmNlSUQ9InhtcC5paWQ6ODNkYWI5M2QtMjkyZC00OGYyLTliMTEtN2Q5ZjJjNjJkOGU2IiBzdEV2dDp3aGVuPSIyMDIyLTAzLTAxVDE5OjE1OjM2KzAxOjAwIiBzdEV2dDpzb2Z0d2FyZUFnZW50PSJBZG9iZSBQaG90b3Nob3AgQ0MgMjAxOCAoTWFjaW50b3NoKSIgc3RFdnQ6Y2hhbmdlZD0iLyIvPiA8L3JkZjpTZXE+IDwveG1wTU06SGlzdG9yeT4gPHhtcE1NOkRlcml2ZWRGcm9tIHN0UmVmOmluc3RhbmNlSUQ9InhtcC5paWQ6ZTk3YTU2ZTUtOTM5ZS00NDUxLWE3MTktYmY0OGQ0YWYyNGQxIiBzdFJlZjpkb2N1bWVudElEPSJ4bXAuZGlkOjZkNmIzZTE2LTVkMGMtNDMzNy05Y2U5LTkxMTRiNzU3MWUzZiIgc3RSZWY6b3JpZ2luYWxEb2N1bWVudElEPSJ4bXAuZGlkOjZkNmIzZTE2LTVkMGMtNDMzNy05Y2U5LTkxMTRiNzU3MWUzZiIvPiA8L3JkZjpEZXNjcmlwdGlvbj4gPC9yZGY6UkRGPiA8L3g6eG1wbWV0YT4gICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICA8P3hwYWNrZXQgZW5kPSJ3Ij8+/+4ADkFkb2JlAGQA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"
        if _PIL_OK:
            try:
                import io as _io
                _img_data = base64.b64decode(_LOGO_B64)
                _pil_img  = _PilImage.open(_io.BytesIO(_img_data))
                _h_logo   = 42
                _ratio    = _h_logo / _pil_img.height
                _pil_img  = _pil_img.resize(
                    (int(_pil_img.width * _ratio), _h_logo),
                    _PilImage.LANCZOS)
                _tk_logo  = _ImageTk.PhotoImage(_pil_img)
                _lbl_logo = tk.Label(frm_top, image=_tk_logo,
                                     bg="#0f172a", bd=0)
                _lbl_logo.image = _tk_logo
                _lbl_logo.pack(side=tk.LEFT, padx=(10, 6))
            except Exception as _e:
                print(f"[WARN] Logo: {_e}")

        frm_title = tk.Frame(frm_top, bg="#0f172a")
        frm_title.pack(side=tk.LEFT, padx=(4, 12))
        tk.Label(frm_title, text=self._title_label,
                 bg="#0f172a", fg="white",
                 font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(frm_title,
                 text="S.C.I. Fisica Sanitaria  ·  A.O. Ospedale Mauriziano",
                 bg="#0f172a", fg="#5eead4",
                 font=("Segoe UI", 8)).pack(anchor="w")

        self._lbl_global = tk.Label(frm_top, text="",
                                    bg="#0f172a", fg="#94a3b8",
                                    font=("Segoe UI", 9))
        self._lbl_global.pack(side=tk.LEFT, padx=6)

        tk.Button(frm_top, text="📄  Genera Report", width=18,
                  bg="#1d4ed8", fg="white", font=("Segoe UI", 10, "bold"),
                  command=self._generate_report
                  ).pack(side=tk.RIGHT, padx=8)
        tk.Button(frm_top, text="⟳  Ricalcola tab corrente", width=22,
                  bg="#475569", fg="white", font=("Segoe UI", 9),
                  command=self._rerun_current
                  ).pack(side=tk.RIGHT, padx=4)
        tk.Button(frm_top, text="📖  Documentazione", width=18,
                  bg="#0f4c81", fg="#93c5fd", font=("Segoe UI", 9),
                  command=self._open_docs
                  ).pack(side=tk.RIGHT, padx=4)

        # Notebook
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TNotebook",     background="#111827", borderwidth=0)
        style.configure("TNotebook.Tab", background="#1e293b", foreground="#94a3b8",
                                         padding=[14, 5], font=("Segoe UI", 9))
        style.map("TNotebook.Tab",
                  background=[("selected", "#0f172a")],
                  foreground=[("selected", "#facc15")])

        self.nb = ttk.Notebook(self.win)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self._tab_widgets = {}
        # Costruisce i frame dei tab (senza ancora eseguire le analisi)
        self._tab_widgets = {}

        for key in self.TAB_ORDER:

            if key not in self.selected:
                continue

            frame = tk.Frame(
                self.nb,
                bg="#0f172a"
            )

            self.nb.add(
                frame,
                text=self.TAB_TITLES[key]
            )

            # ==========================================================
            # CATPHAN 600
            # ==========================================================

            if self.phantom_model == "catphan600":

                # ------------------------------------------------------
                # CTP486 — NUOVO WIDGET INTERATTIVO
                # ------------------------------------------------------

                if key == "ctp486":

                    self._build_tab_486(frame)

                # ------------------------------------------------------
                # ALTRI MODULI → SISTEMA VECCHIO
                # ------------------------------------------------------

                else:

                    self._build_tab(
                        key,
                        frame
                    )

            # ==========================================================
            # CATPHAN 700
            # ==========================================================

            else:

                self._build_tab(
                    key,
                    frame
                )

        # Avvia le analisi iniziali DOPO che tutta la UI è montata
        self.win.after(100, self._run_initial_analyses)

    def _run_initial_analyses(self):

        """
        Avvia le analisi iniziali
        solo per i moduli legacy.
        """

        for key in self.TAB_ORDER:

            obj = self._tab_widgets.get(key)

            if obj is None:
                continue

            try:

                # --------------------------------------------------
                # vecchio sistema
                # --------------------------------------------------

                if callable(obj):

                    obj()

                # --------------------------------------------------
                # nuovo widget interattivo
                # --------------------------------------------------

                elif hasattr(obj, "recompute_all"):

                    obj.recompute_all()

            except Exception:

                print(
                    f"[WARN] {key} init fallito:\n"
                    f"{traceback.format_exc()}"
                )

            self.win.update_idletasks()

    def _build_tab(self, key: str, parent: tk.Frame):

        # ==========================================================
        # CATPHAN 700
        # ==========================================================

        if key == "ctp682":
            self._build_tab_682(parent)

        elif key == "ctp714":
            self._build_tab_714(parent)

        elif key == "ctp515":
            self._build_tab_515(parent)

        elif key == "ctp712":
            self._build_tab_712(parent)

        # ==========================================================
        # CATPHAN 600
        # ==========================================================

        elif key == "ctp404":
            self._build_tab_404(parent)

        elif key == "ctp591":
            self._build_tab_591(parent)

        elif key == "ctp528":
            self._build_tab_528(parent)



    def _build_tab_header(self, parent: tk.Frame, key: str,
                           info_text: str) -> tuple:
        """
        Crea il frame header standard per ogni tab con:
          - testo info slice (filename, z, ps…)
          - label risultato (vuota inizialmente, aggiornata dal modulo)
          - checkbox "Includi nel report"

        Ritorna (frm_header, lbl_result).
        """
        frm_h = tk.Frame(parent, bg="#1e3a5f", pady=3)
        frm_h.pack(fill=tk.X)

        tk.Label(frm_h, text=info_text,
                 bg="#1e3a5f", fg="#cbd5e1",
                 font=("Cascadia Code", 8)).pack(side=tk.LEFT, padx=8)

        # Checkbox "Includi nel report" — allineata a destra
        var = self._include_in_report[key]
        frm_chk = tk.Frame(frm_h, bg="#1e3a5f")
        frm_chk.pack(side=tk.RIGHT, padx=8)
        tk.Checkbutton(
            frm_chk, text="Includi nel report",
            variable=var,
            bg="#1e3a5f", fg="#a3e635",
            selectcolor="#1e3a5f",
            activebackground="#1e3a5f", activeforeground="#86efac",
            font=("Segoe UI", 8),
            command=lambda k=key: self._on_include_toggle(k)
        ).pack(side=tk.RIGHT)

        lbl_res = tk.Label(frm_h, text="", bg="#1e3a5f", fg="#86efac",
                           font=("Cascadia Code", 8))
        lbl_res.pack(side=tk.RIGHT, padx=12)

        return frm_h, lbl_res

    def _on_include_toggle(self, key: str):
        """Aggiorna l'aspetto del tab title quando si toglie/aggiunge dal report."""
        included = self._include_in_report[key].get()
        # Aggiorna il titolo del tab con indicatore visivo
        tab_title = self.TAB_TITLES[key]
        suffix    = "" if included else "  ✖ escluso"
        # Trova l'indice del tab nel notebook
        for i, tab_id in enumerate(self.nb.tabs()):
            if self.nb.tab(tab_id, "text").startswith(tab_title.split(" —")[0]):
                self.nb.tab(tab_id, text=tab_title + suffix)
                break

    # ── Tab CTP682 ──────────────────────────────────────────────────────────

    def _build_tab_682(self, parent: tk.Frame):
        """Embeda Ctp682RoiReviewWidget nel tab."""
        from catphan700_custom import Ctp682RoiReviewWindow
        sl = self.selected["ctp682"]

        # Header tab
        info = (f"CTP682  {sl.filename}  z={sl.slice_location:.0f}mm  "
                f"ps={sl.pixel_spacing_mm:.4f}mm/px  Z_nom={sl.slice_thickness_mm}mm")
        frm_h, lbl_res = self._build_tab_header(parent, "ctp682", info)

        # ── Banner di warning se la slice sembra sbagliata ─────────────────
        arr_check = sl.pixel_array.astype(float)
        max_hu    = float(arr_check.max())
        n_high    = int(np.sum(arr_check > 200))
        n_tissue  = int(np.sum((arr_check > -100) & (arr_check < 200)))
        slice_ok  = (max_hu > 500) and (n_high > 10) and (n_tissue > 500)
        if not slice_ok:
            msg = (f"⚠  ATTENZIONE: questa slice potrebbe essere sbagliata!  "
                   f"HU max = {max_hu:.0f}  —  pixel >200 HU: {n_high}  —  "
                   f"pixel materiali (-100..200): {n_tissue}\n"
                   f"Una slice CTP682 corretta deve contenere Teflon (>800 HU) e "
                   f"Bone 50% (>600 HU). Torna alla selezione e scegli una slice "
                   f"più centrale del modulo sensitometrico.")
            frm_warn = tk.Frame(parent, bg="#7f1d1d", pady=4)
            frm_warn.pack(fill=tk.X)
            tk.Label(frm_warn, text=msg, bg="#7f1d1d", fg="#fecaca",
                     font=("Segoe UI", 9, "bold"), justify=tk.LEFT,
                     wraplength=900).pack(padx=12, pady=2)

        # Frame contenitore per il viewer
        frm_viewer = tk.Frame(parent, bg="#0f172a")
        frm_viewer.pack(fill=tk.BOTH, expand=True)

        def _run():
            # Distrugge il viewer precedente se presente
            for w in frm_viewer.winfo_children():
                w.destroy()
            try:
                # Usa il viewer embedded (frame-based)
                viewer = Ctp682RoiReviewWidget(frm_viewer, sl, meta_info=self.meta_info)
                # Pulsante Calcola nel viewer chiama questa callback
                def _on_confirm(data):
                    self._finalize_682(data, sl, lbl_res)
                viewer.on_confirm = _on_confirm
            except Exception:
                tk.Label(frm_viewer, text=f"Errore:\n{traceback.format_exc()}",
                         bg="#0f172a", fg="#f87171", font=("Cascadia Code", 8),
                         justify=tk.LEFT).pack(padx=8, pady=8)

        self._tab_widgets["ctp682"] = _run

    def _finalize_682(self, data, sl, lbl_res):
        from catphan700.modules import ctp682 as _ctp682
        import catphan700_custom as _main
        try:
            positions  = data.get("positions")  or None
            ramp_rect  = data.get("ramp_rect")  or None
            bead_ramps = data.get("bead_ramps") or None
            psf_pins   = data.get("psf_pins")   or None

            with LogCapture() as _log682:
                res = _ctp682.analyze_ctp682(
                    sl, positions=positions,
                    ramp_rect=ramp_rect, bead_ramps=bead_ramps, psf_pins=psf_pins)
            img_path = _ctp682.plot_ctp682(sl, res, self.output_dir)
            append_module_log("ctp682", sl, res, _log682.text,
                              self.output_dir, self.meta_info)

            # Immagine DICOM con rampe + pin PSF
            try:
                _ctp682.save_dicom_ramp_psf(
                    sl, res, self.output_dir,
                    bead_ramps=bead_ramps,
                    psf_pins=psf_pins)
            except Exception:
                pass

            if res.psf_pins_data:
                try:
                    psf_p = _ctp682.plot_psf_report(
                        sl.pixel_array, res.psf_pins_data,
                        sl.pixel_spacing_mm, self.output_dir,
                        freq_lpmm=res.psf_mtf_freq, mtf_mean=res.psf_mtf_values,
                        mtf50=res.psf_mtf_50, mtf10=res.psf_mtf_10,
                        mtf02=res.psf_mtf_02)
                    res.psf_img_path = psf_p
                except Exception:
                    pass

            self.results["ctp682"] = res
            self.images["ctp682"]  = img_path
            self._set_status("ctp682", "done")
            lin = "PASS" if res.linearity_passed else "FAIL"
            th  = "PASS" if res.thickness_passed else "FAIL"
            lbl_res.config(
                text=f"Linearità {lin}  |  Spessore {th}  "
                     f"|  Z={res.meas_thickness_mm}mm  "
                     f"|  MTF50={res.psf_mtf_50:.3f}lp/mm  "
                     f"|  E_eff={res.effective_kev}keV",
                fg="#86efac" if lin == "PASS" else "#facc15")
        except Exception:
            self._set_status("ctp682", "error")
            lbl_res.config(text=f"Errore analisi: {traceback.format_exc()[:80]}",
                           fg="#f87171")

    # ── Tab CTP714 ──────────────────────────────────────────────────────────

    def _build_tab_714(self, parent: tk.Frame):
        """CTP714 — 2 colonne: sinistra=immagine, destra=tabella+schema+registra"""
        from catphan700.modules import ctp714 as _ctp714

        sl  = self.selected["ctp714"]
        res = _ctp714.Ctp714Results()
        res.recon_filter = (str(getattr(sl,"protocol_name","") or "") or
                            str(getattr(sl,"kvp","") or ""))

        info = f"CTP714  {sl.filename}  z={sl.slice_location:.0f}mm"
        frm_h, lbl_res = self._build_tab_header(parent, "ctp714", info)

        kvp   = str(getattr(sl,"kvp",               None) or "—")
        ma    = str(getattr(sl,"tube_current",       None) or "—")
        ms    = str(getattr(sl,"exposure_time",      None) or "—")
        thick = str(getattr(sl,"slice_thickness_mm", None) or "—")
        recon = str(getattr(sl,"protocol_name",      None) or "—")
        ps    = sl.pixel_spacing_mm

        frm_cols = tk.Frame(parent, bg="#0f172a")
        frm_cols.pack(fill=tk.BOTH, expand=True)

        # ══ SINISTRA: parametri + slider + immagine ═══════════════════════════
        frm_L = tk.Frame(frm_cols, bg="#0f172a")
        frm_L.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        frm_params = tk.Frame(frm_L, bg="#1e293b", pady=5)
        frm_params.pack(fill=tk.X, padx=4, pady=(4,2))
        for i,(lbl,val,unit) in enumerate([
            ("kVp",kvp,"kV"), ("mA",ma,"mA"), ("ms",ms,"ms"),
            ("Spessore",thick,"mm"), ("Filtro",recon,""),
            ("px",f"{ps:.4f}","mm"), ("Nyquist",f"{0.5/ps*10:.1f}","lp/cm"),
        ]):
            fc = tk.Frame(frm_params, bg="#1e293b")
            fc.grid(row=i//4, column=i%4, padx=10, pady=2, sticky="w")
            tk.Label(fc,text=lbl+":",bg="#1e293b",fg="#64748b",
                     font=("Segoe UI",7)).pack(anchor="w")
            tk.Label(fc,text=f"{val} {unit}".strip(),bg="#1e293b",fg="#e2e8f0",
                     font=("Cascadia Code",8,"bold")).pack(anchor="w")

        arr714  = sl.pixel_array.astype(np.float32)
        _tissue = arr714[arr714>-500]
        _wl714  = [float(np.percentile(_tissue,50)) if _tissue.size>0 else 0.0]
        _ww714  = [1500.0]; _zoom714=[1.0,None]; _cv714=[None]

        frm_wlww = tk.Frame(frm_L, bg="#1e293b")
        frm_wlww.pack(fill=tk.X, padx=4, pady=(0,2))
        v_min=float(arr714.min()); v_max=float(arr714.max())
        wl_var=tk.DoubleVar(value=round(_wl714[0]))
        ww_var=tk.DoubleVar(value=round(_ww714[0]))
        zm_var=tk.DoubleVar(value=1.0)

        def _redraw714(_=None):
            _wl714[0]=wl_var.get(); _ww714[0]=ww_var.get(); _zoom714[0]=zm_var.get()
            if _cv714[0] is None: return
            ax=_cv714[0].figure.axes[0]; ax.clear()
            h_im,w_im=arr714.shape
            ax.imshow(arr714,cmap="gray",vmin=_wl714[0]-_ww714[0]/2,
                      vmax=_wl714[0]+_ww714[0]/2,origin="upper",
                      interpolation="nearest",extent=[0,w_im,h_im,0])
            zc=_zoom714[1]; z=_zoom714[0]
            if z>1.01 and zc is not None:
                hw=w_im/(2*z); hh=h_im/(2*z)
                ax.set_xlim(max(0,zc[0]-hw),min(w_im,zc[0]+hw))
                ax.set_ylim(min(h_im,zc[1]+hh),max(0,zc[1]-hh))
            ax.axis("off")
            ax.set_title(f"WL={int(_wl714[0])}  WW={int(_ww714[0])}  Z={z:.1f}×",
                         fontsize=8,color="#94a3b8")
            _cv714[0].draw_idle()

        for _lb,_vr,_lo,_hi,_rs in [
            ("WL:",wl_var,v_min,v_max,1),
            ("WW:",ww_var,1,max(1,v_max-v_min),1),
            ("Z:", zm_var,1.0,8.0,0.1),
        ]:
            tk.Label(frm_wlww,text=_lb,bg="#1e293b",fg="#94a3b8",
                     font=("Segoe UI",8)).pack(side=tk.LEFT,padx=(4,0))
            tk.Label(frm_wlww,textvariable=_vr,width=5,
                     font=("Cascadia Code",7),bg="#1e293b",fg="#e2e8f0",
                     anchor="e").pack(side=tk.LEFT,padx=(0,2))
            tk.Scale(frm_wlww,variable=_vr,from_=_lo,to=_hi,
                     resolution=_rs,orient=tk.HORIZONTAL,length=110,
                     showvalue=False,bg="#1e293b",highlightthickness=0,
                     command=_redraw714).pack(side=tk.LEFT,padx=(0,4))
        tk.Button(frm_wlww,text="Auto",font=("Segoe UI",7),bg="#475569",fg="white",
                  command=lambda:[wl_var.set(round(_wl714[0])),ww_var.set(1500),
                                  zm_var.set(1.0),_redraw714()]
                  ).pack(side=tk.LEFT,padx=2)
        tk.Label(frm_wlww,text="Scroll=zoom",bg="#1e293b",fg="#475569",
                 font=("Segoe UI",7,"italic")).pack(side=tk.LEFT,padx=4)

        frm_preview = tk.Frame(frm_L, bg="#0f172a")
        frm_preview.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0,4))

        # ══ DESTRA: tabella + schema + spinbox ════════════════════════════════
        frm_R = tk.Frame(frm_cols, bg="#111827", width=480)
        frm_R.pack(side=tk.RIGHT, fill=tk.Y)
        frm_R.pack_propagate(False)

        tk.Label(frm_R,text="Tabella mire CTP714 — lp/cm ↔ Gap size",
                 bg="#1e3a5f",fg="white",
                 font=("Segoe UI",8,"bold")).pack(fill=tk.X,pady=(0,1))
        frm_th = tk.Frame(frm_R, bg="#1e3a5f"); frm_th.pack(fill=tk.X)
        for hdr,w in [("lp/cm",38),("Gap mm",54),("lp/cm",38),
                      ("Gap mm",54),("lp/cm",38),("Gap mm",54)]:
            tk.Label(frm_th,text=hdr,bg="#1e3a5f",fg="#cbd5e1",
                     font=("Cascadia Code",7,"bold"),width=w//7,
                     anchor="center").pack(side=tk.LEFT,ipadx=1,ipady=1,padx=1)

        LP_GAP=[
            (1,5.000),(2,2.500),(3,1.670),(4,1.250),(5,1.000),
            (6,0.830),(7,0.710),(8,0.630),(9,0.560),(10,0.500),
            (11,0.450),(12,0.420),(13,0.380),(14,0.360),(15,0.330),
            (16,0.310),(17,0.290),(18,0.280),(19,0.260),(20,0.250),
            (21,0.240),(22,0.230),(23,0.220),(24,0.210),(25,0.200),
            (26,0.190),(27,0.1850),(28,0.1780),(29,0.1720),(30,0.1670),
        ]
        _vis_var=tk.IntVar(value=0); _row_lbl=[]
        BG_E,BG_O="#1e293b","#0f172a"
        for ri in range(10):
            fr=tk.Frame(frm_R,bg=BG_E if ri%2==0 else BG_O); fr.pack(fill=tk.X)
            for ci in range(3):
                lp,gap=LP_GAP[ri+ci*10]; bg=fr["bg"]
                ll=tk.Label(fr,text=str(lp),bg=bg,fg="#93c5fd",
                            font=("Cascadia Code",7),width=5,anchor="e")
                ll.pack(side=tk.LEFT,padx=(4,0),pady=1)
                lg=tk.Label(fr,text=f"{gap:.4f}",bg=bg,fg="#e2e8f0",
                            font=("Cascadia Code",7),width=7,anchor="e")
                lg.pack(side=tk.LEFT,padx=(1,6),pady=1)
                _row_lbl.append((lp,ll,lg))

        def _hl(*_):
            # Il trace scatta anche durante la digitazione (campo vuoto/parziale)
            try:
                sel = _vis_var.get()
            except (tk.TclError, ValueError):
                return   # campo non ancora valido, ignora
            for lp_v,ll,lg in _row_lbl:
                if lp_v==sel:
                    ll.config(fg="#facc15",font=("Cascadia Code",7,"bold"))
                    lg.config(fg="#facc15",font=("Cascadia Code",7,"bold"))
                else:
                    ll.config(fg="#93c5fd",font=("Cascadia Code",7))
                    lg.config(fg="#e2e8f0",font=("Cascadia Code",7))
        _vis_var.trace_add("write",_hl)

        # Schema mire
        _schema714=tk.Canvas(frm_R,width=440,height=440,
                             bg="#0a0f1e",highlightthickness=1,
                             highlightbackground="#334155")
        _schema714.pack(fill=tk.X,padx=4,pady=(4,2))
        _draw_714_schema(_schema714, ps,
                         flip_h=bool((self.meta_info or {}).get("flip_h", False)))

        frm_obs=tk.Frame(frm_R,bg="#0f172a",pady=8); frm_obs.pack(fill=tk.X,padx=8)
        tk.Label(frm_obs,text="Max lp/cm visibili:",bg="#0f172a",fg="#94a3b8",
                 font=("Segoe UI",9)).pack(side=tk.LEFT,padx=(0,8))
        tk.Spinbox(frm_obs,from_=0,to=30,textvariable=_vis_var,width=5,
                   font=("Cascadia Code",14),bg="#1e293b",fg="#facc15",
                   buttonbackground="#334155",
                   justify=tk.CENTER).pack(side=tk.LEFT)
        tk.Label(frm_obs,text="lp/cm",bg="#0f172a",fg="#64748b",
                 font=("Segoe UI",9)).pack(side=tk.LEFT,padx=6)
        tk.Button(frm_obs,text="✔  Registra",width=14,bg="#1a7f3c",fg="white",
                  font=("Segoe UI",9,"bold"),
                  command=lambda:_confirm()).pack(side=tk.LEFT,padx=12)

        def _run():
            for w in frm_preview.winfo_children(): w.destroy()
            try:
                fig=MplFigure(figsize=(5,5),facecolor="#111827")
                ax=fig.add_subplot(111); h_im,w_im=arr714.shape
                ax.imshow(arr714,cmap="gray",
                          vmin=_wl714[0]-_ww714[0]/2,vmax=_wl714[0]+_ww714[0]/2,
                          origin="upper",interpolation="nearest",
                          extent=[0,w_im,h_im,0])
                ax.axis("off"); ax.set_facecolor("#111827")
                ax.set_title(f"CTP714  WL={int(_wl714[0])}  WW={int(_ww714[0])}",
                             fontsize=8,color="#94a3b8")
                fig.tight_layout(pad=0.1)
                cv=FigureCanvasTkAgg(fig,master=frm_preview)
                _cv714[0]=cv; cv.draw()
                cv.get_tk_widget().pack(fill=tk.BOTH,expand=True)
                def _scr(e):
                    if e.xdata is None: return
                    f=1.25 if e.button=="up" else 1/1.25
                    _zoom714[0]=max(1.0,min(8.0,_zoom714[0]*f))
                    _zoom714[1]=(e.xdata,e.ydata)
                    zm_var.set(round(_zoom714[0],1)); _redraw714()
                cv.mpl_connect("scroll_event",_scr)
            except Exception:
                tk.Label(frm_preview,
                         text="Preview:\n"+traceback.format_exc(),
                         bg="#0f172a",fg="#f87171",
                         font=("Cascadia Code",7)).pack(padx=8,pady=8)

        def _confirm():
            try:
                vis = _vis_var.get()
            except (tk.TclError, ValueError):
                vis = 0
            res.max_visible_lp_cm=float(vis) if vis>0 else 0.0
            res.recon_filter=recon if recon!="—" else ""
            self.results["ctp714"]=res; self._set_status("ctp714","done")
            append_module_log("ctp714", self.selected["ctp714"], res, "",
                              self.output_dir, self.meta_info)
            vis_str=f"≤ {vis} lp/cm" if vis>0 else "non dichiarato"
            lbl_res.config(text=f"Mire visibili: {vis_str}  |  Filtro: {recon}",
                           fg="#86efac")

        self._tab_widgets["ctp714"] = _run


    # ── Tab CTP515 ──────────────────────────────────────────────────────────

    def _build_tab_515(self, parent: tk.Frame):
        from catphan700.modules import ctp515 as _ctp515
        sl       = self.selected["ctp515"]

        # Centro da CTP682 se disponibile — molto più preciso (inserti HU alti)
        def _center_682():
            r = self.results.get("ctp682")
            if r and hasattr(r, "phantom_center_rc") and r.phantom_center_rc != (0, 0):
                return r.phantom_center_rc
            return None

        res_auto = [_ctp515.analyze_ctp515(
            sl, center_override=_center_682(),
            flip_h=bool((self.meta_info or {}).get("flip_h", False)))]

        info = f"CTP515  {sl.filename}  z={sl.slice_location:.0f}mm"
        frm_h, lbl_res = self._build_tab_header(parent, "ctp515", info)

        frm_viewer = tk.Frame(parent, bg="#0f172a")
        frm_viewer.pack(fill=tk.BOTH, expand=True)

        def _run():
            for w in frm_viewer.winfo_children():
                w.destroy()
            res_auto[0] = _ctp515.analyze_ctp515(
                sl, center_override=_center_682(),
                flip_h=bool((self.meta_info or {}).get("flip_h", False)))
            try:
                Ctp515ViewerWidget(frm_viewer, sl, res_auto[0],
                                   on_confirm=lambda r: _on_confirm(r),
                                   meta_info=self.meta_info)
            except Exception:
                tk.Label(frm_viewer,
                         text=f"Errore:\n{traceback.format_exc()}",
                         bg="#0f172a", fg="#f87171",
                         font=("Cascadia Code", 8), justify=tk.LEFT
                         ).pack(padx=8, pady=8)

        def _on_confirm(r):
            self.results["ctp515"] = r
            try:
                img = _ctp515.plot_ctp515(sl, r, self.output_dir)
                self.images["ctp515"] = img
            except Exception:
                pass
            append_module_log("ctp515", sl, r, "",
                              self.output_dir, self.meta_info)
            self._set_status("ctp515", "done")
            lbl_res.config(
                text=f"Visibili: {r.n_visible}/{len(r.rois)}  "
                     + ("PASS" if r.passed else "FAIL"),
                fg="#86efac" if r.passed else "#facc15")

        self._tab_widgets["ctp515"] = _run

    # ── Tab CTP712 ──────────────────────────────────────────────────────────

    def _build_tab_712(self, parent: tk.Frame):
        from catphan700.modules import ctp712 as _ctp712
        sl  = self.selected["ctp712"]
        arr = sl.pixel_array.astype(float)
        ps  = sl.pixel_spacing_mm

        info = f"CTP712  {sl.filename}  z={sl.slice_location:.0f}mm"
        frm_h, lbl_res = self._build_tab_header(parent, "ctp712", info)
        lbl_res.config(text="Calcolo in corso…", fg="#94a3b8")

        # Toolbar
        frm_btn = tk.Frame(parent, bg="#0f172a")
        frm_btn.pack(fill=tk.X, pady=2, padx=8)
        tk.Label(frm_btn, text="Drag centro CYAN = sposta centro phantom",
                 bg="#0f172a", fg="#94a3b8", font=("Segoe UI", 8, "italic")
                 ).pack(side=tk.LEFT, padx=8)
        tk.Button(frm_btn, text="✔  Calcola / Conferma", width=20,
                  bg="#1a7f3c", fg="white", font=("Segoe UI", 10, "bold"),
                  command=lambda: _confirm()
                  ).pack(side=tk.RIGHT, padx=8)
        tk.Button(frm_btn, text="⟳  Auto centro", width=14,
                  command=lambda: _auto_center()
                  ).pack(side=tk.RIGHT, padx=4)

        # WL/WW slider
        frm_sl = tk.Frame(parent, bg="#0f172a")
        frm_sl.pack(fill=tk.X, padx=8, pady=2)
        v_min = float(np.percentile(arr, 1)); v_max = float(np.percentile(arr, 99))
        # Guard: arr[arr > -500] potrebbe essere vuoto (slice fuori phantom)
        _tissue = arr[arr > -500]
        if _tissue.size > 0:
            wl_init = float(np.mean(_tissue))
            ww_init = float(np.std(_tissue) * 4) or 400.0
        else:
            wl_init = float((v_min + v_max) / 2)
            ww_init = float(v_max - v_min) or 400.0
        wl_var = tk.DoubleVar(value=round(wl_init))
        ww_var = tk.DoubleVar(value=round(ww_init))
        zoom_var = tk.DoubleVar(value=1.0)
        _zoom_info = [1.0, None]

        def _on_wlww(_=None):
            _zoom_info[0] = zoom_var.get(); _redraw()

        for txt, var, lo, hi in [("WL:", wl_var, v_min, v_max),
                                  ("WW:", ww_var, 1, max(1, v_max - v_min)),
                                  ("Zoom:", zoom_var, 1.0, 6.0)]:
            tk.Label(frm_sl, text=txt, bg="#0f172a", fg="#94a3b8",
                     font=("Segoe UI", 8)).pack(side=tk.LEFT)
            tk.Label(frm_sl, textvariable=var, width=6,
                     font=("Cascadia Code", 8), anchor="e").pack(side=tk.LEFT, padx=(1, 3))
            res_sl = 1 if hi > 2 else 0.1
            tk.Scale(frm_sl, variable=var, from_=lo, to=hi, resolution=res_sl,
                     orient=tk.HORIZONTAL, length=130, showvalue=False,
                     bg="#0f172a", highlightthickness=0,
                     command=_on_wlww).pack(side=tk.LEFT, padx=(0, 8))
        tk.Button(frm_sl, text="Auto", font=("Segoe UI", 8), bg="#64748b", fg="white",
                  command=lambda: [wl_var.set(round(wl_init)), ww_var.set(round(ww_init)),
                                   zoom_var.set(1.0), _redraw()]
                  ).pack(side=tk.LEFT, padx=2)

        # Figure: immagine + tabella
        fig = MplFigure(figsize=(14, 6))
        fig.patch.set_facecolor("#111827")
        ax_img = fig.add_subplot(121)
        ax_bar = fig.add_subplot(122)
        canvas = FigureCanvasTkAgg(fig, master=parent)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        # Stato centro e risultato
        from catphan700_custom import find_phantom_center_large as _fpc, circular_roi_mask as _crm
        _center = list(_fpc(arr, ps, phantom_radius_mm=100.0))
        _res    = [None]   # risultato analisi corrente
        _drag   = [False]
        _drag_off = [None]

        # Parametri ROI mutabili (slider + drag bordo)
        ROI_R_MM  = [_ctp712.ROI_RADIUS_MM]   # 10mm (diam 20mm — ACR / IPEM 91)
        DIST_MM   = [_ctp712.ROI_DIST_MM]     # 80mm (Catphan 700 Manual, pag. 22)
        # Stato drag: None | "center" | "roi_border"
        _drag_what = [None]

        def _rpx():  return max(3, int(ROI_R_MM[0] / ps))
        def _dpx():  return max(5, int(DIST_MM[0]  / ps))

        def _roi_positions(cy, cx):
            d = _dpx()
            return {
                "Centro": (int(cy),     int(cx)),
                "Top":    (int(cy - d), int(cx)),
                "Bottom": (int(cy + d), int(cx)),
                "Right":  (int(cy),     int(cx + d)),
                "Left":   (int(cy),     int(cx - d)),
            }

        ROI_COLORS = {"Centro": "#60a5fa", "Top": "#34d399", "Bottom": "#f87171",
                      "Right": "#fbbf24", "Left": "#a78bfa"}

        # Slider raggio ROI e distanza periferica
        frm_roi = tk.Frame(parent, bg="#0f172a")
        frm_roi.pack(fill=tk.X, padx=8, pady=1)
        tk.Label(frm_roi, text="Raggio ROI:", bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 8)).pack(side=tk.LEFT)
        roi_r_var = tk.DoubleVar(value=ROI_R_MM[0])
        tk.Scale(frm_roi, variable=roi_r_var, from_=3.0, to=20.0, resolution=0.5,
                 orient=tk.HORIZONTAL, length=100, showvalue=True,
                 bg="#0f172a", highlightthickness=0,
                 command=lambda _: [ROI_R_MM.__setitem__(0, roi_r_var.get()), _redraw()]
                 ).pack(side=tk.LEFT, padx=(2, 8))
        tk.Label(frm_roi, text="mm   Dist. periferica:", bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 8)).pack(side=tk.LEFT)
        dist_var = tk.DoubleVar(value=DIST_MM[0])
        tk.Scale(frm_roi, variable=dist_var, from_=20.0, to=80.0, resolution=1.0,
                 orient=tk.HORIZONTAL, length=100, showvalue=True,
                 bg="#0f172a", highlightthickness=0,
                 command=lambda _: [DIST_MM.__setitem__(0, dist_var.get()), _redraw()]
                 ).pack(side=tk.LEFT, padx=(2, 8))
        tk.Label(frm_roi, text="mm", bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 8)).pack(side=tk.LEFT)

        # Tolleranza draggabile nel bar chart
        _tol_drag = [float(_ctp712.UNIFORMITY_TOLERANCE)]
        _drag_tol = [False]

        def _redraw():
            wl = wl_var.get(); ww = ww_var.get()
            zoom = _zoom_info[0]; zc = _zoom_info[1]
            h_img, w_img = arr.shape
            cy, cx = _center
            rpx = _rpx()

            ax_img.clear()
            ax_img.imshow(arr, cmap="gray", vmin=wl-ww/2, vmax=wl+ww/2,
                          origin="upper", extent=[0, w_img, h_img, 0])
            if zoom > 1.01 and zc is not None:
                hw = w_img/(2*zoom); hh = h_img/(2*zoom)
                ax_img.set_xlim(max(0, zc[0]-hw), min(w_img, zc[0]+hw))
                ax_img.set_ylim(min(h_img, zc[1]+hh), max(0, zc[1]-hh))

            r_ph = 75.0 / ps
            ax_img.add_patch(MplCircle((cx, cy), r_ph,
                                       color="cyan", fill=False, lw=1, ls="--", alpha=0.4))
            ax_img.plot(cx, cy, "+c", ms=12, lw=2, zorder=5)

            rois = _roi_positions(cy, cx)
            vals = {}
            for name, (r, c) in rois.items():
                color = ROI_COLORS[name]
                ax_img.add_patch(MplCircle((c, r), rpx,
                                           color=color, fill=False, lw=2))
                mask = _crm(arr.shape, (r, c), rpx)
                vals_px = arr[mask] if mask.sum() > 0 else np.array([0.0])
                mean_val = float(np.mean(vals_px))
                std_val  = float(np.std(vals_px))
                vals[name] = mean_val
                import matplotlib.patheffects as _pe
                _stroke = [_pe.withStroke(linewidth=3, foreground="black")]
                # Font proporzionale al raggio ROI in pixel
                _fs = max(7, min(10, int(rpx * 0.45)))
                # Media ± sigma al centro
                ax_img.text(c, r,
                            f"{mean_val:.1f}\n\u00b1{std_val:.1f}",
                            color=color, fontsize=_fs,
                            ha="center", va="center", fontweight="bold",
                            linespacing=1.2,
                            path_effects=_stroke)
                # Nome ROI sopra il cerchio
                ax_img.text(c, r - rpx - 3, name, color=color,
                            fontsize=_fs, ha="center", va="bottom",
                            fontweight="bold",
                            path_effects=_stroke)

            ax_img.axis("off"); ax_img.set_facecolor("#111827")
            ax_img.set_title(f"CTP712  WL={int(wl)}  WW={int(ww)}  "
                             f"R={ROI_R_MM[0]:.1f}mm  D={DIST_MM[0]:.0f}mm\n"
                             f"Centro: row={int(cy)} col={int(cx)}",
                             fontsize=8, color="white")

            ax_bar.clear()
            if vals.get("Centro") is not None:
                centro = vals["Centro"]
                names_p = ["Top", "Bottom", "Right", "Left"]
                devs    = [vals[n] - centro for n in names_p]
                colors_b = [ROI_COLORS[n] for n in names_p]
                tol = _tol_drag[0]
                ok_col = ["#16a34a" if abs(d)<=tol else "#ef4444" for d in devs]
                ax_bar.bar(names_p, devs, color=colors_b, edgecolor=ok_col, linewidth=2.5)
                ax_bar.axhline(+tol, color="#f59e0b", ls="--", lw=2.0,
                               label=f"Toll. ±{tol:.1f} HU", picker=5)
                ax_bar.axhline(-tol, color="#f59e0b", ls="--", lw=2.0, picker=5)
                ax_bar.axhline(0, color="#94a3b8", ls="-", lw=0.8, alpha=0.5)
                for i, (n, d) in enumerate(zip(names_p, devs)):
                    c_txt = "#16a34a" if abs(d)<=tol else "#ef4444"
                    ax_bar.text(i, d+(0.15 if d>=0 else -0.25), f"{d:+.1f}",
                                ha="center", fontsize=9, color=c_txt, fontweight="bold")
                ax_bar.set_ylabel("Δ centro (HU)", fontsize=9)
                ax_bar.set_title(f"Dev centro-periferia  Centro={centro:.1f} HU\n"
                                 f"Trascina --- per cambiare tolleranza",
                                 fontsize=8, color="white")
                ax_bar.set_facecolor("#1e293b"); ax_bar.tick_params(colors="white")
                ax_bar.legend(fontsize=8, facecolor="#1e293b", labelcolor="white")
                ax_bar.grid(axis="y", alpha=0.25)
                if _res[0] is not None:
                    r712_ = _res[0]
                    ax_bar.text(0.5, 0.02,
                                f"UI={r712_.uniformity_index} HU  INU={r712_.integral_non_uniformity}%",
                                transform=ax_bar.transAxes, ha="center",
                                fontsize=8, color="#94a3b8")

            fig.tight_layout(pad=0.3); canvas.draw_idle()
#========================================================================
#        def _auto_center():
## '           _center[:] = list(_fpc(arr, ps, phantom_radius_mm=100.0))
#            _zoom_info[1] = None
#            _redraw()

        def _auto_center():
            from scipy import ndimage
            from skimage.filters import gaussian

            # ===============================
            # PREPROCESSING ROBUSTO
            # ===============================
            p10 = np.percentile(arr, 10)
            p90 = np.percentile(arr, 90)
            arr_clamp = np.clip(arr, p10, p90)

            arr_b = gaussian(arr_clamp, sigma=2.0)

            # soglia più stabile per CTP712
            thresh = np.percentile(arr_b, 50)

            mask = arr_b > thresh
            mask = ndimage.binary_fill_holes(mask)

            # rimuovi bordi (fondamentale per evitare drift)
            margin = 20
            mask[:margin, :] = 0
            mask[-margin:, :] = 0
            mask[:, :margin] = 0
            mask[:, -margin:] = 0

            # ===============================
            # CENTROIDE (DEBUG + FALLBACK)
            # ===============================
            com = ndimage.center_of_mass(mask)

            print(f"[AUTO712] thresh={thresh:.1f}")
            print(f"[AUTO712] COM raw={com}")

            # ===============================
            # HOUGH (CENTRO PRINCIPALE)
            # ===============================
            # Legge cy/cx da _center prima dell'assegnazione: Python tratta
            # "cy, cx = ..." come assegnazione locale bloccando la prima lettura.
            _cy0, _cx0 = _center[0], _center[1]
            try:
                cy, cx = _refine_center_uniformity(arr, _cy0, _cx0, ps)

                print(f"[AUTO712] Hough center=({cy},{cx})")

                # sanity check: se troppo lontano dal COM → fallback
                if np.isnan(com[0]) or np.isnan(com[1]):
                    raise ValueError("COM non valido")

                dist = np.hypot(cy - com[0], cx - com[1])

                if dist > 10:   # soglia empirica (pixel)
                    print(f"[AUTO712] ⚠ fallback su COM (dist={dist:.1f}px)")
                    cy, cx = int(round(com[0])), int(round(com[1]))

            except Exception as e:
                print(f"[AUTO712] ❌ Hough fallito → uso COM ({e})")
                cy, cx = int(round(com[0])), int(round(com[1]))

            # ===============================
            # OUTPUT
            # ===============================
            _center[:] = [int(cy), int(cx)]

            # salva per overlay debug (IMPORTANTE: global!)
            global _debug_center
            _debug_center = {
                "mask": mask,
                "com": com,
                "center": (cy, cx)
            }

            _zoom_info[1] = None
            _redraw()

        def _refine_center_uniformity(arr, cy, cx, ps):
            import numpy as np

            def sample(cy, cx):
                r = int(80.0 / ps)
                rr = int(10.0 / ps)

                def mean_roi(y, x):
                    return np.mean(arr[y-rr:y+rr, x-rr:x+rr])

                top    = mean_roi(int(cy - r), int(cx))
                bottom = mean_roi(int(cy + r), int(cx))
                left   = mean_roi(int(cy), int(cx - r))
                right  = mean_roi(int(cy), int(cx + r))

                return top, bottom, left, right

            best = (cy, cx)
            best_score = 1e9

            # cerca intorno ±5 px
            for dy in range(-5, 6):
                for dx in range(-5, 6):
                    t, b, l, r = sample(cy+dy, cx+dx)

                    # vogliamo uniformità → differenze minime
                    score = abs(t-b) + abs(l-r)

                    if score < best_score:
                        best_score = score
                        best = (cy+dy, cx+dx)

            return best

        def _confirm():
            try:
                with LogCapture() as _log712:
                    res = _ctp712.analyze_ctp712(
                        sl,
                        center_override=tuple(int(round(x)) for x in _center),
                        roi_radius_mm=ROI_R_MM[0],
                        dist_mm=DIST_MM[0])
            except Exception:
                print(f"[WARN] analyze_ctp712 fallito:\n{traceback.format_exc()}")
                return
            _res[0] = res
            try:
                img = _ctp712.plot_ctp712(sl, res, self.output_dir)
                self.images["ctp712"] = img
            except Exception:
                pass
            append_module_log("ctp712", sl, res, _log712.text,
                              self.output_dir, self.meta_info)
            self.results["ctp712"] = res
            self._set_status("ctp712", "done")
            ok = res.passed
            lbl_res.config(
                text=f"UI={res.uniformity_index}  INU={res.integral_non_uniformity}%  "
                     f"UI(profilo)={res.profile_ui:.1f} HU  "
                     f"Dev={res.dev_mean:+.2f}±{res.dev_std:.2f}  "
                     f"R={ROI_R_MM[0]:.1f}mm  D={DIST_MM[0]:.0f}mm  "
                     + ("PASS" if ok else "FAIL"),
                fg="#86efac" if ok else "#facc15")

        # ── Mouse: drag centro (croce CYAN) o bordo ROI (resize raggio) ──────
        _CENTER_HIT  = 20
        _BORDER_HIT  = 10

        def _on_press(event):
            if event.inaxes is not ax_img or event.xdata is None: return
            cy, cx = _center; rpx = _rpx()
            dist_center = math.hypot(event.xdata - cx, event.ydata - cy)
            if dist_center <= _CENTER_HIT:
                _drag_what[0] = "center"
                _drag_off[0]  = (event.xdata - cx, event.ydata - cy)
                return
            # Controlla bordo ROI Centro (drag per resize raggio)
            if abs(dist_center - rpx) <= _BORDER_HIT:
                _drag_what[0] = "roi_radius"
                return
            # Controlla bordo ROI periferiche (drag per resize distanza)
            rois = _roi_positions(cy, cx)
            for name, (r, c) in rois.items():
                if name == "Centro": continue
                d = math.hypot(event.xdata - c, event.ydata - r)
                if abs(d - rpx) <= _BORDER_HIT:
                    _drag_what[0] = "roi_radius"
                    return
                # drag sul punto per spostare la distanza
                if d <= _BORDER_HIT * 2:
                    _drag_what[0] = "dist"
                    _drag_off[0]  = (event.xdata, event.ydata)
                    return

        def _on_motion(event):
            if _drag_what[0] is None or event.xdata is None: return
            cy, cx = _center
            if _drag_what[0] == "center":
                off = _drag_off[0]
                _center[0] = int(round(event.ydata - off[1]))
                _center[1] = int(round(event.xdata - off[0]))
            elif _drag_what[0] == "roi_radius":
                # raggio = distanza dal centro ROI più vicino
                rpx_new = max(3, int(math.hypot(event.xdata - cx, event.ydata - cy)))
                ROI_R_MM[0] = round(rpx_new * ps, 1)
                roi_r_var.set(ROI_R_MM[0])
            elif _drag_what[0] == "dist":
                # distanza = distanza dal centro phantom
                d_new = max(10, int(math.hypot(event.xdata - cx, event.ydata - cy)))
                DIST_MM[0] = round(d_new * ps, 1)
                dist_var.set(DIST_MM[0])
            _redraw()

        def _on_release(event):
            _drag_what[0] = None; _drag[0] = False

        def _on_scroll(event):
            if event.inaxes is not ax_img or event.xdata is None: return
            factor = 1.25 if event.button == "up" else (1/1.25)
            new_z = max(1.0, min(6.0, _zoom_info[0] * factor))
            _zoom_info[0] = new_z; _zoom_info[1] = (event.xdata, event.ydata)
            zoom_var.set(round(new_z, 1)); _redraw()

        canvas.mpl_connect("button_press_event",   _on_press)
        canvas.mpl_connect("motion_notify_event",  _on_motion)
        canvas.mpl_connect("button_release_event", _on_release)
        canvas.mpl_connect("scroll_event",         _on_scroll)

        def _on_bar_press(event):
            if event.inaxes is not ax_bar or event.ydata is None: return
            if abs(abs(event.ydata) - _tol_drag[0]) < max(0.5, _tol_drag[0]*0.2):
                _drag_tol[0] = True
        def _on_bar_motion(event):
            if not _drag_tol[0] or event.inaxes is not ax_bar or event.ydata is None: return
            _tol_drag[0] = round(max(0.5, abs(event.ydata)), 1); _redraw()
        def _on_bar_release(event):
            if _drag_tol[0]: _drag_tol[0] = False; _redraw()
        canvas.mpl_connect("button_press_event",   _on_bar_press)
        canvas.mpl_connect("motion_notify_event",  _on_bar_motion)
        canvas.mpl_connect("button_release_event", _on_bar_release)

        def _run():
            _auto_center()
            _confirm()

        self._tab_widgets["ctp712"] = _run

    def _show_ctp712_result(self, parent: tk.Frame, res, img_path: str):
        """Mostra il risultato CTP712 con valori e immagine."""
        from catphan700.modules import ctp712 as _ctp712
        from PIL import Image, ImageTk

        UNIFORMITY_TOLERANCE = _ctp712.UNIFORMITY_TOLERANCE
        unit = "HU" if res.is_hu else "px"

        frm_kv = tk.Frame(parent, bg="#0f172a", padx=12, pady=8)
        frm_kv.pack(fill=tk.X)

        def _kv(label, value, ok=None):
            fg = "#22c55e" if ok is True else ("#facc15" if ok is False else "#e2e8f0")
            r = tk.Frame(frm_kv, bg="#0f172a")
            r.pack(anchor="w", pady=1)
            tk.Label(r, text=f"{label}:", bg="#0f172a", fg="#94a3b8",
                     font=("Segoe UI", 9), width=28, anchor="e").pack(side=tk.LEFT)
            tk.Label(r, text=str(value), bg="#0f172a", fg=fg,
                     font=("Cascadia Code", 9)).pack(side=tk.LEFT, padx=6)

        _kv("Uniformity Index (UI)", f"{res.uniformity_index} {unit}", res.passed)
        _kv("INU", f"{res.integral_non_uniformity} %")
        _kv("Tolleranza", f"± {UNIFORMITY_TOLERANCE} {unit}")
        _kv("Dev centro-periferia (media)", f"{res.dev_mean:+.2f} ± {res.dev_std:.2f} {unit}")
        for name, val, dev in [
            ("Centro",  res.roi_center.mean_val  if res.roi_center  else None, None),
            ("Top",     res.roi_top.mean_val     if res.roi_top     else None,
                        res.roi_top.mean_val - res.roi_center.mean_val if res.roi_center and res.roi_top else None),
            ("Bottom",  res.roi_bottom.mean_val  if res.roi_bottom  else None,
                        res.roi_bottom.mean_val - res.roi_center.mean_val if res.roi_center and res.roi_bottom else None),
            ("Right",   res.roi_right.mean_val   if res.roi_right   else None,
                        res.roi_right.mean_val - res.roi_center.mean_val if res.roi_center and res.roi_right else None),
            ("Left",    res.roi_left.mean_val    if res.roi_left    else None,
                        res.roi_left.mean_val - res.roi_center.mean_val if res.roi_center and res.roi_left else None),
        ]:
            if val is not None:
                dev_str = f"  (Δ{dev:+.1f})" if dev is not None else ""
                _kv(f"  ROI {name}", f"{val:.1f} {unit}{dev_str}")

        # Immagine plot
        if img_path:
            try:
                img = Image.open(img_path)
                # Scala per adattarsi al frame
                img.thumbnail((700, 450))
                photo = ImageTk.PhotoImage(img)
                lbl_img = tk.Label(parent, image=photo, bg="#0f172a")
                lbl_img.image = photo
                lbl_img.pack(pady=4)
            except Exception:
                pass

    # ── Azioni globali ──────────────────────────────────────────────────────

    def _rerun_current(self):
        """Riesegue il tab attualmente selezionato."""
        tab_idx = self.nb.index(self.nb.select())
        key     = self.TAB_ORDER[tab_idx]
        fn = self._tab_widgets.get(key)
        if fn:
            fn()

    def _set_status(self, key: str, status: str):
        self._status[key] = status
        colors = {"idle": "#64748b", "running": "#fbbf24",
                  "done": "#22c55e", "error": "#f87171"}
        icons  = {"idle": "—", "running": "⟳", "done": "✓", "error": "✗"}
        lbl = self._status_labels.get(key)
        if lbl:
            lbl.config(text=f"{key.upper()}: {icons[status]}",
                       fg=colors.get(status, "#94a3b8"))
        # Aggiorna titolo tab
        idx = self.TAB_ORDER.index(key)
        try:
            self.nb.tab(idx, text=self.TAB_TITLES[key] +
                        ("  ✓" if status == "done" else
                         "  ✗" if status == "error" else ""))
        except Exception:
            pass

    def _open_docs(self):
        """Apre la pagina HTML di documentazione nel browser di sistema."""
        import webbrowser, os
        # Cerca catphan700_docs.html nella stessa directory di questo file
        here    = os.path.dirname(os.path.abspath(__file__))
        docs    = os.path.join(here, "catphan700_docs.html")
        if os.path.isfile(docs):
            webbrowser.open(f"file:///{docs.replace(os.sep, '/')}")
        else:
            from tkinter import messagebox
            messagebox.showinfo(
                "Documentazione",
                f"File documentazione non trovato:\n{docs}\n\n"
                "Copia catphan700_docs.html nella stessa cartella di analysis_notebook.py")

    
    
    
    def _build_tab_486(self, parent: tk.Frame):

        from catphan600.modules import ctp486 as _ctp486
        import math, traceback
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        from matplotlib.figure import Figure as MplFigure
        from matplotlib.patches import Circle as MplCircle
        from catphan700_custom import find_phantom_center_large as _fpc, circular_roi_mask as _crm

        sl = self.selected["ctp486"]
        arr = sl.pixel_array.astype(float)
        ps = sl.pixel_spacing_mm

        info = f"CTP486  {sl.filename}  z={sl.slice_location:.0f}mm"
        frm_h, lbl_res = self._build_tab_header(parent, "ctp486", info)
        lbl_res.config(text="Calcolo in corso…", fg="#94a3b8")

        frm_btn = tk.Frame(parent, bg="#0f172a")
        frm_btn.pack(fill=tk.X, pady=2, padx=8)

        tk.Label(frm_btn, text="Drag centro CYAN = sposta centro phantom",
                 bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 8, "italic")).pack(side=tk.LEFT, padx=8)

        tk.Button(frm_btn, text="✔  Calcola / Conferma", width=20,
                  bg="#1a7f3c", fg="white",
                  font=("Segoe UI", 10, "bold"),
                  command=lambda: _confirm()).pack(side=tk.RIGHT, padx=8)

        tk.Button(frm_btn, text="⟳  Auto centro", width=14,
                  command=lambda: _auto_center()).pack(side=tk.RIGHT, padx=4)

        frm_sl = tk.Frame(parent, bg="#0f172a")
        frm_sl.pack(fill=tk.X, padx=8, pady=2)

        v_min = float(np.percentile(arr, 1))
        v_max = float(np.percentile(arr, 99))
        tissue = arr[arr > -500]

        if tissue.size > 0:
            wl_init = float(np.mean(tissue))
            ww_init = float(np.std(tissue) * 4)
        else:
            wl_init = float((v_min + v_max) / 2)
            ww_init = float(v_max - v_min)

        wl_var = tk.DoubleVar(value=round(wl_init))
        ww_var = tk.DoubleVar(value=round(ww_init))
        zoom_var = tk.DoubleVar(value=1.0)
        _zoom_info = [1.0, None]

        def _on_wlww(_=None):
            _zoom_info[0] = zoom_var.get()
            _redraw()

        for txt, var, lo, hi in [("WL:", wl_var, v_min, v_max),
                                 ("WW:", ww_var, 1, max(1, v_max - v_min)),
                                 ("Zoom:", zoom_var, 1.0, 6.0)]:

            tk.Label(frm_sl, text=txt, bg="#0f172a",
                     fg="#94a3b8", font=("Segoe UI", 8)).pack(side=tk.LEFT)

            tk.Label(frm_sl, textvariable=var, width=6,
                     font=("Cascadia Code", 8),
                     anchor="e").pack(side=tk.LEFT, padx=(1, 3))

            tk.Scale(frm_sl, variable=var, from_=lo, to=hi,
                     resolution=1 if hi > 2 else 0.1,
                     orient=tk.HORIZONTAL, length=130,
                     showvalue=False, bg="#0f172a",
                     highlightthickness=0,
                     command=_on_wlww).pack(side=tk.LEFT, padx=(0, 8))

        fig = MplFigure(figsize=(14, 6))
        fig.patch.set_facecolor("#111827")

        ax_img = fig.add_subplot(121)
        ax_bar = fig.add_subplot(122)

        canvas = FigureCanvasTkAgg(fig, master=parent)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        _center = list(_fpc(arr, ps, phantom_radius_mm=80.0))
        _res = [None]
        ROI_R_MM = [_ctp486.ROI_RADIUS_MM]
        DIST_MM = [_ctp486.ROI_DIST_MM]
        _drag_what = [None]
        _drag_off = [None]

        def _rpx(): return max(3, int(ROI_R_MM[0] / ps))
        def _dpx(): return max(5, int(DIST_MM[0] / ps))

        def _roi_positions(cy, cx):
            d = _dpx()
            return {
                "Centro": (int(cy), int(cx)),
                "Top": (int(cy - d), int(cx)),
                "Bottom": (int(cy + d), int(cx)),
                "Right": (int(cy), int(cx + d)),
                "Left": (int(cy), int(cx - d)),
            }

        ROI_COLORS = {
            "Centro": "#60a5fa",
            "Top": "#34d399",
            "Bottom": "#f87171",
            "Right": "#fbbf24",
            "Left": "#a78bfa"
        }

        # Slider raggio ROI e distanza periferica
        frm_roi = tk.Frame(parent, bg="#0f172a")
        frm_roi.pack(fill=tk.X, padx=8, pady=1)

        tk.Label(frm_roi, text="Raggio ROI:",
                 bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 8)).pack(side=tk.LEFT)

        roi_r_var = tk.DoubleVar(value=ROI_R_MM[0])

        tk.Scale(
            frm_roi,
            variable=roi_r_var,
            from_=3.0,
            to=20.0,
            resolution=0.5,
            orient=tk.HORIZONTAL,
            length=100,
            showvalue=True,
            bg="#0f172a",
            highlightthickness=0,
            command=lambda _: [
                ROI_R_MM.__setitem__(0, roi_r_var.get()),
                _redraw()
            ]
        ).pack(side=tk.LEFT, padx=(2, 8))

        tk.Label(frm_roi,
                 text="mm   Dist. periferica:",
                 bg="#0f172a",
                 fg="#94a3b8",
                 font=("Segoe UI", 8)).pack(side=tk.LEFT)

        dist_var = tk.DoubleVar(value=DIST_MM[0])

        tk.Scale(
            frm_roi,
            variable=dist_var,
            from_=20.0,
            to=80.0,
            resolution=1.0,
            orient=tk.HORIZONTAL,
            length=100,
            showvalue=True,
            bg="#0f172a",
            highlightthickness=0,
            command=lambda _: [
                DIST_MM.__setitem__(0, dist_var.get()),
                _redraw()
            ]
        ).pack(side=tk.LEFT, padx=(2, 8))

        tk.Label(frm_roi,
                 text="mm",
                 bg="#0f172a",
                 fg="#94a3b8",
                 font=("Segoe UI", 8)).pack(side=tk.LEFT)



        def _redraw():

            wl = wl_var.get()
            ww = ww_var.get()
            zoom = _zoom_info[0]
            zc = _zoom_info[1]

            h_img, w_img = arr.shape
            cy, cx = _center
            rpx = _rpx()

            ax_img.clear()

            ax_img.imshow(arr, cmap="gray",
                          vmin=wl - ww / 2,
                          vmax=wl + ww / 2,
                          origin="upper",
                          extent=[0, w_img, h_img, 0])

            if zoom > 1.01 and zc is not None:
                hw = w_img / (2 * zoom)
                hh = h_img / (2 * zoom)
                ax_img.set_xlim(max(0, zc[0] - hw), min(w_img, zc[0] + hw))
                ax_img.set_ylim(min(h_img, zc[1] + hh), max(0, zc[1] - hh))

            ax_img.add_patch(MplCircle((cx, cy), 80.0 / ps,
                                       color="cyan", fill=False,
                                       lw=1, ls="--", alpha=0.4))

            ax_img.plot(cx, cy, "+c", ms=12, lw=2, zorder=5)

            rois = _roi_positions(cy, cx)
            vals = {}

            for name, (r, c) in rois.items():

                color = ROI_COLORS[name]

                ax_img.add_patch(MplCircle((c, r), rpx,
                                           color=color, fill=False, lw=2))

                mask = _crm(arr.shape, (r, c), rpx)
                vals_px = arr[mask]

                mean_val = float(np.mean(vals_px))
                std_val = float(np.std(vals_px))

                vals[name] = mean_val

                ax_img.text(c, r,
                            f"{mean_val:.1f}\n±{std_val:.1f}",
                            color=color, fontsize=9,
                            ha="center", va="center",
                            fontweight="bold")

                ax_img.text(c, r - rpx - 3,
                            name, color=color,
                            fontsize=8, ha="center",
                            va="bottom", fontweight="bold")

            ax_img.axis("off")
            ax_img.set_title(f"CTP486  WL={int(wl)}  WW={int(ww)}",
                             fontsize=8, color="white")

            ax_bar.clear()

            centro = vals["Centro"]
            names_p = ["Top", "Bottom", "Right", "Left"]
            devs = [vals[n] - centro for n in names_p]
            colors_b = [ROI_COLORS[n] for n in names_p]

            ax_bar.bar(names_p, devs, color=colors_b)
            ax_bar.axhline(0, color="white", lw=1)

            ax_bar.set_title("Deviazioni centro-periferia", color="white")
            ax_bar.set_facecolor("#1e293b")
            ax_bar.tick_params(colors="white")
            ax_bar.grid(axis="y", alpha=0.3)

            fig.tight_layout(pad=0.3)
            canvas.draw_idle()

        def _auto_center():
            _center[:] = list(_fpc(arr, ps, phantom_radius_mm=80.0))
            _redraw()

        def _confirm():

            try:

                res = _ctp486.analyze_ctp486(
                    sl,
                    center_override=tuple(int(round(x)) for x in _center),
                    roi_radius_mm=ROI_R_MM[0],
                    dist_mm=DIST_MM[0]
                )

                _res[0] = res

                try:
                    img = _ctp486.plot_ctp486(sl, res, self.output_dir)
                    self.images["ctp486"] = img
                except Exception:
                    pass

                self.results["ctp486"] = res
                self._set_status("ctp486", "done")

                ok = res.passed

                lbl_res.config(
                    text=f"UI={res.uniformity_index:.2f}  INU={res.integral_non_uniformity:.2f}%  " + ("PASS" if ok else "FAIL"),
                    fg="#86efac" if ok else "#facc15"
                )

            except Exception:
                print(traceback.format_exc())

        def _on_press(event):

            if event.inaxes is not ax_img or event.xdata is None:
                return

            cy, cx = _center

            if math.hypot(event.xdata - cx, event.ydata - cy) < 20:
                _drag_what[0] = "center"
                _drag_off[0] = (event.xdata - cx, event.ydata - cy)

        def _on_motion(event):

            if _drag_what[0] != "center" or event.xdata is None:
                return

            off = _drag_off[0]

            _center[0] = int(round(event.ydata - off[1]))
            _center[1] = int(round(event.xdata - off[0]))

            _redraw()

        def _on_release(event):
            _drag_what[0] = None

        def _on_scroll(event):

            if event.inaxes is not ax_img:
                return

            factor = 1.25 if event.button == "up" else (1 / 1.25)

            new_z = max(1.0, min(6.0, _zoom_info[0] * factor))

            _zoom_info[0] = new_z
            _zoom_info[1] = (event.xdata, event.ydata)

            zoom_var.set(round(new_z, 1))

            _redraw()

        canvas.mpl_connect("button_press_event", _on_press)
        canvas.mpl_connect("motion_notify_event", _on_motion)
        canvas.mpl_connect("button_release_event", _on_release)
        canvas.mpl_connect("scroll_event", _on_scroll)

        def _run():
            _auto_center()
            _confirm()

        self._tab_widgets["ctp486"] = _run

        _run()
    
    # ── Tab Catphan 600: CTP404 (file: ctp404) ──────────────────────────────
    def _build_tab_404(self, parent: tk.Frame):

        """
        Tab Catphan 600 — CTP404
        Sensitometria + geometria
        Viewer interattivo stile CTP712/486
        """

        import math
        import traceback

        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        from matplotlib.figure import Figure as MplFigure
        from matplotlib.patches import Circle as MplCircle

        from catphan700_custom import (
            find_phantom_center_large as _fpc
        )

        _ctp404 = self._mods["ctp404"]

        sl  = self.selected["ctp404"]
        arr = sl.pixel_array.astype(float)
        ps  = sl.pixel_spacing_mm

        info = f"CTP404  {sl.filename}  z={sl.slice_location:.0f}mm"

        frm_h, lbl_res = self._build_tab_header(
            parent,
            "ctp404",
            info
        )

        lbl_res.config(
            text="In attesa…",
            fg="#94a3b8"
        )

        # ==========================================================
        # TOOLBAR
        # ==========================================================

        frm_btn = tk.Frame(parent, bg="#0f172a")
        frm_btn.pack(fill=tk.X, pady=2, padx=8)

        tk.Label(
            frm_btn,
            text="Drag centro CYAN = sposta centro phantom",
            bg="#0f172a",
            fg="#94a3b8",
            font=("Segoe UI", 8, "italic")
        ).pack(side=tk.LEFT, padx=8)
        tk.Button(
            frm_btn,
            text="⟳  Auto centro",
            width=14,
            command=lambda: _auto_center()
        ).pack(side=tk.RIGHT, padx=4)

        # ==========================================================
        # FIGURA
        # ==========================================================

        fig = MplFigure(figsize=(14, 6))
        fig.patch.set_facecolor("#111827")

        ax_img = fig.add_subplot(121)
        ax_tbl = fig.add_subplot(122)

        canvas = FigureCanvasTkAgg(fig, master=parent)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        # ==========================================================
        # WL / WW
        # ==========================================================

        frm_sl = tk.Frame(parent, bg="#0f172a")
        frm_sl.pack(fill=tk.X, padx=8, pady=2)

        vmin0 = float(np.percentile(arr, 1))
        vmax0 = float(np.percentile(arr, 99))

        tissue = arr[arr > -500]

        if tissue.size > 0:
            wl_init = float(np.mean(tissue))
            ww_init = float(np.std(tissue) * 4)
        else:
            wl_init = float((vmin0 + vmax0) / 2)
            ww_init = float(vmax0 - vmin0)

        wl_var = tk.DoubleVar(value=round(wl_init))
        ww_var = tk.DoubleVar(value=round(ww_init))
        zoom_var = tk.DoubleVar(value=1.0)

        _zoom_info = [1.0, None]

        def _on_wlww(_=None):

            _zoom_info[0] = zoom_var.get()
            _redraw()

        for txt, var, lo, hi in [

            ("WL:", wl_var, vmin0, vmax0),

            ("WW:", ww_var, 1, max(1, vmax0 - vmin0)),

            ("Zoom:", zoom_var, 1.0, 6.0)

        ]:

            tk.Label(
                frm_sl,
                text=txt,
                bg="#0f172a",
                fg="#94a3b8",
                font=("Segoe UI", 8)
            ).pack(side=tk.LEFT)

            tk.Label(
                frm_sl,
                textvariable=var,
                width=6,
                font=("Cascadia Code", 8),
                anchor="e"
            ).pack(side=tk.LEFT, padx=(1, 3))

            tk.Scale(
                frm_sl,
                variable=var,
                from_=lo,
                to=hi,
                resolution=1 if hi > 2 else 0.1,
                orient=tk.HORIZONTAL,
                length=130,
                showvalue=False,
                bg="#0f172a",
                highlightthickness=0,
                command=_on_wlww
            ).pack(side=tk.LEFT, padx=(0, 8))

        # ==========================================================
        # STATO
        # ==========================================================

        _center = list(
            _fpc(arr, ps, phantom_radius_mm=80.0)
        )
        _res = [None]
        _drag_what = [None]
        _drag_off  = [None]

        # ==========================================================
        # REDRAW
        # ==========================================================

        def _redraw():

            wl = wl_var.get()
            ww = ww_var.get()

            zoom = _zoom_info[0]
            zc    = _zoom_info[1]

            h_img, w_img = arr.shape

            cy, cx = _center

            ax_img.clear()

            ax_img.imshow(
                arr,
                cmap="gray",
                origin="upper",
                vmin=wl - ww / 2,
                vmax=wl + ww / 2,
                extent=[0, w_img, h_img, 0]
            )

            if zoom > 1.01 and zc is not None:

                hw = w_img / (2 * zoom)
                hh = h_img / (2 * zoom)

                ax_img.set_xlim(
                    max(0, zc[0] - hw),
                    min(w_img, zc[0] + hw)
                )

                ax_img.set_ylim(
                    min(h_img, zc[1] + hh),
                    max(0, zc[1] - hh)
                )

            # ======================================================
            # OVERLAY PHANTOM
            # ======================================================

            ax_img.add_patch(

                MplCircle(
                    (cx, cy),
                    80.0 / ps,
                    color="cyan",
                    fill=False,
                    lw=2,
                    ls="--"
                )
            )

            ax_img.plot(
                cx,
                cy,
                "+c",
                ms=14,
                lw=2
            )

            ax_img.set_title(
                f"CTP404 — WL={int(wl)}  WW={int(ww)}",
                fontsize=9,
                color="white"
            )

            ax_img.axis("off")
            ax_img.set_facecolor("#111827")
            
            
            
            
            # ROI inserti
            for ins in getattr(_res[0], "inserts", []):

                try:

                    r = ins.row
                    c = ins.col
                    rr = ins.radius_px

                    passed = getattr(ins, "passed", True)

                    color = "#22c55e" if passed else "#ef4444"

                    ax_img.add_patch(
                        MplCircle(
                            (c, r),
                            rr,
                            fill=False,
                            lw=2,
                            color=color
                        )
                    )

                    ax_img.text(
                        c,
                        r - rr - 4,
                        f"{ins.name}",
                        color=color,
                        fontsize=8,
                        ha="center",
                        va="bottom",
                        fontweight="bold"
                    )

                    ax_img.text(
                        c,
                        r,
                        f"{ins.hu:.0f}",
                        color=color,
                        fontsize=8,
                        ha="center",
                        va="center",
                        fontweight="bold"
                    )

                except Exception:
                    pass

            # ======================================================
            # PANEL DESTRO
            # ======================================================

            ax_tbl.clear()
            ax_tbl.set_facecolor("#111827")
            ax_tbl.axis("off")

            y = 0.95

            ax_tbl.text(
                0.02,
                y,
                "CTP404\nSensitometria / Geometria",
                color="white",
                fontsize=15,
                fontweight="bold",
                va="top"
            )

            y -= 0.10

            for ins in getattr(_res[0], "inserts", []):

                passed = getattr(ins, "passed", True)

                color = "#22c55e" if passed else "#ef4444"

                txt = (
                    f"{ins.name:<12} "
                    f"{ins.hu:>7.1f} HU"
                )

                ax_tbl.text(
                    0.04,
                    y,
                    txt,
                    color=color,
                    fontsize=10,
                    family="monospace"
                )

                y -= 0.055

        # ==========================================================
        # AUTO CENTER
        # ==========================================================

        def _auto_center():

            from scipy import ndimage
            from skimage.filters import gaussian

            # -------------------------------------------------
            # preprocessing robusto
            # -------------------------------------------------

            p10 = np.percentile(arr, 10)
            p90 = np.percentile(arr, 90)

            arr_clamp = np.clip(arr, p10, p90)

            arr_s = gaussian(arr_clamp, sigma=2.0)

            thresh = np.percentile(arr_s, 55)

            mask = arr_s > thresh

            mask = ndimage.binary_fill_holes(mask)

            # elimina bordi
            margin = 20

            mask[:margin, :] = 0
            mask[-margin:, :] = 0
            mask[:, :margin] = 0
            mask[:, -margin:] = 0

            # -------------------------------------------------
            # centroide
            # -------------------------------------------------

            com = ndimage.center_of_mass(mask)

            cy = int(round(com[0]))
            cx = int(round(com[1]))

            # -------------------------------------------------
            # refinement locale stile 712
            # -------------------------------------------------

            best_score = 1e9
            best = (cy, cx)

            rr = int(10.0 / ps)
            dist = int(65.0 / ps)

            def _mean_roi(y, x):

                y0 = max(0, y - rr)
                y1 = min(arr.shape[0], y + rr)

                x0 = max(0, x - rr)
                x1 = min(arr.shape[1], x + rr)

                return np.mean(arr[y0:y1, x0:x1])

            for dy in range(-8, 9):

                for dx in range(-8, 9):

                    yy = cy + dy
                    xx = cx + dx

                    top = _mean_roi(yy - dist, xx)
                    bottom = _mean_roi(yy + dist, xx)

                    left = _mean_roi(yy, xx - dist)
                    right = _mean_roi(yy, xx + dist)

                    score = (
                        abs(top - bottom) +
                        abs(left - right)
                    )

                    if score < best_score:

                        best_score = score
                        best = (yy, xx)

            _center[:] = [best[0], best[1]]
            
            _redraw()

        # ==========================================================
        # ANALISI
        # ==========================================================

        def _run():

            self._set_status("ctp404", "running")

            try:

                current_positions = []
                for ins in getattr(_res[0], "inserts", []):
                    try:
                        current_positions.append({
                            "name": ins.name,
                            "row": int(ins.row),
                            "col": int(ins.col),
                            "radius_px": int(ins.radius_px),
                        })
                    except Exception:
                        pass

                res = _ctp404.analyze_ctp404(
                    sl,
                    positions=current_positions or None
                )
                _res[0] = res
                self.results["ctp404"] = res

                self._set_status("ctp404", "done")

                n_total = len(
                    getattr(res, "inserts", [])
                )

                n_pass = sum(
                    1
                    for ins in getattr(res, "inserts", [])
                    if getattr(ins, "passed", False)
                )

                lbl_res.config(
                    text=(
                        f"Linearità: {n_pass}/{n_total} inserti  "
                        + ("PASS" if res.linearity_passed else "FAIL")
                    ),
                    fg="#86efac" if res.linearity_passed else "#facc15"
                )

                _redraw()

            except Exception:

                self._set_status("ctp404", "error")

                print(traceback.format_exc())

        # ==========================================================
        # MOUSE
        # ==========================================================

        def _on_press(event):

            if event.inaxes is not ax_img:
                return

            if event.xdata is None:
                return

            cy, cx = _center

            if math.hypot(
                event.xdata - cx,
                event.ydata - cy
            ) < 20:

                _drag_what[0] = "center"

                _drag_off[0] = (
                    event.xdata - cx,
                    event.ydata - cy
                )

        def _on_motion(event):

            if _drag_what[0] != "center":
                return

            if event.xdata is None:
                return

            off = _drag_off[0]

            _center[0] = int(
                round(event.ydata - off[1])
            )

            _center[1] = int(
                round(event.xdata - off[0])
            )

            _redraw()

        def _on_release(event):

            _drag_what[0] = None

        def _on_scroll(event):

            if event.inaxes is not ax_img:
                return

            factor = 1.25 if event.button == "up" else (1 / 1.25)

            new_z = max(
                1.0,
                min(6.0, _zoom_info[0] * factor)
            )

            _zoom_info[0] = new_z

            _zoom_info[1] = (
                event.xdata,
                event.ydata
            )

            zoom_var.set(
                round(new_z, 1)
            )

            _redraw()

        canvas.mpl_connect(
            "button_press_event",
            _on_press
        )

        canvas.mpl_connect(
            "motion_notify_event",
            _on_motion
        )

        canvas.mpl_connect(
            "button_release_event",
            _on_release
        )

        canvas.mpl_connect(
            "scroll_event",
            _on_scroll
        )

        # ==========================================================
        # STARTUP
        # ==========================================================

        self._tab_widgets["ctp404"] = _run

        _redraw()
        
    
    
    

    # ── Tab Catphan 600: CTP591 (slice thickness, beads) ────────────────────

    def _build_tab_591(self, parent: tk.Frame):
        """
        Tab Catphan 600 — CTP591 (slice thickness con bead ramps).
        L'analyzer richiede i 4 punti di ciascuno dei due rettangoli rampa,
        che andrebbero forniti da un widget di selezione manuale (analogo
        al review CTP682 del 700). Per ora la tab espone l'immagine grezza
        ed esegue l'analisi solo se le coordinate vengono pre-fornite via
        meta_info["ctp591_ramp1_pts"] / ["ctp591_ramp2_pts"]; in mancanza
        registra un risultato vuoto in modo che il report non si rompa.
        """
        _ctp591 = self._mods["ctp591"]
        sl = self.selected["ctp591"]

        info = f"CTP591  {sl.filename}  z={sl.slice_location:.0f}mm"
        frm_h, lbl_res = self._build_tab_header(parent, "ctp591", info)
        lbl_res.config(text="In attesa…", fg="#94a3b8")

        frm_btn = tk.Frame(parent, bg="#0f172a")
        frm_btn.pack(fill=tk.X, pady=2, padx=8)
        tk.Button(frm_btn, text="✔  Analizza", width=20,
                  bg="#1a7f3c", fg="white", font=("Segoe UI", 10, "bold"),
                  command=lambda: _run()
                  ).pack(side=tk.RIGHT, padx=8)

        frm_view = tk.Frame(parent, bg="#0f172a")
        frm_view.pack(fill=tk.BOTH, expand=True)

        def _run():
            for w in frm_view.winfo_children():
                w.destroy()
            self._set_status("ctp591", "running")
            try:
                ramp1 = (self.meta_info or {}).get("ctp591_ramp1_pts") or []
                ramp2 = (self.meta_info or {}).get("ctp591_ramp2_pts") or []
                # PSF pin: bead point source (opzionali, settabili via meta_info)
                psf_pins = (self.meta_info or {}).get("ctp591_psf_pins") or []
                if ramp1 and ramp2:
                    # Nuova API CTP591 (porting dal 682 del 700):
                    # analyze_ctp591(sl, psf_pins=..., ramp1_rect=..., ramp2_rect=...,
                    #                spacing_z_r1_mm=..., spacing_z_r2_mm=...)
                    res = _ctp591.analyze_ctp591(
                        sl,
                        psf_pins=psf_pins or None,
                        ramp1_rect=ramp1, ramp2_rect=ramp2,
                    )
                    img_path = _ctp591.plot_ctp591(sl, res, self.output_dir)
                    self.images["ctp591"] = img_path
                    self.results["ctp591"] = res
                    lbl_res.config(
                        text=(f"Spessore={res.thickness_measured_mm:.2f}mm  "
                              + ("PASS" if res.thickness_passed else "FAIL")),
                        fg="#86efac" if res.thickness_passed else "#facc15")
                    self._show_image_in_frame(frm_view, img_path)
                else:
                    # Fallback: nessuna selezione manuale → risultato vuoto
                    res = _ctp591.Ctp591Results()
                    res.thickness_nominal_mm = sl.slice_thickness_mm
                    self.results["ctp591"] = res
                    lbl_res.config(
                        text="Selezione rettangoli rampa richiesta",
                        fg="#facc15")
                    tk.Label(frm_view,
                             text=("Selezione manuale dei 2 rettangoli rampa "
                                   "non ancora implementata.\n"
                                   "L'analisi è disponibile fornendo le "
                                   "coordinate via meta_info "
                                   "(ctp591_ramp1_pts, ctp591_ramp2_pts, "
                                   "ctp591_psf_pins)."),
                             bg="#0f172a", fg="#fbbf24",
                             font=("Segoe UI", 9), justify=tk.LEFT
                             ).pack(padx=12, pady=12, anchor="w")
                self._set_status("ctp591", "done")
            except Exception:
                self._set_status("ctp591", "error")
                tk.Label(frm_view,
                         text=f"Errore:\n{traceback.format_exc()}",
                         bg="#0f172a", fg="#f87171",
                         font=("Cascadia Code", 8), justify=tk.LEFT
                         ).pack(padx=8, pady=8)

        self._tab_widgets["ctp591"] = _run

    # ── Tab Catphan 600: CTP528 (file: ctp528, MTF) ─────────────────────────

    def _build_tab_528(self, parent: tk.Frame):
        """
        Tab Catphan 600 — CTP528 (alta risoluzione / MTF).
        L'analisi MTF da gauge line-pair richiede una selezione interattiva
        delle ROI sui gauge visibili (drag + slider + assegnazione frequenza
        nominale). Il modulo ctp528 fornisce `interactive_viewer` per questo
        scopo. La tab attuale espone solo l'analisi base (rilevamento centro
        + filtro di ricostruzione); per la curva MTF completa l'utente deve
        lanciare l'interactive_viewer dal flusso principale, oppure passare
        gauge pre-misurate via meta_info["ctp528_gauges"].
        """
        _ctp528 = self._mods["ctp528"]
        sl = self.selected["ctp528"]

        info = f"CTP528  {sl.filename}  z={sl.slice_location:.0f}mm"
        frm_h, lbl_res = self._build_tab_header(parent, "ctp528", info)
        lbl_res.config(text="In attesa…", fg="#94a3b8")

        frm_btn = tk.Frame(parent, bg="#0f172a")
        frm_btn.pack(fill=tk.X, pady=2, padx=8)
        tk.Button(frm_btn, text="✔  Analizza", width=20,
                  bg="#1a7f3c", fg="white", font=("Segoe UI", 10, "bold"),
                  command=lambda: _run()
                  ).pack(side=tk.RIGHT, padx=8)

        frm_view = tk.Frame(parent, bg="#0f172a")
        frm_view.pack(fill=tk.BOTH, expand=True)

        def _run():
            for w in frm_view.winfo_children():
                w.destroy()
            self._set_status("ctp528", "running")
            try:
                # analyze_ctp528 (porting da ctp714 del 700) accetta solo sl;
                # ricava centro phantom e filtro ricostruzione dal DICOM.
                # Le gauge ROI vengono selezionate via interactive_viewer.
                res = _ctp528.analyze_ctp528(sl)

                # Eventuali gauge pre-misurate via meta_info: appendile a res.gauges.
                # Le coordinate attese seguono il formato GaugeRoi del modulo.
                gauges_pre = (self.meta_info or {}).get("ctp528_gauges") or []
                if gauges_pre:
                    res.gauges.extend(gauges_pre)

                img_path = _ctp528.plot_ctp528(sl, res, self.output_dir)
                self.images["ctp528"] = img_path
                self.results["ctp528"] = res
                self._set_status("ctp528", "done")

                if res.gauges:
                    lbl_res.config(
                        text=(f"MTF50={res.mtf_50:.2f} lp/mm  "
                              f"({len(res.gauges)} gauge)  "
                              + ("PASS" if res.passed else "FAIL")),
                        fg="#86efac" if res.passed else "#facc15")
                else:
                    lbl_res.config(
                        text=("Analisi base completata. Per la curva MTF "
                              "lanciare interactive_viewer."),
                        fg="#fbbf24")
                self._show_image_in_frame(frm_view, img_path)
            except Exception:
                self._set_status("ctp528", "error")
                tk.Label(frm_view,
                         text=f"Errore:\n{traceback.format_exc()}",
                         bg="#0f172a", fg="#f87171",
                         font=("Cascadia Code", 8), justify=tk.LEFT
                         ).pack(padx=8, pady=8)

        self._tab_widgets["ctp528"] = _run

    # ── Tab Catphan 600: CTP486 (uniformità) ────────────────────────────────

    

    def _show_image_in_frame(self, frame: tk.Frame, img_path: str) -> None:
        """
        Carica un PNG da disco e lo mostra ridimensionato dentro `frame`.
        Usa PIL se disponibile (per resize ad alta qualità), altrimenti
        fa fallback su tk.PhotoImage. Tiene un riferimento all'immagine
        come attributo del Label per evitare il garbage collect prematuro
        (problema noto di Tk: senza ref, l'immagine sparisce).
        """
        if not img_path or not os.path.isfile(img_path):
            tk.Label(frame, text="Immagine non disponibile",
                     bg="#0f172a", fg="#94a3b8").pack(padx=8, pady=8)
            return
        try:
            if _PIL_OK:
                pil = _PilImage.open(img_path)
                # Adatta ad altezza max 700px mantenendo aspect ratio
                max_h = 700
                if pil.height > max_h:
                    ratio = max_h / pil.height
                    pil = pil.resize(
                        (int(pil.width * ratio), max_h), _PilImage.LANCZOS)
                tkimg = _ImageTk.PhotoImage(pil)
            else:
                tkimg = tk.PhotoImage(file=img_path)
            lbl = tk.Label(frame, image=tkimg, bg="#0f172a")
            lbl.image = tkimg  # mantiene riferimento (evita GC)
            lbl.pack(padx=8, pady=8)
        except Exception:
            tk.Label(frame,
                     text=f"Errore rendering immagine:\n{traceback.format_exc()}",
                     bg="#0f172a", fg="#f87171",
                     font=("Cascadia Code", 8), justify=tk.LEFT
                     ).pack(padx=8, pady=8)

    def _generate_report(self):
        """Genera il report HTML con i risultati disponibili."""
        import catphan700_custom as _main

        # Moduli esclusi dall'utente via checkbox
        excluded = {k for k, var in self._include_in_report.items()
                    if not var.get()}
        if excluded:
            ans = messagebox.askyesno(
                "Moduli esclusi",
                f"I moduli seguenti sono stati esclusi dal report:\n"
                f"{', '.join(excluded).upper()}\n\nProcedere?")
            if not ans:
                return

        # Moduli non ancora analizzati (e non esclusi intenzionalmente)
        missing = [k for k in self.TAB_ORDER
                   if k not in self.results and k not in excluded]
        if missing:
            ans = messagebox.askyesno(
                "Report incompleto",
                f"I moduli {', '.join(missing)} non sono stati analizzati.\n"
                "Generare comunque il report con i dati disponibili?")
            if not ans:
                return

        # Costruisce i parametri per generate_html_report() in base al phantom.
        # La firma del report è 700-native (r682, r714, r515, r712) con
        # r591/phantom_model opzionali; per il 600 si fa il mapping.
        if self.phantom_model == "catphan600":

            from catphan600.modules import ctp404 as _ctp404
            from catphan600.modules import ctp591 as _ctp591
            from catphan600.modules import ctp528 as _ctp528
            from catphan600.modules import ctp486 as _ctp486

            # temporaneamente condiviso col 700
            from catphan700.modules import ctp515 as _ctp515

            r682 = (self.results.get("ctp404", _ctp404.Ctp404Results())
                    if "ctp404" not in excluded else None)
            r714 = (self.results.get("ctp528", _ctp528.Ctp528Results())
                    if "ctp528" not in excluded else None)
            r515 = (self.results.get("ctp515", _ctp515.Ctp515Results())
                    if "ctp515" not in excluded else None)
            r712 = (self.results.get("ctp486", _ctp486.Ctp486Results())
                    if "ctp486" not in excluded else None)
            r591 = (self.results.get("ctp591", _ctp591.Ctp591Results())
                    if "ctp591" not in excluded else None)
            extra_kwargs = {"r591": r591, "phantom_model": "catphan600"}
        else:
            from catphan700.modules import ctp682 as _ctp682
            from catphan700.modules import ctp712 as _ctp712
            from catphan700.modules import ctp515 as _ctp515
            from catphan700.modules import ctp714 as _ctp714

            r682 = (self.results.get("ctp682", _ctp682.Ctp682Results())
                    if "ctp682" not in excluded else None)
            r714 = (self.results.get("ctp714", _ctp714.Ctp714Results())
                    if "ctp714" not in excluded else None)
            r515 = (self.results.get("ctp515", _ctp515.Ctp515Results())
                    if "ctp515" not in excluded else None)
            r712 = (self.results.get("ctp712", _ctp712.Ctp712Results())
                    if "ctp712" not in excluded else None)
            extra_kwargs = {}  # firma 700 di default

        try:
            # Scrive il log di analisi prima di generare il report HTML
            try:
                flush_log(self.output_dir, self.meta_info)
            except Exception:
                pass
            html_path = _main.generate_html_report(
                self.selected, r682, r714, r515, r712,
                self.images, self.output_dir, self.output_dir,
                meta_info=self.meta_info,
                excluded_modules=excluded,
                psf_img_path=getattr(r682, "psf_img_path", "") if r682 else "",
                **extra_kwargs)
            messagebox.showinfo("Report generato",
                                f"Report salvato:\n{html_path}")
            import webbrowser
            webbrowser.open(html_path)
        except Exception:
            messagebox.showerror("Errore report", traceback.format_exc())


# ==============================================================================
# WIDGET EMBEDDED — CTP682
# ==============================================================================


def _draw_714_schema(C, ps: float = 0.0, flip_h: bool = False) -> None:
    """
    Schema del modulo CTP714 (Catphan 700 Fig. 7-1) — versione leggibile.

    8 gruppi di mire distribuiti sul perimetro del disco.
    Ogni gruppo ha barrette parallele + etichette numeriche ben distanziate.

    Leggibilità:
      - Canvas 440×440, raggio 46% (~202px)
      - Barrette 18px, gap per-gruppo calibrato
      - Etichette con outline scuro per contrasto
      - Colori alternati: bianco-grigio / ambra / azzurro
    flip_h: se True specchia lo schema sinistra/destra (acquisizione Feet First).
    """
    import math
    C.delete("all")
    W = int(C["width"]); H = int(C["height"])
    cx = W / 2;  cy = H / 2
    R  = min(W, H) * 0.46

    # ── Sfondo disco ──────────────────────────────────────────────────────────
    C.create_oval(cx-R, cy-R, cx+R, cy+R,
                  fill="#0d1b2a", outline="#334155", width=2)
    C.create_line(cx, cy-R+3, cx, cy-R-10, fill="#64748b", width=2)
    C.create_oval(cx-3, cy-R-3, cx+3, cy-R+3, fill="#64748b", outline="")

    # ── Gruppi: (numeri, ang_CW_da_top, dist_frac, ang_barrette, gap_bar, gap_lbl)
    GROUPS = [
        ([1, 2],               2,   0.60,  90,  9.0, 14.0),
        ([3, 4],              43,   0.72,  45,  9.0, 13.0),
        ([5, 6, 7],           90,   0.77,  90,  9.0, 13.0),
        ([8, 9, 10, 11],     135,   0.72, 135,  8.0, 12.0),
        ([12, 13, 14, 15],   178,   0.62,   0,  9.0, 14.0),
        ([16, 17, 18, 19],   223,   0.72,  45,  8.0, 12.0),
        ([20, 21, 22, 23, 24],270,  0.77,  90,  8.0, 12.0),
        ([25,26,27,28,29,30],317,   0.72, 135,  7.5, 11.0),
    ]
    COLS = [
        "#e2e8f0",  # 1-2
        "#fbbf24",  # 3-4
        "#e2e8f0",  # 5-7
        "#60a5fa",  # 8-11
        "#e2e8f0",  # 12-15
        "#fbbf24",  # 16-19
        "#e2e8f0",  # 20-24
        "#60a5fa",  # 25-30
    ]

    bar_len = 18

    for g_idx, (nums, ang_grp, dist_f, ang_bar, gap_bar, gap_lbl) in enumerate(GROUPS):
        col = COLS[g_idx]
        n   = len(nums)

        ag  = math.radians(90 - ang_grp)   # angolo CCW da +X
        # flip_h inverte la componente orizzontale (specchio rispetto asse verticale)
        _sx = -1.0 if flip_h else 1.0
        gx  = cx + _sx * dist_f * R * math.cos(ag)
        gy  = cy - dist_f * R * math.sin(ag)

        # versore tangenziale lungo il cluster (invertito con flip_h)
        tx  = -math.sin(ag) if flip_h else math.sin(ag)
        ty  =  math.cos(ag)

        # versore radiale uscente
        r_grp = math.hypot(gx-cx, gy-cy)
        rx_g  = (gx-cx)/r_grp if r_grp > 0 else math.cos(ag)
        ry_g  = (gy-cy)/r_grp if r_grp > 0 else -math.sin(ag)

        # versore delle barrette (angolo speculare con flip_h)
        _bar_ang = (180.0 - ang_bar) if flip_h else ang_bar
        br  = math.radians(_bar_ang)
        bx  = math.cos(br); by = -math.sin(br)

        # ── Barrette ──────────────────────────────────────────────────────────
        for k in range(n):
            off = (k - (n-1) / 2.0) * gap_bar
            lx  = gx + off * tx
            ly  = gy + off * ty
            C.create_line(
                lx - bar_len/2 * bx, ly - bar_len/2 * by,
                lx + bar_len/2 * bx, ly + bar_len/2 * by,
                fill=col, width=2, capstyle="round"
            )

        # ── Etichette: base radiale dal centro gruppo, poi distribuite tangenzialmente
        label_r_off = bar_len / 2 + 12
        lbx = gx + label_r_off * rx_g
        lby = gy + label_r_off * ry_g

        for k, num in enumerate(nums):
            off = (k - (n-1) / 2.0) * gap_lbl
            nx  = lbx + off * tx
            ny  = lby + off * ty
            # Testo con alone scuro per leggibilità
            # tkinter non ha path_effects: simuliamo con 4 testi sfumati + testo principale
            for ddx, ddy in ((-1,0),(1,0),(0,-1),(0,1)):
                C.create_text(nx+ddx, ny+ddy, text=str(num),
                              fill="#0a0f1e",
                              font=("Segoe UI", 9, "bold"),
                              anchor="center")
            C.create_text(nx, ny, text=str(num),
                          fill=col,
                          font=("Segoe UI", 9, "bold"),
                          anchor="center")

    # ── Nyquist ───────────────────────────────────────────────────────────────
    if ps > 0:
        nyq = round(0.5 / ps * 10, 1)
        C.create_text(W // 2, H - 12,
                      text=f"Nyquist: {nyq} lp/cm",
                      fill="#94a3b8", font=("Segoe UI", 9, "bold"),
                      anchor="center")

class Ctp682RoiReviewWidget:
    """
    Versione embeddable di Ctp682RoiReviewWindow: popola un frame genitore
    invece di creare una finestra autonoma.

    Callback: on_confirm(data_dict) — chiamata quando l'utente clicca Calcola.
    """

    _CENTER_HIT_PX = 18
    _ROI_HIT_PX    = 8
    _TABLE_COLS    = ("Nome", "Row", "Col", "Ang°", "Dist mm", "HU mis.", "HU rif.", "ΔHU")
    _TABLE_WIDTHS  = (90, 46, 46, 50, 58, 52, 64, 50)
    _PSF_TYPES     = ["bead_0.28", "wire_0.05", "bead_0.18"]
    _PSF_COLORS    = {"bead_0.28": "#e879f9", "wire_0.05": "#fb923c", "bead_0.18": "#38bdf8"}
    _PSF_LABELS    = {"bead_0.28": "Bead 0.28mm", "wire_0.05": "Wire 0.05mm", "bead_0.18": "Bead 0.18mm"}

    def __init__(self, parent: tk.Frame, sl, meta_info: dict | None = None):
        from catphan700.modules import ctp682 as _ctp682
        self._ctp682 = _ctp682
        self.sl   = sl
        self.arr  = sl.pixel_array
        self.ps   = sl.pixel_spacing_mm
        self.on_confirm = None   # callback esterno
        _mi = meta_info or {}

        self._center  = list(_ctp682.find_phantom_center(self.arr, self.ps))
        self._r_roi   = max(3, int(_ctp682.ROI_RADIUS_MM / self.ps))
        self._rot_deg = 0.0
        self._flip_h  = bool(_mi.get("flip_h", False))
        self._offsets = []
        self.positions = []
        self._drag_what = None
        self._drag_off  = (0.0, 0.0)
        self._ramp_rect_pts  = []
        self._bead_ramp_pts  = [[], []]
        self._bead_ramp_sel  = 0
        self._psf_pins       = []
        self._wl_val  = float(_ctp682.REVIEW_WL)
        self._ww_val  = float(_ctp682.REVIEW_WW)
        self._zoom_scale  = 1.0
        self._zoom_center = None
        self._mode_var    = None
        self._spacing_z_var = None
        self._psf_type_var  = None
        self._th_cache    = {}   # cache spessore live: chiave=(r0,c0,r1,c1) → mm

        self._build_ui(parent)
        self._auto_place()
        # Applica Mirror H iniziale se impostato nella selezione slice
        if self._flip_h:
            self._mirror_lbl_var.set("Mirror H: ON ")
            self._mirror_btn.config(bg="#1d4ed8")
            cy, cx = self._center
            self._offsets = [(dr, -dc) for dr, dc in self._offsets]
            for pos, (dr, dc) in zip(self.positions, self._offsets):
                pos["row"] = int(round(cy + dr))
                pos["col"] = int(round(cx + dc))
                pos["mean_hu"] = self._measure_hu(pos["row"], pos["col"])
            self._reassign_all()
        self._draw()
        self._check_slice_quality()

    def _check_slice_quality(self):
        """Warning se delta HU medio suggerisce slice sbagliata."""
        if not self.positions:
            return
        deltas = [abs(p["mean_hu"] - p["nom_hu"])
                  for p in self.positions if p.get("nom_hu") is not None]
        if not deltas:
            return
        mean_delta = float(np.mean(deltas))
        max_hu     = float(self.arr.max())
        if mean_delta > 300 or max_hu < 100:
            msg = (f"⚠  Slice sospetta: Δ HU medio = {mean_delta:.0f} HU  "
                   f"(max HU = {max_hu:.0f}).  "
                   f"Considera di tornare alla selezione e scegliere "
                   f"una slice più centrale del modulo CTP682.")
            try:
                parent_frame = self._canvas.get_tk_widget().master
                frm_w = tk.Frame(parent_frame, bg="#7f1d1d", pady=3)
                frm_w.pack(fill=tk.X, before=self._canvas.get_tk_widget())
                tk.Label(frm_w, text=msg, bg="#7f1d1d", fg="#fecaca",
                         font=("Segoe UI", 9, "bold"),
                         justify=tk.LEFT, wraplength=900).pack(padx=10, pady=1)
            except Exception:
                pass
            print(f"[CTP682] ⚠  Slice sospetta: Δ HU medio = {mean_delta:.0f}  "
                  f"max HU = {max_hu:.0f}")

    def _auto_place(self):
        import math
        positions = self._ctp682.get_roi_positions(
            self.arr, tuple(self._center), self.ps)
        self.positions = []
        for pos in positions:
            r, c = pos["row"], pos["col"]
            mean_hu = self._measure_hu(r, c)
            self.positions.append({
                "name": pos["name"], "row": r, "col": c,
                "radius_px": pos["radius_px"],
                "nom_hu": pos["nom_hu"], "mean_hu": mean_hu,
            })
        self._compute_offsets()
        cy, cx = self._center
        # Calcola rotazione attuale
        if self.positions:
            rots = []
            for pos in self.positions:
                nom = next((a for n,a,_ in self._ctp682.INSERT_POSITIONS
                            if n == pos["name"]), None)
                if nom is None: continue
                found = math.degrees(math.atan2(-(pos["row"]-cy), pos["col"]-cx)) % 360
                rot = (found - nom + 180) % 360 - 180
                rots.append(rot)
            if rots:
                self._rot_deg = float(np.mean(rots))
                if hasattr(self, "_rot_var") and self._rot_var:
                    self._rot_var.set(round(self._rot_deg, 1))

    def _measure_hu(self, row, col):
        r_px = self._r_roi
        from catphan700_custom import circular_roi_mask
        mask = circular_roi_mask(self.arr.shape, (row, col), r_px)
        return float(np.mean(self.arr[mask]))

    def _compute_offsets(self):
        cy, cx = self._center
        self._offsets = [(p["row"] - cy, p["col"] - cx) for p in self.positions]

    def _reassign_all(self):
        import math
        cy, cx = self._center
        for pos in self.positions:
            pos["mean_hu"] = self._measure_hu(pos["row"], pos["col"])
        # Riassegna nome per nearest-HU
        from catphan700_custom import HU_TOLERANCE
        _ctp682 = self._ctp682
        for pos in self.positions:
            best_name = pos["name"]
            best_delta = abs(pos["mean_hu"] - pos["nom_hu"])
            for name, (nom, lo, hi) in _ctp682.HU_NOMINAL.items():
                delta = abs(pos["mean_hu"] - nom)
                if delta < best_delta:
                    best_delta = delta
                    best_name  = name
            pos["name"]   = best_name
            pos["nom_hu"] = _ctp682.HU_NOMINAL[best_name][0]
        self._compute_offsets()

    def _assign_name_new(self, mean_hu):
        best_name, best_nom, best_delta = "?", 0.0, float("inf")
        for name, (nom, lo, hi) in self._ctp682.HU_NOMINAL.items():
            if any(p["name"] == name for p in self.positions):
                continue
            delta = abs(mean_hu - nom)
            if delta < best_delta:
                best_delta = delta; best_name = name; best_nom = nom
        return best_name, best_nom

    def _roi_at(self, xd, yd):
        for i, pos in enumerate(self.positions):
            if math.hypot(xd - pos["col"], yd - pos["row"]) <= pos["radius_px"] + self._ROI_HIT_PX:
                return i
        return None

    def _build_ui(self, parent: tk.Frame):
        """Costruisce tutta la UI dentro parent."""
        from matplotlib.figure import Figure as MplFigure
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        from catphan700.modules import ctp682 as _ctp682

        # Barra modalità
        frm_mode = tk.Frame(parent, bg="#0f172a", pady=3)
        frm_mode.pack(fill=tk.X)
        tk.Label(frm_mode, text="Modalità:", bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=8)
        self._mode_var = tk.StringVar(value="roi")
        modes = [
            ("roi",         "ROI sensitometria",        "#facc15"),
            ("collocazione","Collocazione manuale",      "#38bdf8"),
            ("ramp",        "Ramp wire (rect)",          "#a3e635"),
            ("bead_ramp",   "Bead Ramp (2 rect vert.)",  "#fb923c"),
            ("psf",         "PSF / MTF",                 "#e879f9"),
        ]
        for val, label, color in modes:
            tk.Radiobutton(frm_mode, text=label, variable=self._mode_var, value=val,
                           bg="#0f172a", fg=color, selectcolor="#1e293b",
                           activebackground="#0f172a", font=("Segoe UI", 9),
                           command=self._on_mode_change
                           ).pack(side=tk.LEFT, padx=8)

        # Separatore + tipo pin inline (visibile solo in modalità psf)
        tk.Label(frm_mode, text="|", bg="#0f172a", fg="#334155",
                 font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=2)
        self._psf_type_var = tk.StringVar(value="bead_0.28")
        self._frm_pin_inline = tk.Frame(frm_mode, bg="#0f172a")
        tk.Label(self._frm_pin_inline, text="Tipo pin:",
                 bg="#0f172a", fg="#e879f9",
                 font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 2))
        for val, label in self._PSF_LABELS.items():
            tk.Radiobutton(self._frm_pin_inline, text=label,
                           variable=self._psf_type_var, value=val,
                           bg="#0f172a", fg=self._PSF_COLORS[val],
                           selectcolor="#1e293b", activebackground="#0f172a",
                           font=("Segoe UI", 9)
                           ).pack(side=tk.LEFT, padx=4)
        tk.Button(self._frm_pin_inline, text="Reset PSF",
                  fg="#e879f9", bg="#0f172a", relief=tk.FLAT,
                  command=lambda: [self._psf_pins.clear(), self._draw()]
                  ).pack(side=tk.LEFT, padx=6)

        # Separatore + selezione rampa bead inline (visibile solo in modalità bead_ramp)
        tk.Label(frm_mode, text="|", bg="#0f172a", fg="#334155",
                 font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=2)
        self._bead_ramp_sel_var = tk.IntVar(value=0)
        self._frm_bead_inline = tk.Frame(frm_mode, bg="#0f172a")
        tk.Label(self._frm_bead_inline, text="Spessore bead:",
                 bg="#0f172a", fg="#fb923c",
                 font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT, padx=(0, 2))
        for i, (lbl, color) in enumerate([
            ("R1 — 1.00 mm",  "#fb923c"),
            ("R2 — 0.25 mm",  "#fde68a"),
        ]):
            tk.Radiobutton(self._frm_bead_inline, text=lbl,
                           variable=self._bead_ramp_sel_var, value=i,
                           bg="#0f172a", fg=color,
                           selectcolor="#1e293b", activebackground="#0f172a",
                           font=("Segoe UI", 9),
                           command=lambda: setattr(self, "_bead_ramp_sel",
                                                   self._bead_ramp_sel_var.get())
                           ).pack(side=tk.LEFT, padx=4)
        tk.Button(self._frm_bead_inline, text="Reset",
                  fg="#fb923c", bg="#0f172a", relief=tk.FLAT,
                  command=lambda: [self._bead_ramp_pts[0].clear(),
                                   self._bead_ramp_pts[1].clear(), self._draw()]
                  ).pack(side=tk.LEFT, padx=6)

        self._lbl_mode_inst = tk.Label(frm_mode, text="", bg="#0f172a",
                                       fg="#94a3b8", font=("Segoe UI", 8, "italic"))
        self._lbl_mode_inst.pack(side=tk.RIGHT, padx=12)

        # _frm_bead_ramp mantenuto come frame vuoto per compatibilità con _on_mode_change
        self._frm_bead_ramp = tk.Frame(parent, bg="#0f172a")

        # Pulsanti azione
        frm_btn = tk.Frame(parent, bg="#0f172a")
        frm_btn.pack(fill=tk.X, pady=2)
        tk.Button(frm_btn, text="✔  Calcola", width=14,
                  bg="#1a7f3c", fg="white", font=("Segoe UI", 10, "bold"),
                  command=self._on_confirm_click).pack(side=tk.LEFT, padx=8)
        tk.Button(frm_btn, text="⟳  Auto ROI", width=11,
                  command=lambda: [self._auto_place(), self._draw()]
                  ).pack(side=tk.LEFT, padx=4)
        tk.Button(frm_btn, text="Reset Densitometria", width=18,
                  fg="#facc15", bg="#1e293b",
                  command=lambda: [self.positions.clear(),
                                   self._offsets.clear(), self._draw()]
                  ).pack(side=tk.LEFT, padx=4)
        tk.Button(frm_btn, text="Reset Ramp", width=10, fg="#fb923c",
                  command=lambda: [self._ramp_rect_pts.clear(),
                                   self._bead_ramp_pts[0].clear(),
                                   self._bead_ramp_pts[1].clear(),
                                   self._th_cache.clear(), self._draw()]
                  ).pack(side=tk.LEFT, padx=2)

        self._lbl_count = tk.Label(frm_btn, text="0/11",
                                   bg="#0f172a", fg="#facc15",
                                   font=("Segoe UI", 10, "bold"))
        self._lbl_count.pack(side=tk.RIGHT, padx=12)

        # ── Layout a due colonne indipendenti ─────────────────────────────
        # frm_left : canvas DICOM + slider WL/WW + rotazione
        # frm_right: tabella coordinate + schema nominale (senza toolbar)
        frm_cols = tk.Frame(parent, bg="#0f172a")
        frm_cols.pack(fill=tk.BOTH, expand=True)

        # ── Colonna sinistra: immagine ─────────────────────────────────────
        frm_left = tk.Frame(frm_cols, bg="#0f172a")
        frm_left.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.fig = MplFigure(figsize=(7, 7))
        self.fig.patch.set_facecolor("#111827")
        self.ax  = self.fig.add_subplot(111)
        self.canvas = FigureCanvasTkAgg(self.fig, master=frm_left)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.canvas.mpl_connect("button_press_event",   self._on_press)
        self.canvas.mpl_connect("motion_notify_event",  self._on_motion)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        self.canvas.mpl_connect("scroll_event",         self._on_scroll)

        # Slider WL/WW/Zoom (solo colonna sinistra)
        frm_wlww = tk.Frame(frm_left, bg="#1e293b")
        frm_wlww.pack(fill=tk.X, pady=(1, 0))
        v_min = float(self.arr.min()); v_max = float(self.arr.max())
        self._wl_var   = tk.DoubleVar(value=self._wl_val)
        self._ww_var   = tk.DoubleVar(value=self._ww_val)
        self._zoom_var = tk.DoubleVar(value=1.0)
        self._lbl_wlww = tk.Label(frm_wlww,
                                   text=f"WL={int(self._wl_val)}  WW={int(self._ww_val)}  Z=1.0×",
                                   bg="#1e293b", fg="#e2e8f0", font=("Cascadia Code", 8))

        def _on_wlww(_=None):
            self._wl_val     = self._wl_var.get()
            self._ww_val     = self._ww_var.get()
            self._zoom_scale = self._zoom_var.get()
            self._lbl_wlww.config(
                text=f"WL={int(self._wl_val)}  WW={int(self._ww_val)}  "
                     f"Z={self._zoom_scale:.1f}×")
            self._draw()

        for txt, var, lo, hi, res_v in [
            ("WL:", self._wl_var,  v_min, v_max, 1),
            ("WW:", self._ww_var,  1, max(1, v_max-v_min), 1),
            ("Z:",  self._zoom_var, 1.0, 8.0, 0.1),
        ]:
            tk.Label(frm_wlww, text=txt, bg="#1e293b", fg="#94a3b8",
                     font=("Segoe UI", 8)).pack(side=tk.LEFT)
            tk.Scale(frm_wlww, variable=var, from_=lo, to=hi, resolution=res_v,
                     orient=tk.HORIZONTAL, length=110, showvalue=False,
                     bg="#1e293b", highlightthickness=0,
                     troughcolor="#334155", sliderrelief="flat",
                     command=_on_wlww).pack(side=tk.LEFT, padx=(0, 4))
        self._lbl_wlww.pack(side=tk.LEFT, padx=6)
        tk.Button(frm_wlww, text="Reset W/Z", font=("Segoe UI", 8),
                  bg="#475569", fg="white", padx=4,
                  command=lambda: [
                      self._wl_var.set(float(_ctp682.REVIEW_WL)),
                      self._ww_var.set(float(_ctp682.REVIEW_WW)),
                      self._zoom_var.set(1.0)]).pack(side=tk.LEFT, padx=4)

        # Slider rotazione + Mirror H (colonna sinistra)
        frm_sl = tk.Frame(frm_left, bg="#0f172a")
        frm_sl.pack(fill=tk.X, pady=(0, 2))
        tk.Label(frm_sl, text="Rotazione:", bg="#0f172a", fg="#94a3b8",
                 font=("Segoe UI", 9)).pack(side=tk.LEFT)
        self._rot_var = tk.DoubleVar(value=0.0)
        self._rot_lbl = tk.Label(frm_sl, text="0.0°", width=7,
                                 bg="#0f172a", fg="#facc15",
                                 font=("Cascadia Code", 9))
        self._rot_lbl.pack(side=tk.RIGHT)
        tk.Scale(frm_sl, from_=-180, to=180, resolution=0.5,
                 orient=tk.HORIZONTAL, variable=self._rot_var,
                 command=self._on_rot_slider, showvalue=False,
                 bg="#0f172a", highlightthickness=0
                 ).pack(fill=tk.X, expand=True, side=tk.LEFT, padx=4)
        # Pulsante Mirror H — specchia sinistra/destra
        self._mirror_lbl_var = tk.StringVar(value="Mirror H: OFF")
        self._mirror_btn = tk.Button(
            frm_sl, textvariable=self._mirror_lbl_var,
            font=("Segoe UI", 8), bg="#374151", fg="white", width=13,
            command=self._toggle_mirror_h)
        self._mirror_btn.pack(side=tk.LEFT, padx=4)

        # ── Colonna destra: tabella + schema (nessuna toolbar) ─────────────
        frm_right = tk.Frame(frm_cols, bg="#111827", width=560)
        frm_right.pack(side=tk.RIGHT, fill=tk.Y)
        frm_right.pack_propagate(False)

        # Header tabella
        tk.Label(frm_right, text="Coordinate ROI",
                 bg="#1e3a5f", fg="white",
                 font=("Segoe UI", 9, "bold")).pack(fill=tk.X, pady=(0, 2))
        frm_head = tk.Frame(frm_right, bg="#1e3a5f")
        frm_head.pack(fill=tk.X)
        for col, w in zip(self._TABLE_COLS, self._TABLE_WIDTHS):
            tk.Label(frm_head, text=col, bg="#1e3a5f", fg="#cbd5e1",
                     font=("Cascadia Code", 8, "bold"), anchor="center",
                     width=w // 8).pack(side=tk.LEFT, ipadx=1, ipady=2, padx=1)

        # Righe tabella
        self._frm_rows = tk.Frame(frm_right, bg="#111827")
        self._frm_rows.pack(fill=tk.X)

        # Info centro (sopra lo schema)
        self._lbl_center = tk.Label(frm_right, text="Centro: —",
                                    bg="#111827", fg="#94a3b8",
                                    font=("Cascadia Code", 8))
        self._lbl_center.pack(fill=tk.X, padx=4, pady=(4, 2))

        # Schema nominale
        tk.Label(frm_right,
                 text="Schema inserti CTP682 — posizioni nominali",
                 bg="#111827", fg="#475569",
                 font=("Segoe UI", 8, "italic")).pack(fill=tk.X, padx=4)
        self._schema_canvas = tk.Canvas(
            frm_right, width=556, height=556,
            bg="#0a0f1e", highlightthickness=1,
            highlightbackground="#334155")
        self._schema_canvas.pack(fill=tk.X, pady=(2, 4))
        self._draw_schema()

        self._on_mode_change()

    # ── Metodi di modalità e disegno (identici a Ctp682RoiReviewWindow) ────

    def _on_mode_change(self):
        mode = self._mode_var.get() if self._mode_var else "roi"
        # Mostra/nascondi tipo pin inline (PSF)
        if hasattr(self, "_frm_pin_inline"):
            if mode == "psf":
                self._frm_pin_inline.pack(side=tk.LEFT, padx=4)
            else:
                self._frm_pin_inline.pack_forget()
        # Mostra/nascondi selezione bead ramp inline
        if hasattr(self, "_frm_bead_inline"):
            if mode == "bead_ramp":
                self._frm_bead_inline.pack(side=tk.LEFT, padx=4)
            else:
                self._frm_bead_inline.pack_forget()
        instructions = {
            "roi"         : "Drag centro CYAN = trasla tutto  |  Drag ROI = sposta  |  Click dx = rimuovi",
            "collocazione": "Click sinistro = nuova ROI identificata da HU  |  Click dx = rimuovi",
            "ramp"        : "Click 2 angoli del rettangolo sulla rampa wire 23° (verticale)",
            "bead_ramp"   : "Click 2 angoli del rettangolo sulla rampa bead — scegli spessore a destra",
            "psf"         : "Click sul pin (bead/wire) — scegli tipo a destra",
        }
        if self._lbl_mode_inst:
            self._lbl_mode_inst.config(text=instructions.get(mode, ""))

    def _on_rot_slider(self, value):
        new_deg = float(value)
        delta   = math.radians(new_deg - self._rot_deg)
        self._rot_deg = new_deg
        cy, cx = self._center
        for pos, (dr, dc) in zip(self.positions, self._offsets):
            new_dr = dr * math.cos(delta) - dc * math.sin(delta)
            new_dc = dr * math.sin(delta) + dc * math.cos(delta)
            pos["row"] = int(round(cy + new_dr))
            pos["col"] = int(round(cx + new_dc))
            pos["mean_hu"] = self._measure_hu(pos["row"], pos["col"])
        self._compute_offsets()
        self._reassign_all()
        self._rot_lbl.config(text=f"{new_deg:.1f}°")
        self._draw()

    def _toggle_mirror_h(self):
        """Specchia tutte le ROI sinistra/destra attorno al centro phantom."""
        self._flip_h = not self._flip_h
        self._mirror_lbl_var.set(
            "Mirror H: ON " if self._flip_h else "Mirror H: OFF")
        self._mirror_btn.config(
            bg="#1d4ed8" if self._flip_h else "#374151")
        cy, cx = self._center
        # (dr, dc) → (dr, -dc): riflette la componente colonna
        self._offsets = [(dr, -dc) for dr, dc in self._offsets]
        for pos, (dr, dc) in zip(self.positions, self._offsets):
            pos["row"] = int(round(cy + dr))
            pos["col"] = int(round(cx + dc))
            pos["mean_hu"] = self._measure_hu(pos["row"], pos["col"])
        self._reassign_all()
        self._draw()

    def _draw(self):
        from matplotlib.patches import Circle, Rectangle

        lo = self._wl_val - self._ww_val / 2
        hi = self._wl_val + self._ww_val / 2
        h, w = self.arr.shape

        self.ax.clear()
        if self._zoom_scale > 1.01 and self._zoom_center is not None:
            zc, zr = self._zoom_center
            hw = w / (2 * self._zoom_scale); hh = h / (2 * self._zoom_scale)
            x0 = max(0, zc-hw); x1 = min(w, zc+hw)
            y0 = max(0, zr-hh); y1 = min(h, zr+hh)
        else:
            x0, x1, y0, y1 = 0, w, 0, h

        self.ax.imshow(self.arr, cmap="gray", vmin=lo, vmax=hi,
                       origin="upper", extent=[0, w, h, 0])
        self.ax.set_xlim(x0, x1); self.ax.set_ylim(y1, y0)

        cy, cx = self._center
        r_ph   = self._ctp682.PHANTOM_RADIUS_MM / self.ps
        self.ax.add_patch(Circle((cx, cy), r_ph,
                                 color="cyan", fill=False, lw=1.5, ls="--", alpha=0.5))
        self.ax.add_patch(Circle((cx, cy), self._CENTER_HIT_PX,
                                 color="cyan", fill=False, lw=1, ls=":", alpha=0.6))
        self.ax.plot(cx, cy, "+c", ms=14, lw=2)

        for pos in self.positions:
            r, c  = int(round(pos["row"])), int(round(pos["col"]))
            rpx   = pos["radius_px"]
            hu    = pos["mean_hu"]
            nom   = pos["nom_hu"]
            delta = hu - nom
            tol   = self._ctp682.HU_TOLERANCE_PER_MAT.get(pos["name"],
                                                           self._ctp682.HU_TOLERANCE)
            ok    = abs(delta) <= tol
            color = "#22c55e" if ok else "#ef4444"
            self.ax.add_patch(Circle((c, r), rpx, color=color, fill=False, lw=2.0))
            self.ax.text(c, r - rpx - 3, pos["name"], color=color, fontsize=7,
                         ha="center", va="bottom", fontweight="bold",
                         bbox=dict(boxstyle="round,pad=0.1", fc="#000000bb", ec="none"))
            if rpx >= 6:
                self.ax.text(c, r, f"{hu:.0f}\n\u0394{delta:+.0f}",
                             color="white", fontsize=6, ha="center", va="center",
                             bbox=dict(boxstyle="square,pad=0.0", fc="#00000000", ec="none"))

        # Wire ramp — verde (coerente con radio "Ramp wire")
        if len(self._ramp_rect_pts) == 1:
            pr, pc = self._ramp_rect_pts[0]
            self.ax.plot(pc, pr, "D", ms=8, color="#a3e635")
        elif len(self._ramp_rect_pts) == 2:
            (r0, c0), (r1, c1) = self._ramp_rect_pts
            rm, rM = min(r0,r1), max(r0,r1); cm, cM = min(c0,c1), max(c0,c1)
            self.ax.add_patch(Rectangle((cm, rm), cM-cm, rM-rm,
                                        color="#a3e635", fill=False, lw=2))
            try:
                key_th = (rm, cm, rM, cM)
                if key_th not in self._th_cache:
                    self._th_cache[key_th] = self._ctp682.measure_thickness_from_rect(
                        self.arr, self._ramp_rect_pts, self.ps, self.sl.slice_thickness_mm)
                th    = self._th_cache[key_th]
                label = f"Wire Z={th:.2f}mm" if th > 0 else \
                        f"Wire {(cM-cm)*self.ps:.1f}×{(rM-rm)*self.ps:.1f}mm"
            except Exception:
                label = f"Wire {(cM-cm)*self.ps:.1f}×{(rM-rm)*self.ps:.1f}mm"
            self.ax.text((cm+cM)/2, rm-4, label, color="#a3e635", fontsize=7,
                         ha="center", bbox=dict(fc="#00000099", ec="none",
                                                boxstyle="round,pad=0.15"))

        # Bead ramp — arancio, spacing fissi per tipo, misura live
        bead_colors   = ["#fb923c", "#fcd34d"]
        bead_spacings = [1.00, 0.25]   # mm — R1 grossolana, R2 fine
        for ri, (pts, color, spacing_z) in enumerate(
                zip(self._bead_ramp_pts, bead_colors, bead_spacings)):
            if len(pts) == 1:
                pr, pc = pts[0]
                self.ax.plot(pc, pr, "s", ms=8, color=color)
            elif len(pts) == 2:
                (r0,c0),(r1,c1) = pts
                rm,rM = min(r0,r1),max(r0,r1); cm,cM = min(c0,c1),max(c0,c1)
                self.ax.add_patch(Rectangle((cm,rm), cM-cm, rM-rm,
                                            color=color, fill=False, lw=2.5))
                try:
                    key_b = (ri, rm, cm, rM, cM)
                    if key_b not in self._th_cache:
                        bd = self._ctp682.measure_thickness_from_bead_ramps(
                            self.arr, list(pts), list(pts),
                            self.ps, spacing_z, self.sl.slice_thickness_mm)
                        self._th_cache[key_b] = bd
                    bd  = self._th_cache[key_b]
                    th  = bd.get("ramp1_thickness", 0.0)
                    np_ = bd.get("ramp1_n_peaks", 0)
                    lbl = (f"Bead Ramp {ri+1} — Z={th:.2f}mm ({np_} picchi)"
                           if th > 0 else f"Bead Ramp {ri+1} — nessun picco")
                except Exception:
                    lbl = f"Bead Ramp {ri+1}"
                self.ax.text((cm+cM)/2, rm-4, lbl, color=color, fontsize=7,
                             ha="center", bbox=dict(fc="#00000099", ec="none",
                                                    boxstyle="round,pad=0.15"))

        # PSF pins
        for i, pin in enumerate(self._psf_pins):
            pr, pc  = pin["rc"]
            ptype   = pin.get("type", "bead_0.28")
            color   = self._PSF_COLORS.get(ptype, "#e879f9")
            label   = self._PSF_LABELS.get(ptype, ptype)
            r_px    = max(4, int(5.0 / self.ps))
            self.ax.add_patch(Circle((pc, pr), r_px, color=color, fill=False, lw=2))
            self.ax.text(pc + r_px + 4, pr - 4, f"PSF{i+1} ({label})",
                         color=color, fontsize=7, fontweight="bold")

        n = len(self.positions)
        self._lbl_count.config(text=f"{n}/11")
        self.ax.set_title(
            f"Centro: row={int(cy)} col={int(cx)}  |  Rot={self._rot_deg:.1f}°  |  "
            f"[{n}/11 ROI]",
            fontsize=7.5, color="white", pad=3)
        self.ax.set_facecolor("#111827")
        self.ax.axis("off")
        self.fig.tight_layout(pad=0.2)
        self.canvas.draw()
        self._refresh_table()
        self._on_mode_change()

    def _refresh_table(self):
        for w in self._frm_rows.winfo_children():
            w.destroy()
        cy, cx = self._center
        self._lbl_center.config(
            text=f"Centro: row={int(cy)}  col={int(cx)}  ps={self.ps:.4f} mm/px")
        positions_sorted = sorted(
            self.positions,
            key=lambda p: math.degrees(math.atan2(-(p["row"]-cy), p["col"]-cx)) % 360)
        BG_EVEN, BG_ODD = "#1e293b", "#0f172a"
        for i, pos in enumerate(positions_sorted):
            r, c   = pos["row"], pos["col"]
            hu     = pos["mean_hu"]; nom = pos["nom_hu"]; delta = hu - nom
            tol    = self._ctp682.HU_TOLERANCE_PER_MAT.get(pos["name"],
                                                            self._ctp682.HU_TOLERANCE)
            ok     = abs(delta) <= tol
            hu_lo  = self._ctp682.HU_NOMINAL[pos["name"]][1]
            hu_hi  = self._ctp682.HU_NOMINAL[pos["name"]][2]
            dist_mm = math.hypot(r-cy, c-cx) * self.ps
            ang_deg = math.degrees(math.atan2(-(r-cy), c-cx)) % 360
            bg = BG_EVEN if i % 2 == 0 else BG_ODD
            fg_hu = "#22c55e" if ok else "#ef4444"
            frm_r = tk.Frame(self._frm_rows, bg=bg)
            frm_r.pack(fill=tk.X)
            for (val, fg), col_w in zip([
                (pos["name"], "#e2e8f0"), (str(r), "#93c5fd"), (str(c), "#93c5fd"),
                (f"{ang_deg:.1f}", "#fbbf24"), (f"{dist_mm:.1f}", "#fbbf24"),
                (f"{hu:.0f}", fg_hu), (f"[{hu_lo:.0f}÷{hu_hi:.0f}]", "#64748b"),
                (f"{delta:+.0f}", fg_hu),
            ], self._TABLE_WIDTHS):
                tk.Label(frm_r, text=val, bg=bg, fg=fg,
                         font=("Cascadia Code", 8), anchor="center",
                         width=col_w // 8).pack(side=tk.LEFT, ipadx=2, ipady=1, padx=1)
        if hasattr(self, "_schema_canvas"):
            self._draw_schema()

    # ── Schema nominale CTP682 ──────────────────────────────────────────────

    # Posizioni fisiche dal manuale Catphan 700 Fig. 3-3.
    # Angolo CCW da asse +X (ore 3). Phantom r=75mm.
    # Inserti periferici a 57mm dal centro (quasi al bordo).
    # Water container più interno a 38mm.
    _SCHEMA_POSITIONS = {
        # nome            ang_CCW   dist_mm   colore
        "Air":          (  90.0,   57.0, "#94a3b8"),  # ore 12 — top
        "Acrylic":      (  45.0,   57.0, "#38bdf8"),  # ore 1:30
        "Bone 50%":     (   0.0,   57.0, "#f43f5e"),  # ore 3 — E
        "LDPE":         ( 330.0,   57.0, "#fbbf24"),  # ore 4:30
        "Bone 20%":     ( 300.0,   57.0, "#e879f9"),  # ore 5
        "Teflon":       ( 260.0,   57.0, "#f87171"),  # ore 6:30 — S
        "Polystyrene":  ( 225.0,   57.0, "#a78bfa"),  # ore 7:30
        "Delrin":       ( 195.0,   57.0, "#fb923c"),  # ore 8:30 — W
        "Lung #7112":   ( 150.0,   57.0, "#34d399"),  # ore 9:30 — NW
        "PMP":          ( 120.0,   57.0, "#60a5fa"),  # ore 10:30
    }

    _SCHEMA_SHORT = {
        "Air": "Air", "Acrylic": "Acr", "PMP": "PMP",
        "Lung #7112": "Lung", "LDPE": "LDPE", "Polystyrene": "PS",
        "Teflon": "Tefl", "Delrin": "Delr",
        "Bone 20%": "B20%", "Bone 50%": "B50%",
    }

    def _draw_schema(self):
        """
        Schema nominale CTP682.
        Scala: phantom r=75mm → 44% del canvas.
        Inserti a distanza fisica corretta (57mm o 38mm).
        Bordo verde=PASS, rosso=FAIL, grigio=non misurato.
        """
        import math
        C = self._schema_canvas
        C.delete("all")
        W = int(C["width"]); H = int(C["height"])
        cx = W / 2;          cy = H / 2
        R_ph = W * 0.44     # px per 75mm raggio phantom
        mm2px = R_ph / 75  # px/mm

        # Sfondo
        C.create_oval(cx-R_ph, cy-R_ph, cx+R_ph, cy+R_ph,
                      fill="#0d1b2a", outline="#1e3a5f", width=1)
        # Cerchio phantom tratteggiato
        C.create_oval(cx-R_ph, cy-R_ph, cx+R_ph, cy+R_ph,
                      fill="", outline="#334155", width=2, dash=(6, 4))
        # Anello a 57mm (guida visiva)
        r57 = 57.0 * mm2px
        C.create_oval(cx-r57, cy-r57, cx+r57, cy+r57,
                      fill="", outline="#1e2d40", width=1, dash=(3, 6))
        # Croce centro
        a = 10
        C.create_line(cx-a, cy, cx+a, cy, fill="#334155", width=1)
        C.create_line(cx, cy-a, cx, cy+a, fill="#334155", width=1)
        # Etichetta Air hole in cima
        C.create_text(cx, 10, text="▲  Air hole",
                      fill="#64748b", font=("Segoe UI", 8), anchor="n")
        # Legenda in fondo
        C.create_text(W//2, H-10,
                      text="● Verde=PASS  ● Rosso=FAIL  ● Grigio=non misurato",
                      fill="#334155", font=("Segoe UI", 7), anchor="center")

        # Mappa nome → PASS/FAIL/HU
        meas = {}
        for p in self.positions:
            hu = p.get("mean_hu"); nom = p.get("nom_hu"); name = p.get("name","")
            try:
                tol = self._ctp682.HU_TOLERANCE_PER_MAT.get(name, self._ctp682.HU_TOLERANCE)
                ok  = abs(hu-nom) <= tol if hu is not None else None
            except Exception:
                ok = None
            meas[name] = {"hu": hu, "ok": ok}

        r_ins = max(18, int(W * 0.070))   # raggio cerchio inserto

        for ins_name, (ang_nom, dist_mm, base_col) in self._SCHEMA_POSITIONS.items():
            ang_rad = math.radians(ang_nom)
            d_px    = dist_mm * mm2px
            xi = cx + d_px * math.cos(ang_rad)
            yi = cy - d_px * math.sin(ang_rad)

            m  = meas.get(ins_name, {})
            ok = m.get("ok"); hu = m.get("hu")

            if ok is True:    rc, rw = "#22c55e", 3
            elif ok is False: rc, rw = "#ef4444", 3
            else:             rc, rw = "#4b5563", 1

            # Cerchio inserto
            C.create_oval(xi-r_ins, yi-r_ins, xi+r_ins, yi+r_ins,
                          fill="#111827", outline=rc, width=rw)
            # Disco colorato interno
            rd = max(8, r_ins//2)
            C.create_oval(xi-rd, yi-rd, xi+rd, yi+rd, fill=base_col, outline="")
            # Nome breve
            short = self._SCHEMA_SHORT.get(ins_name, ins_name[:4])
            C.create_text(xi, yi-3, text=short, fill="#f1f5f9",
                          font=("Segoe UI", 8, "bold"), anchor="center")
            # HU misurato
            if hu is not None:
                C.create_text(xi, yi+10, text=f"{hu:.0f}",
                              fill=rc, font=("Cascadia Code", 7, "bold"),
                              anchor="center")

    # ── Event handlers ──────────────────────────────────────────────────────

    def _on_press(self, event):
        if event.inaxes is None or event.xdata is None:
            return
        xd, yd = event.xdata, event.ydata
        mode   = self._mode_var.get() if self._mode_var else "roi"

        if mode == "bead_ramp":
            ri = self._bead_ramp_sel
            if event.button == 1:
                if len(self._bead_ramp_pts[ri]) < 2:
                    self._bead_ramp_pts[ri].append((int(round(yd)), int(round(xd))))
                    self._draw()
            elif event.button == 3 and self._bead_ramp_pts[ri]:
                self._bead_ramp_pts[ri].pop(); self._draw()
            return

        if mode == "ramp":
            if event.button == 1:
                if len(self._ramp_rect_pts) < 2:
                    self._ramp_rect_pts.append((int(round(yd)), int(round(xd))))
                    self._draw()
            elif event.button == 3 and self._ramp_rect_pts:
                self._ramp_rect_pts.pop(); self._draw()
            return

        if mode == "psf":
            if event.button == 1:
                ptype = self._psf_type_var.get() if self._psf_type_var else "bead_0.28"
                self._psf_pins.append({"rc": (int(round(yd)), int(round(xd))), "type": ptype})
                self._draw()
            elif event.button == 3 and self._psf_pins:
                self._psf_pins.pop(); self._draw()
            return

        if mode == "collocazione":
            if event.button == 1:
                cy, cx = self._center
                row, col = int(round(yd)), int(round(xd))
                dist_mm  = math.hypot(row-cy, col-cx) * self.ps
                if dist_mm <= self._ctp682.PHANTOM_RADIUS_MM * 0.95:
                    mean_hu = self._measure_hu(row, col)
                    name, nom_hu = self._assign_name_new(mean_hu)
                    self.positions.append({"name": name, "row": row, "col": col,
                                           "radius_px": self._r_roi,
                                           "nom_hu": nom_hu, "mean_hu": mean_hu})
                    self._compute_offsets(); self._draw()
            elif event.button == 3:
                idx = self._roi_at(xd, yd)
                if idx is not None:
                    self.positions.pop(idx); self._compute_offsets()
                    self._reassign_all(); self._draw()
            return

        # ROI mode
        if event.button == 3:
            idx = self._roi_at(xd, yd)
            if idx is not None:
                self.positions.pop(idx); self._compute_offsets()
                self._reassign_all(); self._draw()
            return

        cy, cx = self._center
        if math.hypot(xd-cx, yd-cy) <= self._CENTER_HIT_PX:
            self._drag_what = "center"; self._drag_off = (xd-cx, yd-cy)
        else:
            idx = self._roi_at(xd, yd)
            if idx is not None:
                self._drag_what = idx; pos = self.positions[idx]
                self._drag_off = (xd - pos["col"], yd - pos["row"])

    def _on_motion(self, event):
        if self._drag_what is None or event.xdata is None:
            return
        xd, yd = event.xdata, event.ydata
        if self._drag_what == "center":
            old_cy, old_cx = self._center
            new_cx = xd - self._drag_off[0]
            new_cy = yd - self._drag_off[1]
            d_r = new_cy - old_cy
            d_c = new_cx - old_cx
            self._center = [new_cy, new_cx]
            for pos in self.positions:
                # Arrotonda sempre a int per evitare accumulo di float
                pos["row"] = int(round(pos["row"] + d_r))
                pos["col"] = int(round(pos["col"] + d_c))
        else:
            pos = self.positions[self._drag_what]
            pos["col"] = int(round(xd - self._drag_off[0]))
            pos["row"] = int(round(yd - self._drag_off[1]))
            pos["mean_hu"] = self._measure_hu(pos["row"], pos["col"])
            self._compute_offsets(); self._reassign_all()
        self._draw()

    def _on_release(self, event):
        self._drag_what = None

    def _on_scroll(self, event):
        if event.xdata is None: return
        factor = 1.2 if event.button == "up" else (1/1.2)
        self._zoom_scale = max(1.0, min(8.0, self._zoom_scale * factor))
        self._zoom_center = (event.xdata, event.ydata)
        if self._zoom_var:
            self._zoom_var.set(round(self._zoom_scale, 2))
        self._draw()

    def _on_confirm_click(self):
        ramp_rect  = self._ramp_rect_pts if len(self._ramp_rect_pts) == 2 else None
        r1 = self._bead_ramp_pts[0]; r2 = self._bead_ramp_pts[1]
        # Spacing fisso dal manuale: R1 grossolana=1mm, R2 fine=0.25mm
        bead_ramps = None
        if len(r1) == 2 and len(r2) == 2:
            bead_ramps = {"rect1": list(r1), "rect2": list(r2),
                          "spacing_r1_mm": 1.00, "spacing_r2_mm": 0.25}
        elif len(r1) == 2:
            bead_ramps = {"rect1": list(r1), "rect2": list(r1),
                          "spacing_r1_mm": 1.00, "spacing_r2_mm": 1.00}
        elif len(r2) == 2:
            bead_ramps = {"rect1": list(r2), "rect2": list(r2),
                          "spacing_r1_mm": 0.25, "spacing_r2_mm": 0.25}
        data = {
            "positions"  : [dict(p) for p in self.positions],
            "ramp_rect"  : ramp_rect,
            "bead_ramps" : bead_ramps,
            "psf_pins"   : list(self._psf_pins),
        }
        if callable(self.on_confirm):
            self.on_confirm(data)


# ==============================================================================
# WIDGET EMBEDDED — CTP714
# ==============================================================================

# Ctp714ViewerWidget rimossa — CTP714 è ora un esame obiettivo.
# La UI è costruita direttamente in AnalysisNotebook._build_tab_714.



class Ctp515ViewerWidget:
    """
    Widget embedded CTP515.

    Comportamento:
    - Mostra TUTTE le ROI automatiche (verde=visibile, rosso=non visibile).
    - Cerchio BG singolo centrato sul phantom: spostabile con drag,
      ridimensionabile con drag-bordo o slider. Rappresenta il raggio
      MEDIO dell'anello (larghezza fissa 10 mm attorno ad esso).
    - Slider Rot° (±180°) + pulsante Rot=0: ruota in blocco tutte le ROI
      automatiche come nel CTP682, per correggere flip/rotazione phantom.
    - Click su area libera → nuova ROI manuale (lime, tratteggiata).
    - Drag centro ROI → sposta; drag bordo → ridimensiona.
    - Click dx su ROI → rimuovi (solo manuali).
    - Conferma → chiama analyze_ctp515_manual con auto+manuali e BG corrente.
    """
    def __init__(self, parent, sl, res_auto, on_confirm=None, meta_info=None):
        from catphan700.modules import ctp515 as _ctp515
        self._ctp515    = _ctp515
        self.sl         = sl
        self.res_auto   = res_auto
        self.on_confirm = on_confirm
        self.meta_info  = meta_info or {}
        self.arr  = sl.pixel_array.astype(np.float32)
        self.ps   = sl.pixel_spacing_mm
        self.cy, self.cx = res_auto.phantom_center_rc
        self._build(parent)

    def _build(self, parent):
        from catphan700.modules import ctp515 as _ctp515
        arr = self.arr; ps = self.ps
        cx0 = self.cx; cy0 = self.cy
        res_auto = self.res_auto

        # ── Costanti BG (compatibile con versione nuova e vecchia di ctp515) ─
        BG_INNER = getattr(_ctp515, 'BG_RING_INNER_MM', 62.0)
        BG_OUTER = getattr(_ctp515, 'BG_RING_OUTER_MM', 72.0)
        # Il cerchio BG visibile usa il raggio MEDIO dell'anello
        _bg_r_mid = [(BG_INNER + BG_OUTER) / 2.0]   # mm, spostabile
        _bg_center = [[int(cy0), int(cx0)]]           # [row, col], spostabile
        _bg_half_w = (BG_OUTER - BG_INNER) / 2.0     # metà larghezza anello (fisso)

        # ── Stato ROI ─────────────────────────────────────────────────────────
        _manual_rois = []
        _rot_deg     = [getattr(res_auto, 'rotation_deg', 0.0)]
        _drag_info   = [None]   # None | ("roi_m",idx,"c"|"b") |
                                #       ("roi_a",idx,"c"|"b") |
                                #       ("bg_move") | ("bg_resize")
        _zoom_info   = [1.0, None]
        _HIT_B       = 9   # px hit-test bordo
        _roi_cnt     = [1]
        _flip_h      = [bool(self.meta_info.get('flip_h', False))]

        def _rot_rois():
            """Calcola posizioni ROI automatiche per la rotazione corrente.
            Se _flip_h[0] è True, inverte sinistra/destra (negate sin → 
            equivalente a acquisizione Feet First / phantom specchiato).
            """
            rot_rad  = math.radians(_rot_deg[0])
            sin_sign = -1.0 if _flip_h[0] else 1.0   # flip H
            diam     = np.array([15., 9., 8., 7., 6., 5., 4., 3., 2.])
            pos      = np.deg2rad([-180., -60., 60.]) + rot_rad
            offs     = np.deg2rad([0., 19.307, 35.276, 48.666, 62.167,
                                   74.449, 83.083, 90.029, 96.103])
            R        = 50.0 / ps
            out = []
            # Con flip_h i due archi simmetrici (-60° e +60°) si scambiano di posizione:
            # -60° passa da sinistra (0.5%) a destra, +60° da destra (0.3%) a sinistra.
            _ctrs = [1.0, 0.3, 0.5] if _flip_h[0] else [1.0, 0.5, 0.3]
            for base_ang, ctr in zip(pos, _ctrs):
                tag = {1.0:"1%", 0.5:"05%", 0.3:"03%"}[ctr]
                for d, off in zip(diam, offs):
                    ang = base_ang + off
                    r   = int(round(cy0 - R * math.cos(ang)))
                    c   = int(round(cx0 + sin_sign * R * math.sin(ang)))
                    rpx = max(1, int(round((d / 2.0) / ps)))
                    out.append({"center_rc": (r, c), "radius_px": rpx,
                                "name": f"S_{d:.0f}mm_{tag}", "contrast": ctr})
            return out

        _auto = [_rot_rois()]

        # ── WL/WW iniziale sull'acrilico ──────────────────────────────────────
        Y0, X0  = np.ogrid[:arr.shape[0], :arr.shape[1]]
        _d2     = (Y0 - cy0)**2 + (X0 - cx0)**2
        _m_wl   = (_d2 >= (30./ps)**2) & (_d2 <= (50./ps)**2)
        _wl_v   = arr[_m_wl]
        wl_init = float(np.mean(_wl_v)) if _wl_v.size > 0 else float(np.mean(arr))
        ww_init = 80.0 if self.sl.is_hu else 30.0

        # ── Barra info ────────────────────────────────────────────────────────
        frm_top = tk.Frame(parent, bg="#1e3a5f", pady=4)
        frm_top.pack(fill=tk.X)
        tk.Label(frm_top,
                 text="Verde=vis  Rosso=non vis  Lime(---)=manuale  "
                      "Arancio(---)=BG  |  Drag=sposta  Drag-bordo=resize  "
                      "Click dx=rimuovi ROI man.",
                 bg="#1e3a5f", fg="#facc15", font=("Segoe UI", 8)
                 ).pack(side=tk.LEFT, padx=8)
        lbl_n = tk.Label(frm_top, text="", bg="#1e3a5f", fg="white",
                         font=("Segoe UI", 8))
        lbl_n.pack(side=tk.RIGHT, padx=8)

        # ── Pulsanti ──────────────────────────────────────────────────────────
        frm_btn = tk.Frame(parent)
        frm_btn.pack(fill=tk.X, pady=2, padx=8)
        tk.Button(frm_btn, text="✔  Conferma", width=14,
                  bg="#1a7f3c", fg="white", font=("Segoe UI", 10, "bold"),
                  command=lambda: _confirm()).pack(side=tk.LEFT, padx=8)
        tk.Button(frm_btn, text="⟳  Usa automatico", width=16,
                  command=lambda: _use_auto()).pack(side=tk.LEFT, padx=4)
        tk.Button(frm_btn, text="Reset manuale", width=13, bg="#7f1d1d", fg="white",
                  command=lambda: [_manual_rois.clear(), _redraw()]
                  ).pack(side=tk.LEFT, padx=4)

        # ── Slider: WL, WW, Zoom ──────────────────────────────────────────────
        frm_sl = tk.Frame(parent)
        frm_sl.pack(fill=tk.X, padx=8, pady=2)
        v_min   = float(np.percentile(arr, 1))
        v_max   = float(np.percentile(arr, 99))
        wl_var  = tk.DoubleVar(value=round(wl_init))
        ww_var  = tk.DoubleVar(value=round(ww_init))
        zom_var = tk.DoubleVar(value=1.0)
        rot_var = tk.DoubleVar(value=_rot_deg[0])

        def _mks(frm, lbl, var, lo, hi, res=1, length=110, extra_cmd=None):
            tk.Label(frm, text=lbl, font=("Segoe UI", 8)).pack(side=tk.LEFT)
            tk.Label(frm, textvariable=var, width=6,
                     font=("Cascadia Code", 8), anchor="e"
                     ).pack(side=tk.LEFT, padx=(1, 3))
            def _cb(_):
                _zoom_info[0] = zom_var.get()
                if extra_cmd: extra_cmd()
                _redraw()
            tk.Scale(frm, variable=var, from_=lo, to=hi, resolution=res,
                     orient=tk.HORIZONTAL, length=length, showvalue=False,
                     command=_cb).pack(side=tk.LEFT, padx=(0, 8))

        _mks(frm_sl, "WL:", wl_var, v_min, v_max)
        _mks(frm_sl, "WW:", ww_var, 1, max(1, (v_max-v_min)*0.5))
        _mks(frm_sl, "Zoom:", zom_var, 1.0, 6.0, res=0.1)
        def _rot_changed():
            _rot_deg[0] = rot_var.get()
            _auto[0]    = _rot_rois()
        _mks(frm_sl, "Rot°:", rot_var, -180., 180., res=0.5,
             extra_cmd=_rot_changed)

        tk.Button(frm_sl, text="Auto",  font=("Segoe UI", 8), bg="#64748b", fg="white",
                  command=lambda: [wl_var.set(round(wl_init)),
                                   ww_var.set(round(ww_init)),
                                   zom_var.set(1.0), _redraw()]
                  ).pack(side=tk.LEFT, padx=2)
        tk.Button(frm_sl, text="Rot=0", font=("Segoe UI", 8), bg="#374151", fg="white",
                  command=lambda: [rot_var.set(0.0), _rot_changed(), _redraw()]
                  ).pack(side=tk.LEFT, padx=2)
        # Pulsante Mirror H: inverte sinistra/destra (corregge Feet First)
        _mirror_lbl = tk.StringVar(value="Mirror H: OFF")
        _mirror_btn = tk.Button(frm_sl, textvariable=_mirror_lbl,
                  font=("Segoe UI", 8), bg="#374151", fg="white", width=13)
        def _toggle_mirror():
            _flip_h[0] = not _flip_h[0]
            _mirror_lbl.set("Mirror H: ON " if _flip_h[0] else "Mirror H: OFF")
            _mirror_btn.config(bg="#1d4ed8" if _flip_h[0] else "#374151")
            _auto[0] = _rot_rois()
            _redraw()
        _mirror_btn.config(
            command=_toggle_mirror,
            bg="#1d4ed8" if _flip_h[0] else "#374151")
        _mirror_btn.pack(side=tk.LEFT, padx=4)

        # Slider BG raggio medio
        frm_bg = tk.Frame(parent)
        frm_bg.pack(fill=tk.X, padx=8, pady=2)
        bg_r_var = tk.DoubleVar(value=_bg_r_mid[0])
        def _bg_r_changed(_=None):
            _bg_r_mid[0] = bg_r_var.get()
            _redraw()
        tk.Label(frm_bg, text="BG r mm:", font=("Segoe UI", 8)).pack(side=tk.LEFT)
        tk.Label(frm_bg, textvariable=bg_r_var, width=6,
                 font=("Cascadia Code", 8), anchor="e").pack(side=tk.LEFT, padx=(1,3))
        tk.Scale(frm_bg, variable=bg_r_var, from_=4.0, to=73.0, resolution=0.5,
                 orient=tk.HORIZONTAL, length=140, showvalue=False,
                 command=_bg_r_changed).pack(side=tk.LEFT, padx=(0, 8))
        tk.Label(frm_bg, text=f"(anello ±{_bg_half_w:.0f}mm attorno al raggio)  "
                               "Drag cerchio arancio per spostare/ridimensionare",
                 font=("Segoe UI", 8), fg="#94a3b8").pack(side=tk.LEFT)

        # ── Figura Matplotlib ─────────────────────────────────────────────────
        fig = MplFigure(figsize=(14, 6))
        fig.patch.set_facecolor("#111827")
        ax_img, ax_plot = fig.subplots(1, 2)
        canvas = FigureCanvasTkAgg(fig, master=parent)
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        # ── CNR live con l'anello BG corrente ────────────────────────────────
        def _live_cnr(rc, rpx):
            from catphan700_custom import circular_roi_mask as _crm
            om_v = arr[_crm(arr.shape, rc, rpx)]
            bcy, bcx = _bg_center[0]
            r_in  = (_bg_r_mid[0] - _bg_half_w) / ps
            r_out = (_bg_r_mid[0] + _bg_half_w) / ps
            Y2, X2 = np.ogrid[:arr.shape[0], :arr.shape[1]]
            d2 = (Y2-bcy)**2 + (X2-bcx)**2
            bm = (d2 >= r_in**2) & (d2 <= r_out**2)
            if bm.sum() < 10:
                bm = _crm(arr.shape, (bcy, bcx), max(5, int(10./ps)))
            bg  = float(np.mean(arr[bm])); bg_s = float(np.std(arr[bm]))
            ob  = float(np.mean(om_v)) if om_v.size > 0 else bg
            return abs(ob - bg) / max(bg_s, 0.1), bg, bg_s

        # ── Redraw ────────────────────────────────────────────────────────────
        def _redraw():
            wl = wl_var.get(); ww = ww_var.get()
            zoom = _zoom_info[0]; zc = _zoom_info[1]
            h_img, w_img = arr.shape
            ax_img.clear()
            ax_img.imshow(arr, cmap="gray", vmin=wl-ww/2, vmax=wl+ww/2,
                          origin="upper", extent=[0, w_img, h_img, 0])
            if zoom > 1.01 and zc is not None:
                hw = w_img/(2*zoom); hh = h_img/(2*zoom)
                ax_img.set_xlim(max(0, zc[0]-hw), min(w_img, zc[0]+hw))
                ax_img.set_ylim(min(h_img, zc[1]+hh), max(0, zc[1]-hh))

            ax_img.plot(cx0, cy0, "+c", ms=10, lw=1.5)

            # Cerchio BG arancio tratteggiato (raggio medio, spostabile)
            bcy, bcx = _bg_center[0]
            r_mid_px = _bg_r_mid[0] / ps
            ax_img.add_patch(MplCircle((bcx, bcy), r_mid_px,
                color="orange", fill=False, lw=2.0, ls="--", alpha=0.9))
            ax_img.text(bcx, bcy - r_mid_px - 6,
                        f"BG r={_bg_r_mid[0]:.0f}mm (±{_bg_half_w:.0f}mm)",
                        color="orange", fontsize=6.5, ha="center",
                        bbox=dict(boxstyle="round,pad=0.12",
                                  fc="#00000099", ec="none"))

            # ROI automatiche
            n_vis = 0
            for roi in _auto[0]:
                rc = roi["center_rc"]; rpx = roi["radius_px"]
                cnr, _, _ = _live_cnr(rc, rpx)
                if cnr >= _ctp515.CNR_THRESHOLD: n_vis += 1
                col = "#00ff00" if cnr >= _ctp515.CNR_THRESHOLD else "#ff4444"
                ax_img.add_patch(MplCircle((rc[1], rc[0]), rpx,
                    color=col, fill=False, lw=1.5))
                ax_img.text(rc[1], rc[0]-rpx-3, roi["name"],
                    color=col, fontsize=5.5, ha="center", va="bottom",
                    bbox=dict(boxstyle="round,pad=0.07",
                              fc="#00000099", ec="none"))

            # ROI manuali (lime tratteggiate)
            for roi in _manual_rois:
                rc = roi["center_rc"]; rpx = roi["radius_px"]
                ax_img.add_patch(MplCircle((rc[1], rc[0]), rpx,
                    color="lime", fill=False, lw=2.0, ls="--"))
                ax_img.text(rc[1], rc[0]-rpx-3, roi["name"],
                    color="lime", fontsize=6.5, ha="center", va="bottom",
                    fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.1",
                              fc="#00000099", ec="none"))

            ax_img.axis("off"); ax_img.set_facecolor("#111827")
            ax_img.set_title(
                f"CTP515  rot={_rot_deg[0]:+.1f}°  "
                f"Vis={n_vis}/{len(_auto[0])}  +{len(_manual_rois)} man  "
                f"| WL={int(wl)} WW={int(ww)}",
                fontsize=8, color="white")

            # Pannello CNR
            ax_plot.clear()
            all_r = list(_auto[0]) + [
                {"center_rc": r["center_rc"], "radius_px": r["radius_px"],
                 "name": r["name"], "contrast": 0.0}
                for r in _manual_rois]
            if all_r:
                nms  = [r["name"] for r in all_r]
                cnrs = [_live_cnr(r["center_rc"], r["radius_px"])[0]
                        for r in all_r]
                cols = []
                for r, c in zip(all_r, cnrs):
                    if r["contrast"] == 0.0:
                        cols.append("lime" if c >= _ctp515.CNR_THRESHOLD
                                    else "#ffcc00")
                    else:
                        cols.append("#00cc44" if c >= _ctp515.CNR_THRESHOLD
                                    else "#ff4444")
                ax_plot.barh(nms, cnrs, color=cols,
                             edgecolor="#333", lw=0.4)
                ax_plot.axvline(_ctp515.CNR_THRESHOLD, color="orange",
                                lw=1.5, ls="--",
                                label=f"Soglia={_ctp515.CNR_THRESHOLD}")
                ax_plot.set_xlabel("CNR", fontsize=8)
                ax_plot.set_title("CNR (BG cerchio corrente)", fontsize=8)
                ax_plot.legend(fontsize=7)
                ax_plot.grid(axis="x", alpha=0.3)
                ax_plot.tick_params(labelsize=6)
            else:
                ax_plot.text(0.5, 0.5, "Nessuna ROI", ha="center",
                             va="center", transform=ax_plot.transAxes,
                             fontsize=10, color="gray")
            ax_plot.set_facecolor("#111827")
            ax_plot.tick_params(colors="white")
            ax_plot.xaxis.label.set_color("white")
            ax_plot.title.set_color("white")
            fig.tight_layout(pad=0.3); canvas.draw_idle()
            lbl_n.config(
                text=f"Auto:{len(_auto[0])} | Man:{len(_manual_rois)}")

        # ── Hit-test ──────────────────────────────────────────────────────────
        def _hit(xd, yd):
            # Priorità: ROI manuali > automatiche > cerchio BG
            for i, roi in enumerate(reversed(_manual_rois)):
                idx = len(_manual_rois)-1-i
                rc = roi["center_rc"]; rpx = roi["radius_px"]
                d  = math.hypot(xd-rc[1], yd-rc[0])
                if abs(d-rpx) <= _HIT_B: return ("roi_m", idx, "b")
                if d <= rpx:             return ("roi_m", idx, "c")
            for i, roi in enumerate(_auto[0]):
                rc = roi["center_rc"]; rpx = roi["radius_px"]
                d  = math.hypot(xd-rc[1], yd-rc[0])
                if abs(d-rpx) <= _HIT_B: return ("roi_a", i, "b")
                if d <= rpx:             return ("roi_a", i, "c")
            # Cerchio BG: bordo → resize, interno → move
            bcy, bcx = _bg_center[0]
            d_bg = math.hypot(xd-bcx, yd-bcy)
            r_px = _bg_r_mid[0] / ps
            if abs(d_bg - r_px) <= _HIT_B*1.5: return ("bg", None, "b")
            if d_bg <= r_px:                    return ("bg", None, "c")
            return None

        def _on_press(event):
            if event.inaxes is not ax_img or event.xdata is None: return
            xd, yd = event.xdata, event.ydata
            h = _hit(xd, yd)
            if event.button == 3:
                if h and h[0] == "roi_m":
                    _manual_rois.pop(h[1]); _redraw()
                return
            if h:
                _drag_info[0] = h
            else:
                # Nuova ROI manuale
                r_def = max(3, int(5./ps))
                _manual_rois.append({
                    "center_rc": (int(round(yd)), int(round(xd))),
                    "radius_px": r_def,
                    "name"     : f"M_{_roi_cnt[0]}"})
                _roi_cnt[0] += 1; _redraw()

        def _on_motion(event):
            if _drag_info[0] is None or event.xdata is None: return
            xd, yd = event.xdata, event.ydata
            src, idx, dtype = _drag_info[0]
            if src == "roi_m":
                roi = _manual_rois[idx]
            elif src == "roi_a":
                roi = _auto[0][idx]
            elif src == "bg":
                bcy, bcx = _bg_center[0]
                if dtype == "c":
                    # Sposta centro BG
                    _bg_center[0] = [int(round(yd)), int(round(xd))]
                else:
                    # Ridimensiona raggio BG
                    r_new = math.hypot(xd-bcx, yd-bcy) * ps
                    r_new = max(4., min(73., r_new))
                    _bg_r_mid[0] = round(r_new, 1)
                    bg_r_var.set(round(r_new, 1))
                _redraw(); return
            else:
                return
            if dtype == "c":
                roi["center_rc"] = (int(round(yd)), int(round(xd)))
            else:
                rc = roi["center_rc"]
                roi["radius_px"] = max(2,
                    int(math.hypot(xd-rc[1], yd-rc[0])))
            _redraw()

        def _on_release(event): _drag_info[0] = None

        def _on_scroll(event):
            if event.inaxes is not ax_img or event.xdata is None: return
            f = 1.25 if event.button == "up" else (1/1.25)
            nz = max(1., min(6., _zoom_info[0]*f))
            _zoom_info[0] = nz; _zoom_info[1] = (event.xdata, event.ydata)
            zom_var.set(round(nz, 1)); _redraw()

        canvas.mpl_connect("button_press_event",   _on_press)
        canvas.mpl_connect("motion_notify_event",  _on_motion)
        canvas.mpl_connect("button_release_event", _on_release)
        canvas.mpl_connect("scroll_event",         _on_scroll)

        def _confirm():
            # Costruisce lista combinata auto+manuali
            combined = [{"center_rc": r["center_rc"],
                         "radius_px": r["radius_px"],
                         "name"     : r["name"]}
                        for r in _auto[0]]
            combined += [{"center_rc": r["center_rc"],
                          "radius_px": r["radius_px"],
                          "name"     : r["name"]}
                         for r in _manual_rois]
            # Prova prima la firma estesa (ctp515 aggiornato)
            try:
                r = _ctp515.analyze_ctp515_manual(
                    arr, ps, combined, res_auto.phantom_center_rc,
                    bg_inner_mm = _bg_r_mid[0] - _bg_half_w,
                    bg_outer_mm = _bg_r_mid[0] + _bg_half_w)
            except TypeError:
                # Fallback alla firma originale (ctp515 non aggiornato)
                r = _ctp515.analyze_ctp515_manual(
                    arr, ps, combined, res_auto.phantom_center_rc)
            if callable(self.on_confirm): self.on_confirm(r)

        def _use_auto():
            if callable(self.on_confirm): self.on_confirm(res_auto)

        _redraw()


# ==============================================================================
# ENTRY POINT
# ==============================================================================

def run_analysis_notebook(root: tk.Tk, selected: dict, output_dir: str,
                          meta_info: dict | None = None,
                          phantom_model: str = "catphan700",
                          theme=None) -> tuple:
    """
    Apre il notebook di analisi e attende la chiusura.
    meta_info: dict raccolto prima (tipo controllo, presidio, operatori…)
               — se passato, non viene richiesto di nuovo al momento del report.
    phantom_model: "catphan700" (default, 4 tab) | "catphan600" (5 tab).
    theme: oggetto Theme per applicare colori light/dark.
    Ritorna (results, images).
    """
    nb = AnalysisNotebook(root, selected, output_dir,
                          meta_info=meta_info,
                          phantom_model=phantom_model)

    # Applica tema alla finestra Toplevel del notebook
    if theme is not None:
        try:
            from theme import apply_theme
            apply_theme(nb.win, theme)
        except Exception:
            pass

    root.wait_window(nb.win)
    return nb.results, nb.images
