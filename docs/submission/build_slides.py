"""Render the submission decks to PDF with headless Chrome (nothing to install):

    python3 docs/submission/build_slides.py
"""

import pathlib
import subprocess

HERE = pathlib.Path(__file__).resolve().parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

for name in ("solution-presentation", "scalability"):
    src, out = HERE / f"{name}.html", HERE / f"{name}.pdf"
    subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--print-to-pdf-no-header",
                    f"--print-to-pdf={out}", src.as_uri()], check=True, capture_output=True)
    print(f"{out.name}: {out.stat().st_size // 1024} KB")
