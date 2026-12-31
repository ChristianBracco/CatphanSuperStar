/**
 * app.js — Main application entry point
 *
 * Initializes all steps and checks API health.
 */
"use strict";

(async function main() {
  // Initialize all step controllers
  Step1.init();
  Step2.init();
  Step3.init();
  Step4.init();
  Step5.init();
  Step6.init();

  // Theme toggle
  const themeBtn = document.getElementById("btn-theme-toggle");
  let darkMode = localStorage.getItem("catphan_theme") !== "light";
  applyTheme(darkMode);
  themeBtn?.addEventListener("click", () => {
    darkMode = !darkMode;
    applyTheme(darkMode);
    localStorage.setItem("catphan_theme", darkMode ? "dark" : "light");
  });

  function applyTheme(dark) {
    if (dark) {
      document.body.classList.remove("theme-light");
      themeBtn.textContent = "🌙";
    } else {
      document.body.classList.add("theme-light");
      themeBtn.textContent = "☀️";
    }
  }

  // Hospital toggle (Mauriziano / San Luigi)
  const hospBtn = document.getElementById("btn-hospital-toggle");
  let hospital = localStorage.getItem("catphan_hospital") || "mauriziano";
  updateHospitalBtn(hospital);
  hospBtn?.addEventListener("click", () => {
    hospital = (hospital === "mauriziano") ? "sanluigi" : "mauriziano";
    localStorage.setItem("catphan_hospital", hospital);
    updateHospitalBtn(hospital);
  });

  function updateHospitalBtn(h) {
    if (!hospBtn) return;
    if (h === "sanluigi") {
      hospBtn.textContent = "🏥 San Luigi";
      hospBtn.title = "A.O.U. San Luigi Gonzaga · Orbassano";
    } else {
      hospBtn.textContent = "🏥 Mauriziano";
      hospBtn.title = "A.O. Ospedale Mauriziano · Torino";
    }
    // Store in AppState for report generation
    AppState.hospital = h;
  }

  // Step navigation via toolbar buttons
  document.querySelectorAll(".step-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      const step = parseInt(btn.dataset.step);
      // Step 6 (Trend) è sempre accessibile, gli altri solo se completati
      if (step === 6 || step <= AppState.currentStep) {
        UI.showStep(step);
        if (step === 6) Step6.setup();
      }
    });
  });

  // If running in Electron, listen for config
  if (window.electronAPI && window.electronAPI.onAppConfig) {
    window.electronAPI.onAppConfig((data) => {
      if (data.apiPort) {
        API.baseUrl = `http://127.0.0.1:${data.apiPort}`;
      }
      if (data.config && data.config.last_input_dir) {
        document.getElementById("input-dir").value = data.config.last_input_dir;
      }
    });
  }

  if (await checkApiHealth()) UI.setStatus("Pronto");
})();

async function checkApiHealth() {
  try {
    const { version } = await API.health();
    UI.setApiStatus(true, version);
    return true;
  } catch (e) {
    UI.setApiStatus(false);
    UI.setStatus("⚠ API non raggiungibile. Avvia Catphan con launcher.bat e usa la scheda appena aperta.");
    return false;
  }
}

// Periodic health check
setInterval(async () => {
  try {
    const { version } = await API.health();
    UI.setApiStatus(true, version);
  } catch {
    UI.setApiStatus(false);
  }
}, 15000);
