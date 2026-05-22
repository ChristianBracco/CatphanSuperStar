"""
integrated_notebook.py
----------------------
Notebook integrato Catphan QC Analyzer

Interfaccia completa in una singola finestra:
- Toolbar: selezione cartelle + modello + toggle tema
- Caricamento DICOM
- Selezione slice
- Analisi moduli (tab)
- Report + DB

Supporta toggle Light/Dark theme.
"""

import os
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path


class IntegratedNotebook:
    """Notebook integrato con tutto il workflow e supporto temi."""

    def __init__(self, root, config, save_config_fn, theme=None):
        self.root = root
        self.config = config
        self.save_config = save_config_fn

        # Theme
        if theme is None:
            from theme import Theme
            theme = Theme.current()
        self.theme = theme
        self.theme.on_change(self._on_theme_change)

        self.input_dir = config.get("last_input_dir", "")
        self.output_dir = config.get("last_output_dir", "")
        self.phantom_model = config.get("last_phantom_model", "Catphan 700")

        self.slices = None
        self.selected = None
        self.meta_info = None
        self.pipeline = None

        self._build_ui()
        self._apply_theme()

    # ── Theme ─────────────────────────────────────────────────────────────────

    def _on_theme_change(self, theme):
        """Callback quando il tema cambia."""
        self._apply_theme()

    def _apply_theme(self):
        """Applica il tema corrente a tutta l'interfaccia."""
        c = self.theme.colors

        # Root
        self.root.configure(bg=c.bg)

        # Toolbar
        self._frm_toolbar.configure(bg=c.bg_toolbar)
        for w in self._frm_toolbar.winfo_children():
            cls = w.winfo_class()
            if cls == "Label":
                # Input/output labels con sfondo bianco → bg_input
                current_bg = str(w.cget("bg"))
                if current_bg in ("white", "#ffffff", c.bg_input):
                    w.configure(bg=c.bg_input, fg=c.fg)
                else:
                    w.configure(bg=c.bg_toolbar, fg=c.fg_toolbar)
            elif cls == "Button":
                current_bg = str(w.cget("bg"))
                if current_bg in ("#16a34a",):
                    pass  # mantieni accent
                else:
                    w.configure(bg=c.bg_secondary, fg=c.fg)
            elif cls == "Menubutton":
                w.configure(bg=c.bg_input, fg=c.fg)

        # Toggle button
        if hasattr(self, '_btn_theme'):
            icon = "☀️" if self.theme.is_dark else "🌙"
            self._btn_theme.configure(text=icon, bg=c.bg_toolbar, fg=c.fg_toolbar)

        # Main frame
        self.frm_main.configure(bg=c.bg)

        # Welcome frame (se visibile)
        if hasattr(self, 'frm_welcome') and self.frm_welcome.winfo_exists():
            self.frm_welcome.configure(bg=c.bg_surface)
            for w in self.frm_welcome.winfo_children():
                if w.winfo_class() == "Label":
                    w.configure(bg=c.bg_surface, fg=c.fg)

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        """Costruisce l'interfaccia completa."""
        c = self.theme.colors

        # ═══════════════════════════════════════════════════════════════
        # TOOLBAR SUPERIORE
        # ═══════════════════════════════════════════════════════════════

        self._frm_toolbar = tk.Frame(self.root, bg=c.bg_toolbar, padx=15, pady=12)
        self._frm_toolbar.pack(fill=tk.X)

        tk.Label(self._frm_toolbar, text="Catphan QC Analyzer",
                 bg=c.bg_toolbar, fg=c.fg_toolbar,
                 font=("Segoe UI", 14, "bold")).pack(side=tk.LEFT, padx=(0, 30))

        # Input dir
        tk.Label(self._frm_toolbar, text="Input:", bg=c.bg_toolbar, fg=c.fg_toolbar,
                 font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 5))
        self.lbl_input = tk.Label(self._frm_toolbar,
                                  text=self._short_path(self.input_dir) or "Nessuna",
                                  bg=c.bg_input, fg=c.fg, anchor="w", width=30,
                                  relief="sunken")
        self.lbl_input.pack(side=tk.LEFT, padx=(0, 5))
        tk.Button(self._frm_toolbar, text="📁", width=3,
                  command=self._select_input).pack(side=tk.LEFT, padx=(0, 15))

        # Output dir
        tk.Label(self._frm_toolbar, text="Output:", bg=c.bg_toolbar, fg=c.fg_toolbar,
                 font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 5))
        self.lbl_output = tk.Label(self._frm_toolbar,
                                   text=self._short_path(self.output_dir) or "Nessuna",
                                   bg=c.bg_input, fg=c.fg, anchor="w", width=30,
                                   relief="sunken")
        self.lbl_output.pack(side=tk.LEFT, padx=(0, 5))
        tk.Button(self._frm_toolbar, text="💾", width=3,
                  command=self._select_output).pack(side=tk.LEFT, padx=(0, 15))

        # Modello
        tk.Label(self._frm_toolbar, text="Modello:", bg=c.bg_toolbar, fg=c.fg_toolbar,
                 font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(0, 5))
        self.model_var = tk.StringVar(value=self.phantom_model)
        om = tk.OptionMenu(self._frm_toolbar, self.model_var,
                           "Catphan 700", "Catphan 600")
        om.config(bg=c.bg_input, fg=c.fg, width=12)
        om.pack(side=tk.LEFT, padx=(0, 15))

        # Pulsante Carica DICOM
        self.btn_load = tk.Button(self._frm_toolbar, text="▶ Carica DICOM",
                                  bg=c.accent, fg="white",
                                  font=("Segoe UI", 10, "bold"),
                                  command=self._load_dicom, cursor="hand2")
        self.btn_load.pack(side=tk.LEFT, padx=10)

        # ── Toggle tema (a destra) ────────────────────────────────────────────
        icon = "☀️" if self.theme.is_dark else "🌙"
        self._btn_theme = tk.Button(
            self._frm_toolbar, text=icon,
            bg=c.bg_toolbar, fg=c.fg_toolbar,
            font=("Segoe UI", 12), relief=tk.FLAT,
            cursor="hand2", bd=0,
            command=self._toggle_theme)
        self._btn_theme.pack(side=tk.RIGHT, padx=(10, 0))

        tk.Label(self._frm_toolbar, text="Tema:", bg=c.bg_toolbar, fg=c.fg_toolbar,
                 font=("Segoe UI", 8)).pack(side=tk.RIGHT)

        # ═══════════════════════════════════════════════════════════════
        # AREA CENTRALE
        # ═══════════════════════════════════════════════════════════════

        self.frm_main = tk.Frame(self.root, bg=c.bg)
        self.frm_main.pack(fill=tk.BOTH, expand=True)

        # Messaggio iniziale
        self.frm_welcome = tk.Frame(self.frm_main, bg=c.bg_surface)
        self.frm_welcome.pack(fill=tk.BOTH, expand=True)

        tk.Label(self.frm_welcome, text="👋 Benvenuto in Catphan QC Analyzer",
                 bg=c.bg_surface, font=("Segoe UI", 16, "bold"),
                 fg=c.fg).pack(pady=(100, 20))

        tk.Label(self.frm_welcome,
                 text="1. Seleziona le cartelle input e output\n"
                      "2. Scegli il modello Catphan (700/600)\n"
                      "3. Clicca 'Carica DICOM' per iniziare",
                 bg=c.bg_surface, font=("Segoe UI", 11),
                 fg=c.fg_dim, justify=tk.LEFT).pack()

    def _toggle_theme(self):
        """Toggle dark ↔ light."""
        self.theme.toggle()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _short_path(self, path):
        """Abbrevia path per la label."""
        if not path:
            return ""
        p = Path(path)
        if len(str(p)) > 40:
            return f"...{os.sep}{p.parts[-2]}{os.sep}{p.name}"
        return str(p)

    def _select_input(self):
        d = filedialog.askdirectory(title="Cartella Serie CT", parent=self.root,
                                   initialdir=self.input_dir or None)
        if d:
            self.input_dir = d
            self.lbl_input.config(text=self._short_path(d))
            self.config["last_input_dir"] = d
            self.save_config(self.config)

    def _select_output(self):
        d = filedialog.askdirectory(title="Cartella Output", parent=self.root,
                                   initialdir=self.output_dir or None)
        if d:
            self.output_dir = d
            self.lbl_output.config(text=self._short_path(d))
            self.config["last_output_dir"] = d
            self.save_config(self.config)

    # ── Workflow ──────────────────────────────────────────────────────────────

    def _load_dicom(self):
        """Carica serie DICOM e mostra form info controllo."""
        if not self.input_dir:
            messagebox.showwarning("Attenzione", "Seleziona la cartella input",
                                   parent=self.root)
            return
        if not self.output_dir:
            messagebox.showwarning("Attenzione", "Seleziona la cartella output",
                                   parent=self.root)
            return

        self.phantom_model = self.model_var.get()
        self.config["last_phantom_model"] = self.phantom_model
        self.save_config(self.config)

        try:
            from shared.dicom_loader import load_dicom_series

            print(f"\n[LOAD] Caricamento DICOM da: {self.input_dir}")
            print(f"[LOAD] Phantom selezionato: {self.phantom_model}")

            self.slices = load_dicom_series(self.input_dir)

            if len(self.slices) < 4:
                messagebox.showerror("Errore",
                                     f"Solo {len(self.slices)} slice valide.\n"
                                     "Necessarie almeno 4 slice.",
                                     parent=self.root)
                return

            print(f"[LOAD] ✓ Caricate {len(self.slices)} slice")

            if self.phantom_model == "Catphan 600":
                print("[PIPELINE] Inizializzazione pipeline Catphan 600...")
                from catphan600.pipeline600 import Pipeline600
                self.pipeline = Pipeline600(self.slices)
            else:
                print("[PIPELINE] Inizializzazione pipeline Catphan 700...")
                from catphan700.pipeline700 import Pipeline700
                self.pipeline = Pipeline700(self.slices)

            self.pipeline.slices = self.slices
            print(f"[PIPELINE] ✓ Pipeline {self.phantom_model} pronta")

            self.frm_welcome.pack_forget()
            self._show_info_form()

        except Exception as e:
            messagebox.showerror("Errore",
                                 f"Errore caricamento DICOM:\n{e}",
                                 parent=self.root)
            import traceback
            traceback.print_exc()

    def _show_info_form(self):
        """Mostra form integrato per raccogliere info controllo."""
        from datetime import datetime
        c = self.theme.colors

        frm_info = tk.Frame(self.frm_main, bg=c.bg_surface, padx=40, pady=40)
        frm_info.pack(fill=tk.BOTH, expand=True)

        tk.Label(frm_info, text="📋 Informazioni Controllo QC",
                 bg=c.bg_surface, font=("Segoe UI", 16, "bold"),
                 fg=c.fg).pack(pady=(0, 30))

        frm_fields = tk.Frame(frm_info, bg=c.bg_surface)
        frm_fields.pack()

        # Data
        row = 0
        tk.Label(frm_fields, text="Data:", bg=c.bg_surface, fg=c.fg,
                 font=("Segoe UI", 10)).grid(row=row, column=0, sticky="e",
                                             padx=10, pady=8)
        entry_data = tk.Entry(frm_fields, width=30, font=("Segoe UI", 10),
                              bg=c.bg_input, fg=c.fg, insertbackground=c.fg)
        entry_data.insert(0, datetime.now().strftime("%Y-%m-%d"))
        entry_data.grid(row=row, column=1, sticky="w", pady=8)

        # Tipo controllo
        row += 1
        tk.Label(frm_fields, text="Tipo controllo:", bg=c.bg_surface, fg=c.fg,
                 font=("Segoe UI", 10)).grid(row=row, column=0, sticky="e",
                                             padx=10, pady=8)
        var_tipo = tk.StringVar(value="Costanza")
        frm_tipo = tk.Frame(frm_fields, bg=c.bg_surface)
        frm_tipo.grid(row=row, column=1, sticky="w", pady=8)
        tk.Radiobutton(frm_tipo, text="Costanza", variable=var_tipo,
                       value="Costanza", bg=c.bg_surface, fg=c.fg,
                       selectcolor=c.bg_secondary,
                       font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=5)
        tk.Radiobutton(frm_tipo, text="Annuale (stato)", variable=var_tipo,
                       value="Annuale (stato)", bg=c.bg_surface, fg=c.fg,
                       selectcolor=c.bg_secondary,
                       font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=5)

        # Presidio
        row += 1
        tk.Label(frm_fields, text="Presidio:", bg=c.bg_surface, fg=c.fg,
                 font=("Segoe UI", 10)).grid(row=row, column=0, sticky="e",
                                             padx=10, pady=8)
        entry_presidio = tk.Entry(frm_fields, width=30, font=("Segoe UI", 10),
                                  bg=c.bg_input, fg=c.fg, insertbackground=c.fg)
        entry_presidio.grid(row=row, column=1, sticky="w", pady=8)

        # Sala
        row += 1
        tk.Label(frm_fields, text="Sala:", bg=c.bg_surface, fg=c.fg,
                 font=("Segoe UI", 10)).grid(row=row, column=0, sticky="e",
                                             padx=10, pady=8)
        entry_sala = tk.Entry(frm_fields, width=30, font=("Segoe UI", 10),
                              bg=c.bg_input, fg=c.fg, insertbackground=c.fg)
        entry_sala.grid(row=row, column=1, sticky="w", pady=8)

        # Operatori
        row += 1
        tk.Label(frm_fields, text="Operatori:", bg=c.bg_surface, fg=c.fg,
                 font=("Segoe UI", 10)).grid(row=row, column=0, sticky="e",
                                             padx=10, pady=8)
        entry_operatori = tk.Entry(frm_fields, width=30, font=("Segoe UI", 10),
                                   bg=c.bg_input, fg=c.fg, insertbackground=c.fg)
        entry_operatori.grid(row=row, column=1, sticky="w", pady=8)

        # Note
        row += 1
        tk.Label(frm_fields, text="Note (opzionale):", bg=c.bg_surface, fg=c.fg,
                 font=("Segoe UI", 10)).grid(row=row, column=0, sticky="ne",
                                             padx=10, pady=8)
        txt_note = tk.Text(frm_fields, width=30, height=3, font=("Segoe UI", 9),
                           bg=c.bg_input, fg=c.fg, insertbackground=c.fg)
        txt_note.grid(row=row, column=1, sticky="w", pady=8)

        def _conferma_info():
            self.meta_info = {
                "data_controllo": entry_data.get(),
                "tipo_controllo": var_tipo.get(),
                "presidio": entry_presidio.get(),
                "sala": entry_sala.get(),
                "operatori": entry_operatori.get(),
                "note": txt_note.get("1.0", tk.END).strip() or None,
                "phantom_model": self.phantom_model,
                "input_dir": self.input_dir,
            }
            frm_info.pack_forget()
            self._show_slice_selector()

        tk.Button(frm_info, text="▶ Continua con Selezione Slice",
                  bg=c.accent, fg="white",
                  font=("Segoe UI", 11, "bold"),
                  command=_conferma_info,
                  cursor="hand2", padx=20, pady=10).pack(pady=(30, 0))

    def _show_slice_selector(self):
        """Mostra interfaccia selezione slice."""
        self.root.after(100, self._do_slice_selection)

    def _do_slice_selection(self):
        """Esegue effettivamente la selezione slice."""
        try:
            if self.phantom_model == "Catphan 600":
                print("[SLICE] Pre-assegnazione automatica Catphan 600...")
                assigned = self.pipeline.assign_slices_automatic(reference_idx=0)
                pre_selected = {
                    "ctp404": assigned.get("ctp404"),
                    "ctp591": assigned.get("ctp591"),
                    "ctp528": assigned.get("ctp528"),
                    "ctp515": assigned.get("ctp515"),
                    "ctp486": assigned.get("ctp486"),
                }
                print(f"[SLICE] ✓ Pre-assegnate "
                      f"{len([s for s in pre_selected.values() if s])} slice")

                from catphan700_custom import select_slices_interactively
                self.selected = select_slices_interactively(
                    self.slices,
                    phantom_model=self.phantom_model,
                    parent_root=self.root,
                    pre_selected=pre_selected
                )
            else:
                print("[SLICE] Selezione slice Catphan 700...")
                from catphan700_custom import select_slices_interactively
                self.selected = select_slices_interactively(self.slices)

                self.pipeline.slice_ctp682 = self.selected.get("ctp682")
                self.pipeline.slice_ctp714 = self.selected.get("ctp714")
                self.pipeline.slice_ctp515 = self.selected.get("ctp515")
                self.pipeline.slice_ctp712 = self.selected.get("ctp712")

            self._show_analysis_notebook()

        except Exception as e:
            messagebox.showerror("Errore", f"Errore selezione slice:\n{e}",
                                 parent=self.root)
            import traceback
            traceback.print_exc()

    def _show_analysis_notebook(self):
        """Mostra il notebook con i tab di analisi."""
        frm_nb = tk.Frame(self.frm_main)
        frm_nb.pack(fill=tk.BOTH, expand=True)

        try:
            from analysis_notebook import run_analysis_notebook

            results, images = run_analysis_notebook(
                self.root, self.selected, self.output_dir,
                meta_info=self.meta_info,
                phantom_model=self.phantom_model,
                theme=self.theme)

            self._generate_report(results, images)
            self._save_to_database(results)

            messagebox.showinfo("Completato",
                                f"Analisi completata!\n\n"
                                f"Risultati in: {self.output_dir}",
                                parent=self.root)

        except Exception as e:
            messagebox.showerror("Errore", f"Errore analisi:\n{e}",
                                 parent=self.root)
            import traceback
            traceback.print_exc()

    def _generate_report(self, results, images):
        """Genera report HTML."""
        try:
            if self.phantom_model == "Catphan 600":
                print("[REPORT] Generazione report Catphan 600...")
                from catphan600.modules import ctp404, ctp591, ctp528, ctp486
                from catphan700.modules import ctp515 as _ctp515

                r404 = results.get("ctp404", ctp404.Ctp404Results())
                r591 = results.get("ctp591", ctp591.Ctp591Results())
                r528 = results.get("ctp528", ctp528.Ctp528Results())
                r515 = results.get("ctp515", _ctp515.Ctp515Results())
                r486 = results.get("ctp486", ctp486.Ctp486Results())

                from catphan700_custom import generate_html_report
                html_path = generate_html_report(
                    self.selected,
                    r404, r528, r515, r486, images,
                    self.input_dir, self.output_dir,
                    meta_info=self.meta_info,
                    r591=r591,
                    phantom_model="catphan600",
                    psf_img_path="")
            else:
                print("[REPORT] Generazione report Catphan 700...")
                from catphan700.modules import ctp682, ctp714, ctp515, ctp712

                r682 = results.get("ctp682", ctp682.Ctp682Results())
                r714 = results.get("ctp714", ctp714.Ctp714Results())
                r515 = results.get("ctp515", ctp515.Ctp515Results())
                r712 = results.get("ctp712", ctp712.Ctp712Results())

                from catphan700_custom import generate_html_report
                html_path = generate_html_report(
                    self.selected, r682, r714, r515, r712, images,
                    self.input_dir, self.output_dir,
                    meta_info=self.meta_info,
                    psf_img_path=getattr(r682, "psf_img_path", ""))

            print(f"[REPORT] ✓ HTML: {html_path}")

        except Exception as e:
            print(f"[REPORT] ⚠ Errore: {e}")
            import traceback
            traceback.print_exc()

    def _save_to_database(self, results):
        """Salva risultati nel database."""
        try:
            print("[DB] Tentativo salvataggio...")
            from db_client import save_to_database
            controllo_id = save_to_database(self.meta_info, results, self.selected)
            if controllo_id:
                print(f"[DB] ✓ Salvato con successo (ID={controllo_id})")
            else:
                print(f"[DB] ⚠ Salvataggio restituito None")
        except ImportError as e:
            print(f"[DB] ✗ ERRORE IMPORT db_client: {e}")
        except Exception as e:
            print(f"[DB] ✗ ERRORE salvataggio: {e}")
            import traceback
            traceback.print_exc()
