/**
 * main.js — Electron main process (v2)
 *
 * Responsibilities:
 *  1. Spawn Python FastAPI backend (backend/api.py) on port 8700
 *  2. Create BrowserWindow loading frontend/index.html
 *  3. Handle IPC: folder picker dialogs
 *  4. Clean up child processes on exit
 */

const { app, BrowserWindow, ipcMain, dialog } = require("electron");
const path = require("path");
const { spawn } = require("child_process");
const fs = require("fs");

// ─── Config ──────────────────────────────────────────────────────────────────

const PYTHON_API_PORT = 8700;
const PROJECT_ROOT = path.join(__dirname, "..");

// ─── Child processes ─────────────────────────────────────────────────────────

let pythonProc = null;
let mainWindow = null;

// ─── Helpers ─────────────────────────────────────────────────────────────────

function findPython() {
  const candidates = ["python3", "python", "py"];
  if (process.platform === "darwin" || process.platform === "linux") {
    // Check common locations
    const paths = ["/usr/local/bin/python3", "/usr/bin/python3", "/opt/homebrew/bin/python3"];
    for (const p of paths) {
      if (fs.existsSync(p)) return p;
    }
  }
  return candidates[0]; // fallback — rely on PATH
}

function startPythonServer() {
  return new Promise((resolve) => {
    const python = findPython();
    const apiScript = path.join(PROJECT_ROOT, "backend", "api.py");

    if (!fs.existsSync(apiScript)) {
      console.error(`[MAIN] Backend script not found: ${apiScript}`);
      return resolve(false);
    }

    console.log(`[MAIN] Starting Python API: ${python} ${apiScript}`);

    pythonProc = spawn(python, [apiScript], {
      cwd: PROJECT_ROOT,
      env: {
        ...process.env,
        CATPHAN_API_PORT: String(PYTHON_API_PORT),
        PYTHONIOENCODING: "utf-8",
        PYTHONPATH: PROJECT_ROOT,
      },
      stdio: ["ignore", "pipe", "pipe"],
    });

    let resolved = false;
    const done = (val) => { if (!resolved) { resolved = true; resolve(val); } };

    pythonProc.stdout.on("data", (d) => {
      const msg = d.toString().trim();
      console.log(`[PYTHON] ${msg}`);
      if (msg.includes("Uvicorn running") || msg.includes("Application startup complete")) {
        done(true);
      }
    });

    pythonProc.stderr.on("data", (d) => {
      const msg = d.toString().trim();
      if (msg.includes("Uvicorn running") || msg.includes("Application startup complete")) {
        console.log(`[PYTHON] ${msg}`);
        done(true);
      } else if (msg.includes("ERROR") || msg.includes("Traceback")) {
        console.error(`[PYTHON ERR] ${msg}`);
      } else {
        console.log(`[PYTHON] ${msg}`);
      }
    });

    pythonProc.on("error", (err) => {
      console.error(`[PYTHON] Failed to start: ${err.message}`);
      done(false);
    });

    pythonProc.on("exit", (code) => {
      if (code !== null && code !== 0) {
        console.error(`[PYTHON] Exited with code ${code}`);
      }
      done(false);
    });

    // Resolve after timeout
    setTimeout(() => done(true), 8000);
  });
}

async function waitForApi(maxRetries = 30) {
  const http = require("http");
  for (let i = 0; i < maxRetries; i++) {
    await new Promise((r) => setTimeout(r, 500));
    try {
      await new Promise((resolve, reject) => {
        const req = http.get(
          `http://127.0.0.1:${PYTHON_API_PORT}/health`,
          (res) => {
            if (res.statusCode === 200) resolve(true);
            else reject(new Error(`Status ${res.statusCode}`));
          }
        );
        req.on("error", reject);
        req.setTimeout(400, () => { req.destroy(); reject(new Error("timeout")); });
      });
      console.log("[MAIN] Python API ready");
      return true;
    } catch (_) {
      // not ready yet
    }
  }
  console.warn("[MAIN] Python API did not respond in time");
  return false;
}

// ─── Window ───────────────────────────────────────────────────────────────────

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 1100,
    minHeight: 700,
    title: "Catphan QC Analyzer",
    backgroundColor: "#0f172a",
    webPreferences: {
      preload: path.join(__dirname, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
    },
    icon: fs.existsSync(path.join(PROJECT_ROOT, "catphanIcona.ico"))
      ? path.join(PROJECT_ROOT, "catphanIcona.ico")
      : undefined,
  });

  // Load the new frontend
  mainWindow.loadFile(path.join(PROJECT_ROOT, "frontend", "index.html"));

  // Pass config to renderer once DOM is ready
  mainWindow.webContents.on("did-finish-load", () => {
    const configPath = path.join(PROJECT_ROOT, "catphan_config.json");
    let config = {};
    try {
      config = JSON.parse(fs.readFileSync(configPath, "utf-8"));
    } catch (_) {}
    mainWindow.webContents.send("app-config", {
      config,
      apiPort: PYTHON_API_PORT,
    });
  });

  if (process.argv.includes("--dev")) {
    mainWindow.webContents.openDevTools();
  }
}

// ─── IPC handlers ─────────────────────────────────────────────────────────────

ipcMain.handle("pick-folder", async (_, opts = {}) => {
  const result = await dialog.showOpenDialog(mainWindow, {
    properties: ["openDirectory"],
    title: opts.title || "Seleziona cartella",
    defaultPath: opts.defaultPath || undefined,
  });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle("save-config", async (_, config) => {
  const configPath = path.join(PROJECT_ROOT, "catphan_config.json");
  try {
    fs.writeFileSync(configPath, JSON.stringify(config, null, 2), "utf-8");
    return true;
  } catch (e) {
    console.error("[MAIN] save-config error:", e);
    return false;
  }
});

ipcMain.handle("open-file", async (_, filePath) => {
  const { shell } = require("electron");
  if (fs.existsSync(filePath)) {
    shell.openPath(filePath);
    return true;
  }
  return false;
});

// ─── App lifecycle ────────────────────────────────────────────────────────────

app.whenReady().then(async () => {
  await startPythonServer();
  await waitForApi();
  createWindow();
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});

app.on("will-quit", () => {
  if (pythonProc) {
    pythonProc.kill();
    pythonProc = null;
  }
});

app.on("activate", () => {
  if (BrowserWindow.getAllWindows().length === 0) createWindow();
});
