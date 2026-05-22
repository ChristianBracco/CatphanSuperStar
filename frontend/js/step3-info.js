/**
 * step3-info.js — Step 3: QC Info form
 */
"use strict";

const Step3 = {
  init() {
    document.getElementById("btn-start-analysis").addEventListener("click", () => {
      this.saveInfo();
      Step4.setup();
      UI.showStep(4);
    });

    // Set today's date as default
    const dateInput = document.getElementById("info-date");
    if (dateInput) {
      dateInput.value = new Date().toISOString().split("T")[0];
    }
  },

  setup() {
    // Populate DICOM metadata card
    this.renderDicomMeta();
  },

  renderDicomMeta() {
    const card = document.getElementById("dicom-meta-card");
    if (!AppState.dicomMeta) {
      card.innerHTML = "";
      return;
    }

    const meta = AppState.dicomMeta;
    card.innerHTML = `
      <h3>Metadati DICOM</h3>
      <div class="meta-grid">
        ${this._metaItem("Produttore", meta.manufacturer)}
        ${this._metaItem("Modello", meta.model)}
        ${this._metaItem("Istituzione", meta.institution)}
        ${this._metaItem("Stazione", meta.station)}
        ${this._metaItem("Protocollo", meta.protocol)}
        ${this._metaItem("Kernel", meta.kernel)}
        ${this._metaItem("kVp", meta.kvp)}
        ${this._metaItem("mA", meta.ma)}
        ${this._metaItem("Pixel Spacing", `${meta.pixel_spacing_mm} mm`)}
        ${this._metaItem("Spessore", `${meta.slice_thickness_mm} mm`)}
        ${this._metaItem("Data Studio", meta.study_date)}
        ${this._metaItem("Serie", meta.series_description)}
        ${this._metaItem("Posizione", meta.patient_position)}
        ${this._metaItem("N. Slice", meta.n_slices)}
      </div>
    `;
  },

  _metaItem(label, value) {
    return `
      <div class="meta-item">
        <span class="meta-label">${label}</span>
        <span class="meta-value">${value || "–"}</span>
      </div>
    `;
  },

  saveInfo() {
    AppState.metaInfo = {
      data_controllo: document.getElementById("info-date").value,
      tipo_controllo: document.getElementById("info-type").value,
      presidio: document.getElementById("info-presidio").value,
      sala: document.getElementById("info-sala").value,
      operatori: document.getElementById("info-operatori").value,
      note: document.getElementById("info-note").value,
    };

    // Send to backend (fire and forget)
    API.setMetaInfo(AppState.metaInfo).catch(e => console.warn("Meta save:", e));
  },
};
