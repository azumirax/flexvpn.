"""Render a captured terminal transcript (with ANSI colors) to an SVG image for the docs.

The text is taken verbatim from a real run; only line selection (--start/--end/--drop) is
applied, so a picture never shows output that the tools did not produce.

    python3 scripts/docs/render_terminal.py TRANSCRIPT OUT.svg --title "..." \
        [--start REGEX] [--end REGEX] [--drop REGEX] [--max-lines N]
"""

import argparse
import html
import re
import sys

SGR = re.compile(r"\x1b\[([0-9;]*)m")
OTHER_ESCAPES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
COLORS = {"31": "#f87171", "32": "#4ade80", "33": "#facc15", "34": "#7cb7ff", "36": "#67e8f9", "90": "#94a3b8"}
FOREGROUND = "#e2edf5"
CHAR_WIDTH = 8.4
LINE_HEIGHT = 19
PAD = 18


def spans(line: str) -> list[tuple[str, str | None, bool]]:
    parts: list[tuple[str, str | None, bool]] = []
    color: str | None = None
    bold = False
    position = 0
    for match in SGR.finditer(line):
        if match.start() > position:
            parts.append((line[position : match.start()], color, bold))
        for code in (match.group(1) or "0").split(";"):
            if code in ("0", ""):
                color, bold = None, False
            elif code == "1":
                bold = True
            elif code in COLORS:
                color = COLORS[code]
        position = match.end()
    if position < len(line):
        parts.append((line[position:], color, bold))
    return parts


def select(lines: list[str], start: str | None, end: str | None, drop: list[str]) -> list[str]:
    plain = [SGR.sub("", line) for line in lines]
    first = 0
    if start:
        first = next(i for i, text in enumerate(plain) if re.search(start, text))
    last = len(lines) - 1
    if end:
        last = next(i for i, text in enumerate(plain) if i >= first and re.search(end, text))
    chosen = lines[first : last + 1]
    return [line for line in chosen if not any(re.search(pattern, SGR.sub("", line)) for pattern in drop)]


def render(lines: list[str], title: str) -> str:
    width_chars = max([len(SGR.sub("", line)) for line in lines] + [60])
    width = int(width_chars * CHAR_WIDTH + PAD * 2)
    height = int(len(lines) * LINE_HEIGHT + PAD * 2 + 34)
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}"'
        f' role="img" aria-label="{html.escape(title)}">',
        f"<title>{html.escape(title)}</title>",
        f'<rect width="{width}" height="{height}" rx="10" fill="#0f1d27"/>',
        f'<rect width="{width}" height="30" rx="10" fill="#1b2f3d"/>',
        f'<rect y="20" width="{width}" height="10" fill="#1b2f3d"/>',
        '<circle cx="18" cy="15" r="5" fill="#f87171"/><circle cx="36" cy="15" r="5" fill="#facc15"/>'
        '<circle cx="54" cy="15" r="5" fill="#4ade80"/>',
        f'<text x="{width / 2}" y="20" fill="#9fb7c8" font-family="DejaVu Sans Mono, Menlo, Consolas, monospace"'
        f' font-size="12" text-anchor="middle">{html.escape(title)}</text>',
        '<g font-family="DejaVu Sans Mono, Menlo, Consolas, monospace" font-size="14" xml:space="preserve">',
    ]
    y = 30 + PAD + 12
    for line in lines:
        pieces = []
        for text, color, bold in spans(line):
            attributes = f' fill="{color or FOREGROUND}"' + (' font-weight="700"' if bold else "")
            # Non-breaking spaces keep indentation and table alignment in every SVG viewer.
            pieces.append(f"<tspan{attributes}>{html.escape(text).replace(' ', '&#160;')}</tspan>")
        out.append(f'<text x="{PAD}" y="{y}">{"".join(pieces)}</text>')
        y += LINE_HEIGHT
    out += ["</g>", "</svg>"]
    return "\n".join(out) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("transcript")
    parser.add_argument("output")
    parser.add_argument("--title", required=True)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--drop", action="append", default=[])
    parser.add_argument("--max-lines", type=int, default=60)
    args = parser.parse_args()
    raw = open(args.transcript, encoding="utf-8", errors="replace").read().replace("\r", "")
    raw = OTHER_ESCAPES.sub(lambda m: m.group(0) if m.group(0).endswith("m") else "", raw)
    lines = select(raw.split("\n"), args.start, args.end, args.drop)
    while lines and not SGR.sub("", lines[-1]).strip():
        lines.pop()
    if len(lines) > args.max_lines:
        print(f"selection has {len(lines)} lines; narrow it (max {args.max_lines})", file=sys.stderr)
        return 1
    with open(args.output, "w", encoding="utf-8") as handle:
        handle.write(render(lines, args.title))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
