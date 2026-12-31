#!/usr/bin/env python3
"""Serve Catphan QC Analyzer e la sua API su http://localhost:8701."""

import argparse
import threading
import webbrowser
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles

from backend.api import app


ROOT = Path(__file__).resolve().parent


class FrontendFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8701)
    args = parser.parse_args()

    # Montare i file statici dopo le rotte API.
    app.mount("/", FrontendFiles(directory=ROOT / "frontend", html=True))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port))
    stopped = threading.Event()

    def open_browser():
        while not stopped.wait(0.1):
            if server.started:
                webbrowser.open(f"http://localhost:{args.port}")
                return

    threading.Thread(target=open_browser, daemon=True).start()
    try:
        server.run()
    finally:
        stopped.set()


if __name__ == "__main__":
    main()
