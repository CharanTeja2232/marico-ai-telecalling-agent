"""Rebuild the study-guide PDFs from the Markdown (run after editing either .md file):

    python3 docs/interview/build_pdf.py

Uses tools already on this Mac, with nothing installed: pandoc (Markdown to HTML) and Google
Chrome headless (HTML to PDF, with proper Devanagari and Telugu shaping). Mermaid diagrams are
rendered in Chrome with mermaid from the jsDelivr CDN. Without network access they stay as code
blocks, and the script says so.
"""

import html
import json
import pathlib
import re
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
MERMAID = "https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"
DOCS = {"CORE_STUDY_GUIDE": "Core Study Guide", "QUICK_REVISION": "Quick Revision"}
FONTS = '"Helvetica Neue", Helvetica, Arial, "Kohinoor Devanagari", "Kohinoor Telugu", sans-serif'

CSS = """
@page { size: A4; margin: 15mm 14mm 16mm 14mm; }
body { font-family: %s; font-size: 9.6pt; line-height: 1.42; color: #1d1d1f; }
h1 { font-size: 19pt; margin: 0 0 6pt; } h2 { font-size: 14pt; margin: 16pt 0 6pt; border-bottom: 1px solid #ccc; }
h3 { font-size: 11.2pt; margin: 12pt 0 4pt; } h2, h3 { break-after: avoid; }
body.sheet { font-size: 8.6pt; line-height: 1.33; } body.sheet h1 { font-size: 15pt; }
body.sheet h2 { font-size: 11pt; margin: 9pt 0 3pt; } body.sheet table { font-size: 7.8pt; }
body.sheet th, body.sheet td { padding: 1.5pt 4pt; } body.sheet blockquote p { margin: 2pt 0; }
body.sheet .diagram svg { max-height: 70mm; }
p, li { orphans: 2; widows: 2; } ul, ol { padding-left: 18pt; } li { margin: 1.5pt 0; }
code { font-family: "SF Mono", Menlo, monospace, "Kohinoor Devanagari", "Kohinoor Telugu"; font-size: 8.4pt; background: #f2f2f4; padding: 0 2pt; border-radius: 2pt; }
pre { background: #f6f6f8; border: 1px solid #e2e2e6; border-radius: 4pt; padding: 6pt 8pt; white-space: pre-wrap; word-break: break-word; break-inside: avoid; }
pre code { background: none; padding: 0; font-size: 7.9pt; }
table { border-collapse: collapse; width: 100%%; margin: 6pt 0; font-size: 8.5pt; }
th, td { border: 1px solid #d6d6db; padding: 3pt 5pt; vertical-align: top; text-align: left; }
th { background: #eef0f4; } tr { break-inside: avoid; }
blockquote { margin: 6pt 0; padding: 4pt 10pt; border-left: 3pt solid #8aa4d6; background: #f5f7fb; }
a { color: #1f4fa8; text-decoration: none; }
.diagram { margin: 8pt 0; text-align: center; break-inside: avoid; }
.diagram svg { max-width: 100%%; max-height: 235mm; height: auto; }
""" % FONTS

RENDER = """
<script src="%s"></script>
<script>
const SRC = %s;
(async () => {
  if (!window.mermaid) { document.body.dataset.mermaid = "unavailable"; return; }
  mermaid.initialize({startOnLoad: false, theme: "neutral", securityLevel: "strict", fontFamily: %s,
                      flowchart: {useMaxWidth: true}, sequence: {useMaxWidth: true, wrap: true}});
  let ok = 0;
  for (let i = 0; i < SRC.length; i++) {
    try { const r = await mermaid.render("m" + i, SRC[i]); document.getElementById("d" + i).innerHTML = r.svg; ok++; }
    catch (e) { document.getElementById("d" + i).dataset.error = String(e); }
  }
  document.body.dataset.mermaid = "done:" + ok + "/" + SRC.length;
})();
</script>"""


def wrap_labels(src: str, width: int = 28) -> str:
    """Flowchart labels don't wrap in mermaid 10, so a long one makes the diagram too wide to read in
    print. Break quoted labels of more than `width` characters at word boundaries (PDF only)."""
    if not src.lstrip().startswith(("flowchart", "graph")):
        return src

    def wrap(text: str) -> str:
        lines, cur = [], ""
        for word in text.split(" "):
            if cur and len(cur) + 1 + len(word) > width:
                lines.append(cur)
                cur = word
            else:
                cur = f"{cur} {word}".strip()
        return "<br/>".join(lines + [cur])

    return re.sub(r'(\[\(?|\(\(?|\|)"([^"]{%d,})"' % (width + 1), lambda m: f'{m.group(1)}"{wrap(m.group(2))}"', src)


def chrome(*args: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as profile:
        return subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={profile}",
                               *args], capture_output=True, text=True, timeout=180)


def build(name: str, title: str, work: pathlib.Path) -> None:
    md = (HERE / f"{name}.md").read_text()
    diagrams: list[str] = []

    def placeholder(m: re.Match) -> str:
        diagrams.append(wrap_labels(m.group(1)))
        return (f'\n<div class="diagram" id="d{len(diagrams) - 1}"><pre><code>{html.escape(m.group(1))}'
                '</code></pre></div>\n')

    md = re.sub(r"```mermaid\n(.*?)```", placeholder, md, flags=re.S)
    body = subprocess.run(["pandoc", "-f", "gfm", "-t", "html5", "--syntax-highlighting=none"], input=md,
                          capture_output=True, text=True, check=True).stdout
    page = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
            f'<style>{CSS}</style></head><body class="{"guide" if name == "CORE_STUDY_GUIDE" else "sheet"}">'
            f'{body}{RENDER % (MERMAID, json.dumps(diagrams), json.dumps(FONTS))}</body></html>')
    src = work / f"{name}.src.html"
    src.write_text(page)
    dom = chrome("--virtual-time-budget=60000", "--dump-dom", src.as_uri()).stdout
    status = re.search(r'data-mermaid="([^"]*)"', dom)
    state = status.group(1) if status else "not run"
    if state.startswith("done"):
        page = re.sub(r"<script.*?</script>", "", dom, flags=re.S)  # the diagrams are now inline SVG
    else:
        page = re.sub(r"<script.*?</script>", "", page, flags=re.S)  # keep the diagrams as code blocks
    final = work / f"{name}.html"
    final.write_text(page)
    out = HERE / f"{name}.pdf"
    chrome("--no-pdf-header-footer", f"--print-to-pdf={out}", final.as_uri())
    pages = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True).stdout
    count = re.search(r"Pages:\s+(\d+)", pages)
    print(f"{out.name}: {count.group(1) if count else '?'} pages; mermaid {state} ({len(diagrams)} diagrams)")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for doc, doc_title in DOCS.items():
            build(doc, doc_title, pathlib.Path(tmp))
    sys.exit(0)
