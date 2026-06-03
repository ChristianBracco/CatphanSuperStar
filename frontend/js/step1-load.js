/**
 * step1-load.js — Step 1: Load DICOM series
 *
 * Folder picking + persistence of last used paths via localStorage.
 */
"use strict";

const Step1 = {
  STORAGE_KEY: "catphan_qc_config",

  init() {
    const btnLoad = document.getElementById("btn-load");
    const btnPickInput = document.getElementById("btn-pick-input");
    const btnPickOutput = document.getElementById("btn-pick-output");
    const inputDir = document.getElementById("input-dir");
    const outputDir = document.getElementById("output-dir");

    btnLoad.addEventListener("click", () => this.loadDicom());
    btnPickInput.addEventListener("click", () => this.pickFolder("input-dir"));
    btnPickOutput.addEventListener("click", () => this.pickFolder("output-dir"));

    inputDir.addEventListener("input", () => {
      btnLoad.disabled = !inputDir.value.trim();
    });

    inputDir.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && inputDir.value.trim()) this.loadDicom();
    });

    // Restore saved paths from localStorage
    this._restoreSavedPaths();
  },

  /**
   * Restore previously saved paths from localStorage.
   */
  _restoreSavedPaths() {
    try {
      const saved = JSON.parse(localStorage.getItem(this.STORAGE_KEY) || "{}");
      if (saved.inputDir) {
        document.getElementById("input-dir").value = saved.inputDir;
        document.getElementById("btn-load").disabled = false;
      }
      if (saved.outputDir) {
        document.getElementById("output-dir").value = saved.outputDir;
      }
      if (saved.phantomModel && saved.phantomModel !== "auto") {
        const radio = document.querySelector(
          `input[name="phantom"][value="${saved.phantomModel}"]`
        );
        if (radio) radio.checked = true;
      }
    } catch (e) {
      // localStorage not available or corrupted — ignore
    }
  },

  /**
   * Save current paths to localStorage for next session.
   */
  _savePaths() {
    try {
      const phantomRadio = document.querySelector('input[name="phantom"]:checked');
      const config = {
        inputDir: document.getElementById("input-dir").value.trim(),
        outputDir: document.getElementById("output-dir").value.trim(),
        phantomModel: phantomRadio ? phantomRadio.value : "auto",
      };
      localStorage.setItem(this.STORAGE_KEY, JSON.stringify(config));
    } catch (e) {
      // localStorage not available — ignore
    }
  },

  /**
   * Pick a folder. In browser mode, uses showDirectoryPicker which opens
   * the native OS dialog. When multiple matches are found, shows an
   * inline selector (not a prompt).
   */
  async pickFolder(targetInputId) {
    // 1. Electron native dialog
    if (window.electronAPI && window.electronAPI.pickFolder) {
      const folder = await window.electronAPI.pickFolder({
        title: targetInputId === "input-dir"
          ? "Seleziona cartella DICOM" : "Seleziona cartella output"
      });
      if (folder) {
        document.getElementById(targetInputId).value = folder;
        document.getElementById(targetInputId).dispatchEvent(new Event("input"));
      }
      return;
    }

    // 2. File System Access API — native OS dialog
    if (window.showDirectoryPicker) {
      try {
        const dirHandle = await window.showDirectoryPicker({ mode: "read" });
        const folderName = dirHandle.name;
        const resolvedPath = await this._resolveFolder(folderName);
        if (resolvedPath) {
          document.getElementById(targetInputId).value = resolvedPath;
          document.getElementById(targetInputId).dispatchEvent(new Event("input"));
        }
      } catch (err) {
        if (err.name !== "AbortError") {
          console.warn("showDirectoryPicker error:", err);
        }
      }
      return;
    }

    // 3. Fallback: focus the text input for manual entry
    document.getElementById(targetInputId).focus();
  },

  /**
   * Resolve a folder name to an absolute path via the backend.
   * If multiple matches, shows an inline picker (not a browser prompt).
   */
  async _resolveFolder(folderName) {
    try {
      const resp = await API.get(
        `/resolve-folder?name=${encodeURIComponent(folderName)}`
      );

      if (!resp.matches || resp.matches.length === 0) {
        // No match — let user type manually
        return this._showPathPrompt(folderName, []);
      }

      if (resp.matches.length === 1) {
        // Single match — use it directly
        return resp.matches[0];
      }

      // Multiple matches — show inline picker
      return this._showPathPicker(folderName, resp.matches);
    } catch {
      return this._showPathPrompt(folderName, []);
    }
  },

  /**
   * Show an inline path picker when multiple folders match.
   * Returns a Promise that resolves with the selected path.
   */
  _showPathPicker(folderName, matches) {
    return new Promise((resolve) => {
      const overlay = document.createElement("div");
      overlay.className = "folder-browser-overlay";
      overlay.innerHTML = `
        <div class="folder-browser-modal" style="width:500px;">
          <div class="fb-header">
            <h3>Seleziona cartella "${folderName}"</h3>
            <button class="btn btn-xs fb-close">✕</button>
          </div>
          <div class="fb-list" style="padding:12px;"></div>
          <div class="fb-footer">
            <span class="fb-selected-path">Clicca per selezionare</span>
            <div class="fb-actions">
              <button class="btn btn-secondary fb-cancel">Annulla</button>
            </div>
          </div>
        </div>
      `;

      const list = overlay.querySelector(".fb-list");
      const close = () => { document.body.removeChild(overlay); };

      matches.forEach((path) => {
        const item = document.createElement("div");
        item.className = "fb-item";
        item.style.cursor = "pointer";
        item.innerHTML = `<span class="fb-icon">📁</span>
          <span class="fb-name" style="font-family:var(--font-mono);font-size:12px;">
            ${path}
          </span>`;
        item.addEventListener("click", () => {
          close();
          resolve(path);
        });
        list.appendChild(item);
      });

      overlay.querySelector(".fb-close").addEventListener("click", () => {
        close(); resolve(null);
      });
      overlay.querySelector(".fb-cancel").addEventListener("click", () => {
        close(); resolve(null);
      });
      overlay.addEventListener("click", (e) => {
        if (e.target === overlay) { close(); resolve(null); }
      });

      document.body.appendChild(overlay);
    });
  },

  /**
   * Simple prompt fallback when no matches found.
   */
  _showPathPrompt(folderName, matches) {
    return new Promise((resolve) => {
      const overlay = document.createElement("div");
      overlay.className = "folder-browser-overlay";
      overlay.innerHTML = `
        <div class="folder-browser-modal" style="width:480px;">
          <div class="fb-header">
            <h3>Percorso per "${folderName}"</h3>
            <button class="btn btn-xs fb-close">✕</button>
          </div>
          <div style="padding:16px;">
            <p style="color:var(--text-secondary);font-size:12px;margin-bottom:12px;">
              Inserisci il percorso assoluto della cartella:
            </p>
            <input type="text" id="path-prompt-input"
              style="width:100%;font-family:var(--font-mono);font-size:13px;"
              placeholder="/percorso/alla/cartella" />
          </div>
          <div class="fb-footer">
            <span></span>
            <div class="fb-actions">
              <button class="btn btn-secondary fb-cancel">Annulla</button>
              <button class="btn btn-primary fb-confirm">OK</button>
            </div>
          </div>
        </div>
      `;

      const close = () => { document.body.removeChild(overlay); };
      const input = overlay.querySelector("#path-prompt-input");

      overlay.querySelector(".fb-confirm").addEventListener("click", () => {
        const val = input.value.trim();
        close();
        resolve(val || null);
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          const val = input.value.trim();
          close();
          resolve(val || null);
        }
      });
      overlay.querySelector(".fb-close").addEventListener("click", () => {
        close(); resolve(null);
      });
      overlay.querySelector(".fb-cancel").addEventListener("click", () => {
        close(); resolve(null);
      });
      overlay.addEventListener("click", (e) => {
        if (e.target === overlay) { close(); resolve(null); }
      });

      document.body.appendChild(overlay);
      setTimeout(() => input.focus(), 100);
    });
  },

  async loadDicom() {
    const inputDir = document.getElementById("input-dir").value.trim();
    const outputDir = document.getElementById("output-dir").value.trim();
    if (!inputDir) return;

    const phantomRadio = document.querySelector('input[name="phantom"]:checked');
    const phantomModel = phantomRadio ? phantomRadio.value : "auto";

    // Save paths for next session
    this._savePaths();

    // Show progress
    UI.show("load-progress");
    document.getElementById("load-msg").textContent = "Scansione cartella DICOM…";
    UI.setStatus("Scansione serie DICOM…");

    try {
      // Step 1: Scan per serie
      const scanResp = await API.scanSeries(inputDir);
      let selectedUid = null;

      if (scanResp.n_series > 1) {
        // Multiple series: mostra dialog di selezione
        document.getElementById("load-msg").textContent = `Trovate ${scanResp.n_series} serie. Seleziona…`;
        selectedUid = await this._showSeriesPicker(scanResp.series);
        if (!selectedUid) {
          // Utente ha annullato
          UI.hide("load-progress");
          UI.setStatus("Caricamento annullato");
          return;
        }
      } else if (scanResp.n_series === 1) {
        // Una sola serie: usa direttamente
        selectedUid = scanResp.series[0].series_uid;
      }

      // Step 2: Carica la serie selezionata
      document.getElementById("load-msg").textContent = "Caricamento DICOM in corso…";
      UI.setStatus("Caricamento serie DICOM…");

      console.log("[LOAD] series_uid selezionato:", selectedUid);
      console.log("[LOAD] inputDir:", inputDir, "phantomModel:", phantomModel);

      const resp = await API.loadDicom(
        inputDir,
        phantomModel === "auto" ? null : phantomModel,
        selectedUid
      );

      AppState.inputDir = inputDir;
      AppState.outputDir = outputDir;
      AppState.phantomModel = resp.phantom_model;
      AppState.slices = resp.slices;

      UI.setPhantomBadge(resp.phantom_model);
      UI.setStatus(`✓ ${resp.n_slices} slice caricate — ${resp.phantom_model}`);

      // Load module config
      const config = await API.getModuleConfig(resp.phantom_model);
      AppState.moduleConfig = config;
      AppState.moduleOrder = config.module_order;

      // Load DICOM metadata
      try {
        AppState.dicomMeta = await API.getDicomMeta();
      } catch (e) {
        console.warn("Could not load DICOM meta:", e);
      }

      // Move to step 2
      UI.hide("load-progress");
      Step2.setup();
      UI.showStep(2);

    } catch (err) {
      UI.hide("load-progress");
      UI.setStatus(`✗ Errore: ${err.message}`);
      alert(`Errore caricamento DICOM:\n${err.message}`);
    }
  },

  /**
   * Shows a modal dialog for selecting which DICOM series to load.
   * Returns a Promise that resolves with the selected series_uid or null.
   */
  _showSeriesPicker(seriesList) {
    return new Promise((resolve) => {
      const overlay = document.createElement("div");
      overlay.className = "folder-browser-overlay";
      overlay.innerHTML = `
        <div class="folder-browser-modal" style="width:650px;max-height:80vh;">
          <div class="fb-header">
            <h3>Seleziona serie DICOM</h3>
            <button class="btn btn-xs fb-close">✕</button>
          </div>
          <div class="fb-list" style="padding:12px;max-height:50vh;overflow-y:auto;"></div>
          <div class="fb-footer">
            <span style="font-size:11px;color:var(--text-muted);">${seriesList.length} serie trovate</span>
            <div class="fb-actions">
              <button class="btn btn-secondary fb-cancel">Annulla</button>
            </div>
          </div>
        </div>
      `;

      const list = overlay.querySelector(".fb-list");
      const close = () => { document.body.removeChild(overlay); };

      for (const s of seriesList) {
        const item = document.createElement("div");
        item.className = "fb-item";
        item.style.cursor = "pointer";
        item.style.padding = "10px 12px";
        item.style.marginBottom = "6px";
        item.style.borderRadius = "var(--radius-sm)";
        item.style.border = "1px solid var(--border)";
        item.style.transition = "background 0.15s";
        item.addEventListener("mouseenter", () => item.style.background = "var(--bg-hover)");
        item.addEventListener("mouseleave", () => item.style.background = "");

        const desc = s.series_description || "Senza descrizione";
        const thickness = s.slice_thickness_mm > 0 ? `${s.slice_thickness_mm} mm` : "—";
        const range = s.location_range > 0 ? `${s.location_range.toFixed(0)} mm` : "—";

        item.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div>
              <div style="font-weight:600;font-size:13px;color:var(--text-primary);">
                📋 ${desc}
              </div>
              <div style="font-size:11px;color:var(--text-muted);margin-top:3px;">
                ${s.n_slices} slice &nbsp;|&nbsp; Spessore: ${thickness} &nbsp;|&nbsp;
                Range z: ${range} &nbsp;|&nbsp; ${s.kvp > 0 ? s.kvp + ' kV' : ''} &nbsp;|&nbsp;
                Kernel: ${s.kernel || "—"}
              </div>
              <div style="font-size:10px;color:var(--text-muted);margin-top:2px;">
                ${s.protocol || ""} ${s.manufacturer ? '— ' + s.manufacturer : ''} ${s.model || ''}
              </div>
            </div>
            <div style="font-size:20px;color:var(--accent-blue);">›</div>
          </div>
        `;

        item.addEventListener("click", () => {
          close();
          resolve(s.series_uid);
        });
        list.appendChild(item);
      }

      overlay.querySelector(".fb-close").addEventListener("click", () => {
        close(); resolve(null);
      });
      overlay.querySelector(".fb-cancel").addEventListener("click", () => {
        close(); resolve(null);
      });
      overlay.addEventListener("click", (e) => {
        if (e.target === overlay) { close(); resolve(null); }
      });

      document.body.appendChild(overlay);
    });
  },
};
