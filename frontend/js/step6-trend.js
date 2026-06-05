/**
 * step6-trend.js — Step 6: Trend storico QC
 *
 * Mostra grafici dei parametri nel tempo per ogni apparecchiatura,
 * con baseline come riferimento e bande di tolleranza.
 */
"use strict";

const Step6 = {
  chart: null,
  apparecchiature: [],
  selectedAppId: null,
  params: [],
  selectedParam: null,

  init() {
    document.getElementById("btn-trend-load")?.addEventListener("click", () => this.loadApparecchiature());
    document.getElementById("trend-app-select")?.addEventListener("change", (e) => {
      this.selectedAppId = parseInt(e.target.value) || null;
      if (this.selectedAppId) this.loadParams();
    });
    document.getElementById("trend-param-select")?.addEventListener("change", (e) => {
      this.selectedParam = e.target.value || null;
      if (this.selectedParam) this.loadTrend();
    });
    document.getElementById("btn-trend-export-png")?.addEventListener("click", () => this.exportPng());
    document.getElementById("btn-trend-export-csv")?.addEventListener("click", () => this.exportCsv());
  },

  setup() {
    this.loadApparecchiature();
  },

  async loadApparecchiature() {
    try {
      const resp = await API.get("/db/apparecchiature");
      this.apparecchiature = resp.apparecchiature || [];
      this._renderAppSelect();
    } catch (err) {
      console.warn("Trend: cannot load apparecchiature", err);
      document.getElementById("trend-status").textContent = "Nessun dato nel database.";
    }
  },

  _renderAppSelect() {
    const sel = document.getElementById("trend-app-select");
    if (!sel) return;
    sel.innerHTML = '<option value="">— Seleziona apparecchiatura —</option>';
    for (const app of this.apparecchiature) {
      const label = `${app.model_name || "?"} — ${app.station_name || "?"} (${app.institution_name || ""})`;
      sel.innerHTML += `<option value="${app.id}">${label}</option>`;
    }
  },

  async loadParams() {
    if (!this.selectedAppId) return;
    try {
      const resp = await API.get(`/db/params/${this.selectedAppId}`);
      this.params = resp.params || [];
      this._renderParamSelect();
    } catch (err) {
      console.warn("Trend: cannot load params", err);
    }
  },

  _renderParamSelect() {
    const sel = document.getElementById("trend-param-select");
    if (!sel) return;
    sel.innerHTML = '<option value="">— Seleziona parametro —</option>';

    // Group by category
    const groups = {};
    for (const p of this.params) {
      const cat = p.category || "Altro";
      if (!groups[cat]) groups[cat] = [];
      groups[cat].push(p);
    }
    for (const [cat, params] of Object.entries(groups)) {
      sel.innerHTML += `<optgroup label="${cat}">`;
      for (const p of params) {
        sel.innerHTML += `<option value="${p.key}">${p.label}</option>`;
      }
      sel.innerHTML += `</optgroup>`;
    }
    sel.disabled = this.params.length === 0;
  },

  async loadTrend() {
    if (!this.selectedAppId || !this.selectedParam) return;

    const statusEl = document.getElementById("trend-status");
    statusEl.textContent = "Caricamento dati…";

    try {
      const resp = await API.get(`/db/trend/${this.selectedAppId}/${this.selectedParam}`);
      const data = resp.data || [];
      const baselineValue = resp.baseline_value;

      if (data.length === 0) {
        statusEl.textContent = "Nessun dato disponibile per questo parametro.";
        return;
      }

      statusEl.textContent = `${data.length} misure trovate`;
      this._renderChart(data, baselineValue);
      this._renderTable(data, baselineValue);
    } catch (err) {
      statusEl.textContent = `Errore: ${err.message}`;
    }
  },

  _renderChart(data, baselineValue) {
    const canvas = document.getElementById("trend-chart");
    if (!canvas) return;

    const labels = data.map(d => d.date || "?");
    const values = data.map(d => d.value);
    const colors = data.map(d => d.passed ? "rgba(34,197,94,0.8)" : "rgba(239,68,68,0.8)");

    if (this.chart) this.chart.destroy();

    const datasets = [{
      label: this.selectedParam,
      data: values,
      borderColor: "#3b82f6",
      backgroundColor: "rgba(59,130,246,0.1)",
      pointBackgroundColor: colors,
      pointRadius: 5,
      pointHoverRadius: 7,
      tension: 0.2,
      fill: true,
    }];

    // Baseline reference line and tolerance bands
    const annotations = {};

    // Use baseline if available, otherwise use mean of first 3 data points as reference
    let refValue = baselineValue;
    if (refValue === null || refValue === undefined) {
      // Fallback: use the value marked as baseline in data, or the first value
      const blPoint = data.find(d => d.is_baseline);
      if (blPoint && blPoint.value !== null) {
        refValue = blPoint.value;
      } else if (values.length > 0) {
        const firstN = values.slice(0, Math.min(3, values.length)).filter(v => v !== null);
        refValue = firstN.length > 0 ? firstN.reduce((a, b) => a + b, 0) / firstN.length : null;
      }
    }

    if (refValue !== null && refValue !== undefined) {
      annotations.baseline = {
        type: "line",
        yMin: refValue,
        yMax: refValue,
        borderColor: "#f59e0b",
        borderWidth: 2,
        borderDash: [6, 4],
        label: { content: `Baseline: ${refValue.toFixed !== undefined ? refValue.toFixed(2) : refValue}`, display: true, position: "start" }
      };

      // Tolerance bands — shaded areas around baseline
      const tol = this._getToleranceForParam(this.selectedParam);
      if (tol !== null) {
        const upper = refValue + tol;
        const lower = refValue - tol;

        annotations.toleranceBandUpper = {
          type: "box",
          yMin: refValue,
          yMax: upper,
          backgroundColor: "rgba(34,197,94,0.08)",
          borderWidth: 0,
        };
        annotations.toleranceBandLower = {
          type: "box",
          yMin: lower,
          yMax: refValue,
          backgroundColor: "rgba(34,197,94,0.08)",
          borderWidth: 0,
        };
        annotations.toleranceLineUpper = {
          type: "line",
          yMin: upper,
          yMax: upper,
          borderColor: "rgba(34,197,94,0.5)",
          borderWidth: 1.5,
          borderDash: [4, 4],
          label: { content: `+${tol}`, display: true, position: "end",
                   font: { size: 9 }, color: "rgba(34,197,94,0.8)" }
        };
        annotations.toleranceLineLower = {
          type: "line",
          yMin: lower,
          yMax: lower,
          borderColor: "rgba(34,197,94,0.5)",
          borderWidth: 1.5,
          borderDash: [4, 4],
          label: { content: `−${tol}`, display: true, position: "end",
                   font: { size: 9 }, color: "rgba(34,197,94,0.8)" }
        };
      }
    }

    this.chart = new Chart(canvas, {
      type: "line",
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: true, labels: { color: "#94a3b8" } },
          annotation: { annotations },
        },
        scales: {
          x: { ticks: { color: "#64748b", maxRotation: 45 }, grid: { color: "rgba(51,65,85,0.3)" } },
          y: { ticks: { color: "#64748b" }, grid: { color: "rgba(51,65,85,0.3)" } },
        },
      },
    });
  },

  /**
   * Restituisce la tolleranza ± per il parametro selezionato.
   * Regole: HU ±40, uniformity ±5, noise ±5,
   * spessore adattivo (±1 mm se nom≤5, ±1.5 se nom≤10, ±2 altrimenti).
   * Ritorna null se non determinabile.
   */
  _getToleranceForParam(param) {
    if (!param) return null;
    const p = param.toLowerCase();

    // HU-related parameters: keys like "hu_Acrylic", "hu_Teflon", etc.
    if (p.startsWith("hu_") || p.includes("mean_ct_center")) {
      return 40;
    }

    // Uniformity index
    if (p === "uniformity_index" || p.includes("uniformity")) {
      return 5;
    }

    // Noise
    if (p === "noise_mean" || p.includes("noise") || p.includes("rumore") || p.includes("sigma")) {
      return 5;
    }

    // Slice thickness — adaptive tolerance based on nominal value in key
    // Keys like "thickness_5.0", "thickness_2.0", etc.
    if (p.startsWith("thickness_") || p.includes("spessore")) {
      const nomMatch = p.match(/thickness_([\d.]+)/);
      const nom = nomMatch ? parseFloat(nomMatch[1]) : 5.0;
      if (nom <= 5) return 1.0;
      if (nom <= 10) return 1.5;
      return 2.0;
    }

    // PSF MTF — no standard tolerance band (leave null)
    // Resolution MTF — no standard tolerance band
    // Low contrast — no standard tolerance band

    return null;
  },

  _renderTable(data, baselineValue) {
    const container = document.getElementById("trend-table");
    if (!container) return;

    let rows = "";
    for (const d of data.slice(-20).reverse()) {
      const icon = d.passed ? "✓" : "✗";
      const cls = d.passed ? "pass" : "fail";
      const bl = d.is_baseline ? " ⭐" : "";
      rows += `<tr>
        <td>${d.date || "—"}${bl}</td>
        <td>${d.value !== null ? d.value.toFixed(2) : "—"}</td>
        <td>${baselineValue !== null ? (d.value - baselineValue).toFixed(2) : "—"}</td>
        <td><span class="status-badge-sm ${cls}">${icon}</span></td>
      </tr>`;
    }

    container.innerHTML = `
      <table class="result-table" style="font-size:11px;width:100%;">
        <thead><tr><th>Data</th><th>Valore</th><th>Δ Baseline</th><th>Esito</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
      <p style="font-size:10px;color:var(--text-muted);margin-top:4px;">Ultimi 20 controlli (più recente in alto) — ⭐ = baseline</p>
    `;
  },

  exportPng() {
    const canvas = document.getElementById("trend-chart");
    if (!canvas || !this.chart) return;
    const link = document.createElement("a");
    link.download = `trend_${this.selectedParam || "chart"}.png`;
    link.href = canvas.toDataURL("image/png");
    link.click();
  },

  async exportCsv() {
    if (!this.selectedAppId || !this.selectedParam) return;
    window.open(`${API.baseUrl}/db/export-csv/${this.selectedAppId}/${this.selectedParam}`, "_blank");
  },
};
