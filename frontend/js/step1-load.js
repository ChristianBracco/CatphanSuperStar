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

  async pickFolder(targetInputId) {
    const input = document.getElementById(targetInputId);
    const isInput = targetInputId === "input-dir";
    const title = isInput ? "Seleziona cartella DICOM" : "Seleziona cartella output";
    const buttons = [document.getElementById("btn-pick-input"), document.getElementById("btn-pick-output")];
    if (buttons.some(button => button.disabled)) return;
    buttons.forEach(button => { button.disabled = true; });
    try {
      const initialPath = input.value.trim();
      let folder;
      if (window.electronAPI?.pickFolder) {
        folder = await window.electronAPI.pickFolder({ title, defaultPath: initialPath });
      } else {
        const result = await API.pickFolder(isInput ? "input" : "output", initialPath);
        folder = result.supported ? result.path : await this._browseFolder(title, initialPath);
      }
      if (folder) {
        input.value = folder;
        input.dispatchEvent(new Event("input"));
      }
    } catch (error) {
      UI.setStatus(`✗ ${error.message}`);
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  },

  _browseFolder(title, initialPath) {
    const dialog = document.createElement("dialog");
    dialog.className = "folder-browser-modal folder-picker";
    dialog.setAttribute("aria-labelledby", "folder-picker-title");
    dialog.innerHTML = `
      <div class="fb-header">
        <h3 id="folder-picker-title"></h3>
      </div>
      <div class="fb-path-bar">
        <button type="button" class="btn btn-secondary btn-xs fb-roots">Posizioni</button>
        <button type="button" class="btn btn-secondary btn-xs fb-parent">Sali</button>
        <span class="fb-selected-path"></span>
      </div>
      <div class="fb-list" tabindex="-1" aria-label="Cartelle"></div>
      <div class="fb-message fb-empty" role="status" hidden></div>
      <form method="dialog" class="fb-footer fb-actions">
        <button class="btn btn-secondary" value="cancel">Annulla</button>
        <button class="btn btn-primary fb-confirm" value="select" disabled>Seleziona cartella</button>
      </form>
    `;

    dialog.querySelector("h3").textContent = title;
    const roots = dialog.querySelector(".fb-roots");
    const parent = dialog.querySelector(".fb-parent");
    const pathLabel = dialog.querySelector(".fb-selected-path");
    const list = dialog.querySelector(".fb-list");
    const message = dialog.querySelector(".fb-message");
    const confirm = dialog.querySelector(".fb-confirm");
    let location = null;
    let loading = false;

    const navigate = async (path) => {
      if (loading) return;
      loading = true;
      roots.disabled = parent.disabled = confirm.disabled = true;
      list.inert = true;
      message.textContent = "Caricamento…";
      message.hidden = false;

      try {
        const result = await API.browseFolder(path);
        if (!dialog.open) return;
        location = result;
        pathLabel.textContent = location.current;
        pathLabel.title = location.current;
        list.replaceChildren();
        for (const folder of location.folders) {
          const button = document.createElement("button");
          button.type = "button";
          button.className = "fb-item";
          button.textContent = folder.name;
          button.title = folder.path;
          button.addEventListener("click", () => navigate(folder.path));
          list.appendChild(button);
        }
        list.scrollTop = 0;
        message.textContent = "Nessuna sottocartella.";
        message.hidden = location.folders.length > 0;
      } catch (error) {
        message.textContent = `Impossibile aprire la cartella. ${error.message}`;
      } finally {
        loading = false;
        list.inert = false;
        roots.disabled = location?.is_root === true;
        parent.disabled = !location?.current;
        confirm.disabled = !location?.current;
        if (dialog.open) list.focus();
      }
    };

    roots.addEventListener("click", () => navigate(""));
    parent.addEventListener("click", () => navigate(location.parent));
    return new Promise((resolve) => {
      dialog.addEventListener("close", () => {
        dialog.remove();
        resolve(dialog.returnValue === "select" ? location?.current : null);
      }, { once: true });
      document.body.appendChild(dialog);
      dialog.showModal();
      navigate(initialPath);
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
