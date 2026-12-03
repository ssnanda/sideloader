#!/usr/bin/env python3
"""Install theme.css as the final stylesheet block of the dashboard.

Run LAST: the theme overrides earlier overlays by source order. The block is
removed and re-appended on every build, so repeat builds pick up edits.
"""
from pathlib import Path
import sys

if len(sys.argv) != 3:
    sys.exit("Usage: patch-theme.py <sideloop-checkout> <overlay-dir>")
index = Path(sys.argv[1]) / "sideloop" / "index.html"
css = (Path(sys.argv[2]) / "theme.css").read_text().strip() + "\n"
START, END = "/* SideLoader theme v1 start */", "/* SideLoader theme v1 end */\n"

page = index.read_text()
if START in page:
    if page.count(START) != 1 or page.count(END) != 1:
        sys.exit("Theme patch: existing theme block is damaged")
    page = page[:page.index(START)] + page[page.index(END) + len(END):]
body_start = page.find("<body")
head_end = page.rfind("</head>", 0, body_start)
if body_start < 0 or head_end < 0 or page[head_end + len("</head>"):body_start].strip():
    sys.exit("Theme patch: document head boundary changed")
style_end = page.rfind("</style>", 0, head_end)
if style_end < 0 or page[style_end + len("</style>"):head_end].strip():
    sys.exit("Theme patch: main stylesheet boundary changed")
index.write_text(page[:style_end] + css + page[style_end:])
print("Full-width color theme applied (repeatable).")
