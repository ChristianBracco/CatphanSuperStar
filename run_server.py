#!/usr/bin/env python3
"""
run_server.py
-------------
Avvia il backend FastAPI e apre il frontend nel browser.

Uso:
    python run_server.py

Il backend gira su http://localhost:8700
Il frontend è servito come file statici su http://localhost:8701
"""

import os
import sys
import webbrowser
import threading
from pathlib import Path

# Aggiungi root al path
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))


def start_backend():
    """Avvia il backend FastAPI con uvicorn."""
    import uvicorn
    uvicorn.run(
        "backend.api:app",
        host="0.0.0.0",
        port=8700,
        reload=False,
        log_level="info",
    )


def start_frontend_server():
    """Serve i file statici del frontend su porta 8701."""
    import http.server
    import socketserver

    frontend_dir = ROOT / "frontend"
    os.chdir(frontend_dir)

    handler = http.server.SimpleHTTPRequestHandler
    with socketserver.TCPServer(("", 8701), handler) as httpd:
        print(f"\n[FRONTEND] Serving at http://localhost:8701")
        print(f"[FRONTEND] Apri il browser su http://localhost:8701\n")
        httpd.serve_forever()


def main():
    print("=" * 60)
    print("  Catphan QC Analyzer — Server")
    print("=" * 60)
    print()
    print("  Backend API:  http://localhost:8700")
    print("  Frontend:     http://localhost:8701")
    print()
    print("  Premi Ctrl+C per terminare")
    print("=" * 60)
    print()

    # Start backend in a thread
    backend_thread = threading.Thread(target=start_backend, daemon=True)
    backend_thread.start()

    # Open browser after a short delay
    def open_browser():
        import time
        time.sleep(2)
        webbrowser.open("http://localhost:8701")

    browser_thread = threading.Thread(target=open_browser, daemon=True)
    browser_thread.start()

    # Start frontend server (blocking)
    try:
        start_frontend_server()
    except KeyboardInterrupt:
        print("\n[SERVER] Terminato.")
        sys.exit(0)


if __name__ == "__main__":
    main()
