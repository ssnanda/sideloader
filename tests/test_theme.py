"""The theme must stay last in the stylesheet and refresh on repeat builds."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "overlay" / "patch-theme.py"


class ThemeTests(unittest.TestCase):
    def test_refreshes_and_stays_last(self):
        with tempfile.TemporaryDirectory() as temp:
            root, overlay = Path(temp) / "up", Path(temp) / "overlay"
            (root / "sideloop").mkdir(parents=True)
            overlay.mkdir()
            shutil.copy(ROOT / "overlay" / "theme.css", overlay)
            page = root / "sideloop" / "index.html"
            page.write_text("<head><style>\n.a{}\n</style>\n</head><body></body>")
            cmd = [sys.executable, str(PATCH), str(root), str(overlay)]
            subprocess.run(cmd, check=True, capture_output=True)
            first = page.read_text()
            subprocess.run(cmd, check=True, capture_output=True)
            self.assertEqual(page.read_text(), first)
            # A later overlay appends CSS, and the theme itself changes.
            page.write_text(first.replace("</style>", ".later{}\n</style>"))
            theme = overlay / "theme.css"
            theme.write_text(theme.read_text().replace("#eaf0ff", "#abcdef"))
            subprocess.run(cmd, check=True, capture_output=True)
            updated = page.read_text()
            self.assertEqual(updated.count("SideLoader theme v1 start"), 1)
            self.assertIn("#abcdef", updated)
            self.assertLess(updated.index(".later{}"), updated.index("SideLoader theme v1 start"))

    def test_ignores_style_markup_inside_javascript_template(self):
        with tempfile.TemporaryDirectory() as temp:
            root, overlay = Path(temp) / "up", Path(temp) / "overlay"
            (root / "sideloop").mkdir(parents=True)
            overlay.mkdir()
            shutil.copy(ROOT / "overlay" / "theme.css", overlay)
            page = root / "sideloop" / "index.html"
            page.write_text(
                '<head><style>.main{}</style>\n</head><body><script>'
                'const popup = `<html><head><style>.popup{}</style></head>'
                '<body><p>Popup</p></body></html>`;'
                '</script></body>'
            )
            subprocess.run(
                [sys.executable, str(PATCH), str(root), str(overlay)],
                check=True, capture_output=True
            )
            updated = page.read_text()
            self.assertEqual(updated.count("SideLoader theme v1 start"), 1)
            self.assertLess(updated.index("SideLoader theme v1 start"), updated.index("</head>"))
            self.assertIn('<style>.popup{}</style></head>', updated)
            self.assertIn('<body><p>Popup</p></body></html>`', updated)

    def test_build_applies_theme_last(self):
        build = (ROOT / "bin" / "build-docker.sh").read_text()
        patches = [line for line in build.splitlines() if "/overlay/patch-" in line]
        self.assertIn("patch-theme.py", patches[-1])


if __name__ == "__main__":
    unittest.main()
