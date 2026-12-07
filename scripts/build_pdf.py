"""Render a Markdown document (with Mermaid diagrams, tables and local images) to PDF using headless Chrome.

Usage:
    python scripts/build_pdf.py SOURCE.md OUTPUT.pdf --mermaid path/to/mermaid.min.js [--chrome PATH]

Requires the ``markdown`` package and a local copy of ``mermaid.min.js`` (``npm install mermaid``); nothing is
sent to any external service. Images are resolved relative to the Markdown file.
"""

from __future__ import annotations

import argparse
import html
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import markdown

DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
MERMAID_BLOCK = re.compile(r"```mermaid\n(.*?)```", re.DOTALL)

STYLE = """
@page { size: A4; margin: 18mm 16mm 18mm 16mm; }
body { font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; font-size: 10pt;
       line-height: 1.45; color: #1d2228; }
h1 { font-size: 20pt; margin: 0 0 6pt; color: #111418; }
h2 { font-size: 14pt; margin: 18pt 0 6pt; padding-bottom: 3pt; border-bottom: 1px solid #d0d5db;
     color: #111418;
     page-break-after: avoid; }
h3 { font-size: 11.5pt; margin: 12pt 0 4pt; page-break-after: avoid; }
p, li { orphans: 3; widows: 3; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 8.5pt;
        font-variant-numeric: tabular-nums; page-break-inside: auto; }
tr { page-break-inside: avoid; }
th, td { border-bottom: 1px solid #e1e5ea; padding: 3pt 5pt; text-align: left; vertical-align: top; }
th { background: #f3f5f7; font-weight: 600; }
code { font-family: "SF Mono", Menlo, monospace; font-size: 8.5pt; background: #f3f5f7; padding: 0 2pt;
       border-radius: 2pt; }
pre { background: #f3f5f7; padding: 6pt; border-radius: 3pt; overflow-wrap: anywhere; white-space: pre-wrap;
      font-size: 8pt; }
pre code { background: none; padding: 0; }
img { max-width: 100%; max-height: 120mm; display: block; margin: 6pt auto; }
.mermaid { text-align: center; margin: 8pt 0; page-break-inside: avoid; }
blockquote { border-left: 3px solid #1f5fbf; margin: 6pt 0; padding: 2pt 8pt; color: #3b4450; }
a { color: #1f5fbf; text-decoration: none; }
"""


def to_html(source: Path, mermaid_js: Path) -> str:
    text = source.read_text(encoding="utf-8")
    diagrams: list[str] = []

    def stash(match: re.Match[str]) -> str:
        diagrams.append(match.group(1))
        return f"\n\nMERMAID-PLACEHOLDER-{len(diagrams) - 1}\n\n"

    text = MERMAID_BLOCK.sub(stash, text)
    body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists", "toc"])
    for index, diagram in enumerate(diagrams):
        body = body.replace(
            f"<p>MERMAID-PLACEHOLDER-{index}</p>", f'<pre class="mermaid">{html.escape(diagram)}</pre>'
        )
    base = source.resolve().parent.as_uri() + "/"
    heading = re.search(r"^# (.+)$", text, re.MULTILINE)
    title = html.escape(heading.group(1) if heading else source.stem)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title><base href="{base}"><style>{STYLE}</style>
<script src="{mermaid_js.resolve().as_uri()}"></script>
<script>mermaid.initialize({{ startOnLoad: true, theme: "neutral", securityLevel: "strict" }});</script>
</head><body>{body}</body></html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--mermaid", type=Path, required=True)
    parser.add_argument("--chrome", default=DEFAULT_CHROME)
    args = parser.parse_args()
    if shutil.which(args.chrome) is None and not Path(args.chrome).exists():
        raise SystemExit(f"Chrome not found at {args.chrome}")
    with tempfile.TemporaryDirectory() as work:
        page = Path(work) / "report.html"
        page.write_text(to_html(args.source, args.mermaid), encoding="utf-8")
        subprocess.run(  # noqa: S603 - fixed arguments, local file
            [
                args.chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                "--allow-file-access-from-files",
                "--virtual-time-budget=20000",
                f"--user-data-dir={work}/profile",
                f"--print-to-pdf={args.output.resolve()}",
                page.as_uri(),
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )
    print(f"wrote {args.output} ({args.output.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
