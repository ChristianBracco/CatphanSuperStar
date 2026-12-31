"""Export the standalone QC report using an installed Chromium browser."""

import logging
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

logger = logging.getLogger(__name__)


def _installed_browsers():
    names = ("chrome", "msedge", "chromium", "chromium-browser", "google-chrome")
    candidates = [Path(path) for name in names if (path := shutil.which(name))]
    for root in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        if folder := os.environ.get(root):
            candidates.extend(Path(folder) / relative for relative in (
                "Microsoft/Edge/Application/msedge.exe",
                "Google/Chrome/Application/chrome.exe",
            ))
    candidates.extend((
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    ))
    installed = [path for path in dict.fromkeys(candidates) if path.is_file()]
    if os.name == "nt":
        installed.sort(key=lambda path: path.name.lower() != "msedge.exe")
    return installed


def _save_pdf(source: Path, destination: Path) -> Path:
    """Keep earlier reports when exporting a new PDF to the same folder."""
    candidate = destination
    revision = 2
    while True:
        try:
            target = candidate.open("xb")
        except FileExistsError:
            candidate = destination.with_stem(f"{destination.stem}_{revision}")
            revision += 1
            continue
        try:
            with target, source.open("rb") as pdf:
                shutil.copyfileobj(pdf, target)
        except OSError:
            candidate.unlink(missing_ok=True)
            raise
        return candidate


def printable_report_html(html: str) -> str:
    """Keep only the capabilities needed to print the standalone HTML."""
    if "<head>" not in html:
        raise RuntimeError("Il report HTML non ha il formato previsto.")

    # The print layout is standalone. Only its embedded images and inline CSS
    # are needed when opening the temporary copy in a browser.
    policy = (
        '<meta http-equiv="Content-Security-Policy" '
        'content="default-src \'none\'; img-src data:; style-src \'unsafe-inline\'; '
        'base-uri \'none\'; form-action \'none\'">'
    )
    return html.replace("<head>", f"<head>{policy}", 1)


def export_report_pdf(html: str, report_path: Path) -> Path:
    """Print the report's A4 stylesheet and save the result beside its HTML."""
    browsers = _installed_browsers()
    if not browsers:
        raise RuntimeError("Per il salvataggio diretto serve Edge, Chrome o Chromium.")

    with TemporaryDirectory(prefix="catphan-pdf-", ignore_cleanup_errors=True) as directory:
        temp = Path(directory)
        source = temp / "report.html"
        source.write_text(printable_report_html(html), encoding="utf-8")
        pdf = temp / "report.pdf"
        for index, browser in enumerate(browsers):
            try:
                completed = subprocess.run(
                    [str(browser), "--headless", "--disable-gpu", "--no-first-run",
                     f"--user-data-dir={temp / f'profile-{index}'}", "--no-pdf-header-footer",
                     f"--print-to-pdf={pdf}", source.as_uri()],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=20,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                if pdf.is_file():
                    with pdf.open("rb") as stream:
                        starts_with_pdf = stream.read(5) == b"%PDF-"
                        stream.seek(max(0, pdf.stat().st_size - 1024))
                        if starts_with_pdf and stream.read().rstrip().endswith(b"%%EOF"):
                            break
                logger.warning("Nessun PDF valido prodotto da %s (codice %s)", browser, completed.returncode)
            except (OSError, subprocess.SubprocessError) as error:
                logger.warning("Esportazione PDF con %s non riuscita: %s", browser, error)
            pdf.unlink(missing_ok=True)
        else:
            raise RuntimeError("Impossibile convertire il report HTML in PDF con i browser installati.")
        return _save_pdf(pdf, report_path.with_suffix(".pdf"))
