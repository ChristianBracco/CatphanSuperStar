"""
shared/db_manager.py
--------------------
Database SQLite locale per storicizzare i controlli QC Catphan.

Tabelle:
  - apparecchiature: anagrafica TC
  - controlli: sessioni QC
  - misure_sensitometria: HU per inserto
  - misure_uniformita: UI, noise, mean CT
  - misure_risoluzione: MTF, lp/cm visibili
  - misure_low_contrast: n_visible, d50
  - misure_spessore: nominale vs misurato
  - misure_psf: MTF50/10 da PSF

Uso:
    from shared.db_manager import QCDatabase
    db = QCDatabase()  # crea/apre catphan_qc.db
    db.save_controllo(...)
"""

import os
import sqlite3
import json
from datetime import datetime
from pathlib import Path
from typing import Optional


# Path di default: nella cartella del progetto
_DEFAULT_DB_PATH = str(Path(__file__).parent.parent / "catphan_qc.db")


class QCDatabase:
    def __init__(self, db_path: str = None):
        self.db_path = db_path or _DEFAULT_DB_PATH
        self._conn = None
        self.init_schema()

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        return self._conn

    def init_schema(self):
        """Crea le tabelle se non esistono."""
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS apparecchiature (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            serial_number TEXT NOT NULL DEFAULT '',
            manufacturer TEXT NOT NULL DEFAULT '',
            model_name TEXT NOT NULL DEFAULT '',
            institution_name TEXT NOT NULL DEFAULT '',
            station_name TEXT NOT NULL DEFAULT '',
            presidio TEXT NOT NULL DEFAULT '',
            sala TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS controlli (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            apparecchiatura_id INTEGER NOT NULL,
            data_acquisizione TEXT NOT NULL DEFAULT '',
            data_controllo TEXT NOT NULL DEFAULT '',
            tipo_controllo TEXT NOT NULL DEFAULT 'Costanza',
            operatori TEXT NOT NULL DEFAULT '',
            phantom_model TEXT NOT NULL DEFAULT '',
            series_description TEXT NOT NULL DEFAULT '',
            kvp REAL DEFAULT 0,
            ma REAL DEFAULT 0,
            protocol TEXT NOT NULL DEFAULT '',
            kernel TEXT NOT NULL DEFAULT '',
            slice_thickness_mm REAL DEFAULT 0,
            pixel_spacing_mm REAL DEFAULT 0,
            esito_globale INTEGER DEFAULT 1,
            note TEXT NOT NULL DEFAULT '',
            is_baseline INTEGER DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (apparecchiatura_id) REFERENCES apparecchiature(id)
        );

        CREATE TABLE IF NOT EXISTS misure_sensitometria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            controllo_id INTEGER NOT NULL,
            insert_name TEXT NOT NULL,
            nominal_hu REAL,
            measured_hu REAL,
            delta_hu REAL,
            tolerance_hu REAL DEFAULT 40,
            passed INTEGER DEFAULT 1,
            std_hu REAL DEFAULT 0,
            FOREIGN KEY (controllo_id) REFERENCES controlli(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS misure_uniformita (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            controllo_id INTEGER NOT NULL UNIQUE,
            roi_center_mean REAL DEFAULT 0,
            roi_center_std REAL DEFAULT 0,
            roi_top_mean REAL DEFAULT 0,
            roi_bottom_mean REAL DEFAULT 0,
            roi_left_mean REAL DEFAULT 0,
            roi_right_mean REAL DEFAULT 0,
            uniformity_index REAL DEFAULT 0,
            integral_non_uniformity REAL DEFAULT 0,
            noise_mean REAL DEFAULT 0,
            noise_passed INTEGER DEFAULT 1,
            mean_ct_center REAL DEFAULT 0,
            mean_ct_passed INTEGER DEFAULT 1,
            passed INTEGER DEFAULT 1,
            FOREIGN KEY (controllo_id) REFERENCES controlli(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS misure_risoluzione (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            controllo_id INTEGER NOT NULL UNIQUE,
            max_visible_lp_cm REAL DEFAULT 0,
            best_freq_lp_cm REAL DEFAULT 0,
            mtf_50 REAL DEFAULT 0,
            mtf_10 REAL DEFAULT 0,
            recon_filter TEXT NOT NULL DEFAULT '',
            passed INTEGER DEFAULT 1,
            FOREIGN KEY (controllo_id) REFERENCES controlli(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS misure_low_contrast (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            controllo_id INTEGER NOT NULL UNIQUE,
            n_visible INTEGER DEFAULT 0,
            n_total INTEGER DEFAULT 0,
            d50_mm REAL,
            cd_constant REAL,
            passed INTEGER DEFAULT 1,
            FOREIGN KEY (controllo_id) REFERENCES controlli(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS misure_spessore (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            controllo_id INTEGER NOT NULL,
            nominal_mm REAL DEFAULT 0,
            measured_mm REAL DEFAULT 0,
            ramp1_mm REAL DEFAULT 0,
            ramp2_mm REAL DEFAULT 0,
            delta_mm REAL DEFAULT 0,
            tolerance_mm REAL DEFAULT 1,
            passed INTEGER DEFAULT 1,
            method TEXT NOT NULL DEFAULT 'bead',
            FOREIGN KEY (controllo_id) REFERENCES controlli(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS misure_psf (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            controllo_id INTEGER NOT NULL UNIQUE,
            mtf50_lpmm REAL DEFAULT 0,
            mtf10_lpmm REAL DEFAULT 0,
            mtf02_lpmm REAL DEFAULT 0,
            passed INTEGER DEFAULT 1,
            FOREIGN KEY (controllo_id) REFERENCES controlli(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_controlli_app ON controlli(apparecchiatura_id);
        CREATE INDEX IF NOT EXISTS idx_controlli_data ON controlli(data_acquisizione);
        CREATE INDEX IF NOT EXISTS idx_sens_ctrl ON misure_sensitometria(controllo_id);
        CREATE INDEX IF NOT EXISTS idx_spessore_ctrl ON misure_spessore(controllo_id);
        """)
        self.conn.commit()

    # ══════════════════════════════════════════════════════════════════════
    # APPARECCHIATURE
    # ══════════════════════════════════════════════════════════════════════

    def get_or_create_apparecchiatura(self, serial_number: str, manufacturer: str,
                                       model_name: str, institution_name: str,
                                       station_name: str, presidio: str = "",
                                       sala: str = "") -> int:
        """Trova o crea apparecchiatura. Ritorna id."""
        cur = self.conn.execute(
            "SELECT id FROM apparecchiature WHERE serial_number=? AND station_name=? AND institution_name=?",
            (serial_number, station_name, institution_name)
        )
        row = cur.fetchone()
        if row:
            return row["id"]

        cur = self.conn.execute(
            """INSERT INTO apparecchiature (serial_number, manufacturer, model_name,
               institution_name, station_name, presidio, sala)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (serial_number, manufacturer, model_name, institution_name,
             station_name, presidio, sala)
        )
        self.conn.commit()
        return cur.lastrowid

    def get_apparecchiature(self) -> list:
        """Lista tutte le apparecchiature."""
        cur = self.conn.execute(
            "SELECT * FROM apparecchiature ORDER BY institution_name, station_name")
        return [dict(r) for r in cur.fetchall()]

    # ══════════════════════════════════════════════════════════════════════
    # CONTROLLI
    # ══════════════════════════════════════════════════════════════════════

    def save_controllo(self, apparecchiatura_id: int, meta_info: dict,
                       results: dict, phantom_model: str,
                       dicom_meta: dict = None) -> int:
        """
        Salva un controllo completo con tutte le misure.
        Se esiste già (stessa apparecchiatura + data_acquisizione) lo aggiorna.
        """
        dicom_meta = dicom_meta or {}
        data_acq = dicom_meta.get("study_date", "") or meta_info.get("data_controllo", "")
        data_ctrl = meta_info.get("data_controllo", "")
        tipo = meta_info.get("tipo_controllo", "Costanza")

        # Check duplicato
        cur = self.conn.execute(
            "SELECT id FROM controlli WHERE apparecchiatura_id=? AND data_acquisizione=?",
            (apparecchiatura_id, data_acq)
        )
        existing = cur.fetchone()

        if existing:
            controllo_id = existing["id"]
            self.conn.execute(
                """UPDATE controlli SET data_controllo=?, tipo_controllo=?, operatori=?,
                   phantom_model=?, series_description=?, kvp=?, ma=?, protocol=?,
                   kernel=?, slice_thickness_mm=?, pixel_spacing_mm=?, note=?,
                   esito_globale=?
                   WHERE id=?""",
                (data_ctrl, tipo, meta_info.get("operatori", ""),
                 phantom_model, dicom_meta.get("series_description", ""),
                 dicom_meta.get("kvp", 0), dicom_meta.get("ma", 0),
                 dicom_meta.get("protocol", ""), dicom_meta.get("kernel", ""),
                 dicom_meta.get("slice_thickness_mm", 0),
                 dicom_meta.get("pixel_spacing_mm", 0),
                 meta_info.get("note", ""), 1, controllo_id)
            )
            # Pulisci misure precedenti
            for tbl in ("misure_sensitometria", "misure_uniformita", "misure_risoluzione",
                        "misure_low_contrast", "misure_spessore", "misure_psf"):
                self.conn.execute(f"DELETE FROM {tbl} WHERE controllo_id=?", (controllo_id,))
        else:
            cur = self.conn.execute(
                """INSERT INTO controlli (apparecchiatura_id, data_acquisizione, data_controllo,
                   tipo_controllo, operatori, phantom_model, series_description, kvp, ma,
                   protocol, kernel, slice_thickness_mm, pixel_spacing_mm, note, esito_globale)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (apparecchiatura_id, data_acq, data_ctrl, tipo,
                 meta_info.get("operatori", ""), phantom_model,
                 dicom_meta.get("series_description", ""),
                 dicom_meta.get("kvp", 0), dicom_meta.get("ma", 0),
                 dicom_meta.get("protocol", ""), dicom_meta.get("kernel", ""),
                 dicom_meta.get("slice_thickness_mm", 0),
                 dicom_meta.get("pixel_spacing_mm", 0),
                 meta_info.get("note", ""), 1)
            )
            controllo_id = cur.lastrowid

        # Auto-baseline per Accettazione
        if tipo.lower() == "accettazione":
            base_exists = self.conn.execute(
                "SELECT id FROM controlli WHERE apparecchiatura_id=? AND is_baseline=1",
                (apparecchiatura_id,)
            ).fetchone()
            if not base_exists:
                self.conn.execute(
                    "UPDATE controlli SET is_baseline=1 WHERE id=?", (controllo_id,))

        # ── Salva misure da results ──────────────────────────────────────
        self._current_dicom_meta = dicom_meta  # temp ref per _save_measures
        self._save_measures(controllo_id, results, phantom_model)
        self._current_dicom_meta = None

        # Aggiorna esito globale
        esito = self._compute_esito_globale(results)
        self.conn.execute("UPDATE controlli SET esito_globale=? WHERE id=?", (esito, controllo_id))

        self.conn.commit()
        return controllo_id

    def _save_measures(self, controllo_id: int, results: dict, phantom_model: str):
        """Salva le misure per ogni modulo analizzato."""
        import dataclasses

        def _to_dict(obj):
            if dataclasses.is_dataclass(obj):
                return dataclasses.asdict(obj)
            if isinstance(obj, dict):
                return obj
            return {}

        # Sensitometria (ctp682 / ctp404)
        sens_key = "ctp682" if "ctp682" in results else "ctp404" if "ctp404" in results else None
        if sens_key and results.get(sens_key):
            r = _to_dict(results[sens_key])
            inserts = r.get("inserts", [])
            for ins in inserts:
                if isinstance(ins, dict):
                    self.conn.execute(
                        """INSERT INTO misure_sensitometria
                           (controllo_id, insert_name, nominal_hu, measured_hu, delta_hu, tolerance_hu, passed, std_hu)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (controllo_id, ins.get("name", ""),
                         ins.get("nominal_hu"), ins.get("mean_val"),
                         ins.get("delta_hu"), ins.get("hu_tolerance", 40),
                         1 if ins.get("passed") else 0, ins.get("std_val", 0))
                    )
            # Spessore da sensitometria
            meas_th = r.get("meas_thickness_mm", 0)
            if meas_th and meas_th > 0:
                # Nominale: usa dicom_meta se disponibile, altrimenti cerca nel dict
                _nom_th = 0
                if hasattr(self, '_current_dicom_meta') and self._current_dicom_meta:
                    _nom_th = self._current_dicom_meta.get("slice_thickness_mm", 0)
                if not _nom_th:
                    _nom_th = r.get("slice_thickness_mm", 0) or 0
                self.conn.execute(
                    """INSERT INTO misure_spessore
                       (controllo_id, nominal_mm, measured_mm, ramp1_mm, ramp2_mm, delta_mm, tolerance_mm, passed, method)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (controllo_id, _nom_th, meas_th,
                     r.get("bead_thickness_r1", 0), r.get("bead_thickness_r2", 0),
                     abs(meas_th - _nom_th), 1.0,
                     1 if r.get("thickness_passed") else 0, "bead")
                )
            # PSF
            mtf50 = r.get("psf_mtf_50", 0)
            if mtf50 and mtf50 > 0:
                self.conn.execute(
                    """INSERT INTO misure_psf (controllo_id, mtf50_lpmm, mtf10_lpmm, mtf02_lpmm, passed)
                       VALUES (?, ?, ?, ?, ?)""",
                    (controllo_id, mtf50, r.get("psf_mtf_10", 0), r.get("psf_mtf_02", 0), 1)
                )

        # Uniformità (ctp712 / ctp486)
        unif_key = "ctp712" if "ctp712" in results else "ctp486" if "ctp486" in results else None
        if unif_key and results.get(unif_key):
            r = _to_dict(results[unif_key])
            rc = r.get("roi_center", {}) or {}
            rt = r.get("roi_top", {}) or {}
            rb = r.get("roi_bottom", {}) or {}
            rl = r.get("roi_left", {}) or {}
            rr = r.get("roi_right", {}) or {}
            self.conn.execute(
                """INSERT INTO misure_uniformita
                   (controllo_id, roi_center_mean, roi_center_std, roi_top_mean,
                    roi_bottom_mean, roi_left_mean, roi_right_mean,
                    uniformity_index, integral_non_uniformity,
                    noise_mean, noise_passed, mean_ct_center, mean_ct_passed, passed)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (controllo_id,
                 rc.get("mean_val", 0), rc.get("std_val", 0),
                 rt.get("mean_val", 0), rb.get("mean_val", 0),
                 rl.get("mean_val", 0), rr.get("mean_val", 0),
                 r.get("uniformity_index", 0), r.get("integral_non_uniformity", 0),
                 r.get("noise_mean", 0), 1 if r.get("noise_passed") else 0,
                 r.get("mean_ct_center", 0), 1 if r.get("mean_ct_passed") else 0,
                 1 if r.get("passed") else 0)
            )

        # Risoluzione (ctp714 / ctp528)
        res_key = "ctp714" if "ctp714" in results else "ctp528" if "ctp528" in results else None
        if res_key and results.get(res_key):
            r = _to_dict(results[res_key])
            self.conn.execute(
                """INSERT INTO misure_risoluzione
                   (controllo_id, max_visible_lp_cm, best_freq_lp_cm, mtf_50, mtf_10, recon_filter, passed)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (controllo_id, r.get("max_visible_lp_cm", 0), r.get("best_freq_lp_cm", 0),
                 r.get("mtf_50", 0), r.get("mtf_10", 0),
                 r.get("recon_filter", ""), 1 if r.get("passed") else 0)
            )

        # Low contrast (ctp515)
        if "ctp515" in results and results.get("ctp515"):
            r = _to_dict(results["ctp515"])
            self.conn.execute(
                """INSERT INTO misure_low_contrast
                   (controllo_id, n_visible, n_total, d50_mm, cd_constant, passed)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (controllo_id, r.get("n_visible", 0), r.get("n_total", 0),
                 r.get("d50_mm"), r.get("cd_constant"),
                 1 if r.get("passed") else 0)
            )

        # CTP591 spessore (Catphan 600)
        if "ctp591" in results and results.get("ctp591"):
            r = _to_dict(results["ctp591"])
            meas = r.get("thickness_measured_mm", 0)
            if meas and meas > 0:
                self.conn.execute(
                    """INSERT INTO misure_spessore
                       (controllo_id, nominal_mm, measured_mm, ramp1_mm, ramp2_mm, delta_mm, tolerance_mm, passed, method)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (controllo_id, r.get("thickness_nominal_mm", 0), meas,
                     r.get("thickness_ramp1_mm", 0), r.get("thickness_ramp2_mm", 0),
                     abs(meas - (r.get("thickness_nominal_mm", 0) or 0)), 1.0,
                     1 if r.get("thickness_passed") else 0, "bead")
                )

    def _compute_esito_globale(self, results: dict) -> int:
        """Calcola esito globale: 1 se tutti i moduli passed, 0 altrimenti."""
        import dataclasses
        for key, res in results.items():
            if res is None:
                continue
            if dataclasses.is_dataclass(res):
                if hasattr(res, "passed") and not res.passed:
                    return 0
            elif isinstance(res, dict):
                if not res.get("passed", True):
                    return 0
        return 1

    # ══════════════════════════════════════════════════════════════════════
    # BASELINE
    # ══════════════════════════════════════════════════════════════════════

    def set_baseline(self, controllo_id: int):
        """Imposta un controllo come baseline. Rimuove flag da precedenti."""
        row = self.conn.execute(
            "SELECT apparecchiatura_id FROM controlli WHERE id=?", (controllo_id,)
        ).fetchone()
        if not row:
            raise ValueError(f"Controllo {controllo_id} non trovato")

        app_id = row["apparecchiatura_id"]
        self.conn.execute(
            "UPDATE controlli SET is_baseline=0 WHERE apparecchiatura_id=?", (app_id,))
        self.conn.execute(
            "UPDATE controlli SET is_baseline=1 WHERE id=?", (controllo_id,))
        self.conn.commit()

    def get_baseline(self, apparecchiatura_id: int) -> Optional[dict]:
        """Ritorna il controllo baseline con misure, o None."""
        row = self.conn.execute(
            "SELECT * FROM controlli WHERE apparecchiatura_id=? AND is_baseline=1",
            (apparecchiatura_id,)
        ).fetchone()
        if not row:
            return None
        return self._load_controllo_full(dict(row))

    # ══════════════════════════════════════════════════════════════════════
    # QUERY
    # ══════════════════════════════════════════════════════════════════════

    def get_controlli(self, apparecchiatura_id: int) -> list:
        """Lista controlli per apparecchiatura, ordinati per data desc."""
        cur = self.conn.execute(
            """SELECT id, data_acquisizione, data_controllo, tipo_controllo,
                      operatori, phantom_model, series_description, kvp,
                      slice_thickness_mm, kernel, esito_globale, is_baseline, created_at
               FROM controlli WHERE apparecchiatura_id=?
               ORDER BY data_acquisizione DESC""",
            (apparecchiatura_id,)
        )
        return [dict(r) for r in cur.fetchall()]

    def get_controllo_detail(self, controllo_id: int) -> Optional[dict]:
        """Dettaglio completo di un singolo controllo con tutte le misure."""
        row = self.conn.execute("SELECT * FROM controlli WHERE id=?", (controllo_id,)).fetchone()
        if not row:
            return None
        return self._load_controllo_full(dict(row))

    def _load_controllo_full(self, ctrl: dict) -> dict:
        """Carica tutte le misure associate a un controllo."""
        cid = ctrl["id"]
        ctrl["sensitometria"] = [dict(r) for r in
            self.conn.execute("SELECT * FROM misure_sensitometria WHERE controllo_id=?", (cid,)).fetchall()]
        ctrl["uniformita"] = self._fetchone_dict(
            "SELECT * FROM misure_uniformita WHERE controllo_id=?", (cid,))
        ctrl["risoluzione"] = self._fetchone_dict(
            "SELECT * FROM misure_risoluzione WHERE controllo_id=?", (cid,))
        ctrl["low_contrast"] = self._fetchone_dict(
            "SELECT * FROM misure_low_contrast WHERE controllo_id=?", (cid,))
        ctrl["spessore"] = [dict(r) for r in
            self.conn.execute("SELECT * FROM misure_spessore WHERE controllo_id=?", (cid,)).fetchall()]
        ctrl["psf"] = self._fetchone_dict(
            "SELECT * FROM misure_psf WHERE controllo_id=?", (cid,))
        return ctrl

    def _fetchone_dict(self, sql, params) -> Optional[dict]:
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    # ══════════════════════════════════════════════════════════════════════
    # TREND
    # ══════════════════════════════════════════════════════════════════════

    # Mappa parametro → (tabella, colonna)
    _TREND_MAP = {
        # Uniformità
        "uniformity_index": ("misure_uniformita", "uniformity_index"),
        "noise_mean": ("misure_uniformita", "noise_mean"),
        "mean_ct_center": ("misure_uniformita", "mean_ct_center"),
        "integral_non_uniformity": ("misure_uniformita", "integral_non_uniformity"),
        # Risoluzione
        "mtf_50": ("misure_risoluzione", "mtf_50"),
        "mtf_10": ("misure_risoluzione", "mtf_10"),
        "max_visible_lp_cm": ("misure_risoluzione", "max_visible_lp_cm"),
        # Low contrast
        "n_visible": ("misure_low_contrast", "n_visible"),
        "d50_mm": ("misure_low_contrast", "d50_mm"),
        # PSF
        "psf_mtf50": ("misure_psf", "mtf50_lpmm"),
        "psf_mtf10": ("misure_psf", "mtf10_lpmm"),
    }

    def get_trend(self, apparecchiatura_id: int, parametro: str) -> list:
        """
        Serie temporale di un parametro.
        Ritorna [{date, value, passed, is_baseline, controllo_id}].

        Per parametri HU degli inserti: parametro = "hu_<insert_name>" (es. "hu_Acrylic").
        """
        # HU inserti
        if parametro.startswith("hu_"):
            insert_name = parametro[3:]
            cur = self.conn.execute(
                """SELECT c.data_acquisizione as date, s.measured_hu as value,
                          s.passed, c.is_baseline, c.id as controllo_id
                   FROM misure_sensitometria s
                   JOIN controlli c ON s.controllo_id = c.id
                   WHERE c.apparecchiatura_id=? AND s.insert_name=?
                   ORDER BY c.data_acquisizione ASC""",
                (apparecchiatura_id, insert_name)
            )
            return [dict(r) for r in cur.fetchall()]

        # Spessore: parametro = "thickness_<nominal>" (es. "thickness_1.5")
        if parametro.startswith("thickness_"):
            try:
                nominal = float(parametro.split("_", 1)[1])
            except (ValueError, IndexError):
                return []
            cur = self.conn.execute(
                """SELECT c.data_acquisizione as date, s.measured_mm as value,
                          s.passed, c.is_baseline, c.id as controllo_id
                   FROM misure_spessore s
                   JOIN controlli c ON s.controllo_id = c.id
                   WHERE c.apparecchiatura_id=? AND abs(s.nominal_mm - ?) < 0.1
                   ORDER BY c.data_acquisizione ASC""",
                (apparecchiatura_id, nominal)
            )
            return [dict(r) for r in cur.fetchall()]

        # Parametri standard da _TREND_MAP
        if parametro not in self._TREND_MAP:
            return []

        table, column = self._TREND_MAP[parametro]
        cur = self.conn.execute(
            f"""SELECT c.data_acquisizione as date, m.{column} as value,
                       m.passed, c.is_baseline, c.id as controllo_id
                FROM {table} m
                JOIN controlli c ON m.controllo_id = c.id
                WHERE c.apparecchiatura_id=?
                ORDER BY c.data_acquisizione ASC""",
            (apparecchiatura_id,)
        )
        return [dict(r) for r in cur.fetchall()]

    def get_available_params(self, apparecchiatura_id: int) -> list:
        """Ritorna i parametri per cui esistono dati per questa apparecchiatura."""
        params = []

        # Check sensitometria
        cur = self.conn.execute(
            """SELECT DISTINCT s.insert_name FROM misure_sensitometria s
               JOIN controlli c ON s.controllo_id=c.id
               WHERE c.apparecchiatura_id=?""", (apparecchiatura_id,))
        for row in cur:
            params.append({"key": f"hu_{row['insert_name']}", "label": f"HU — {row['insert_name']}",
                           "category": "Sensitometria"})

        # Check altre tabelle
        checks = [
            ("misure_uniformita", [
                ("uniformity_index", "Uniformity Index (HU)"),
                ("noise_mean", "Noise σ (HU)"),
                ("mean_ct_center", "Mean CT# Centro (HU)"),
            ], "Uniformità"),
            ("misure_risoluzione", [
                ("mtf_50", "MTF 50%"),
                ("mtf_10", "MTF 10%"),
                ("max_visible_lp_cm", "Mire visibili (lp/cm)"),
            ], "Risoluzione"),
            ("misure_low_contrast", [
                ("n_visible", "Oggetti visibili"),
                ("d50_mm", "d50 (mm)"),
            ], "Low Contrast"),
            ("misure_psf", [
                ("psf_mtf50", "PSF MTF50 (lp/mm)"),
                ("psf_mtf10", "PSF MTF10 (lp/mm)"),
            ], "PSF"),
        ]
        for table, param_list, category in checks:
            has_data = self.conn.execute(
                f"SELECT 1 FROM {table} m JOIN controlli c ON m.controllo_id=c.id WHERE c.apparecchiatura_id=? LIMIT 1",
                (apparecchiatura_id,)
            ).fetchone()
            if has_data:
                for key, label in param_list:
                    params.append({"key": key, "label": label, "category": category})

        # Check spessore
        cur = self.conn.execute(
            """SELECT DISTINCT s.nominal_mm FROM misure_spessore s
               JOIN controlli c ON s.controllo_id=c.id
               WHERE c.apparecchiatura_id=?""", (apparecchiatura_id,))
        for row in cur:
            nom = row["nominal_mm"]
            nom_str = f"{nom:.1f}" if nom > 0 else "N/A"
            params.append({"key": f"thickness_{nom}", "label": f"Spessore nominale {nom_str} mm",
                           "category": "Spessore"})

        return params
