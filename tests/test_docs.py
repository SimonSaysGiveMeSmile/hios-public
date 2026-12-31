"""The guide's code runs as written, and local links in the docs lead somewhere."""
from pathlib import Path
import re
import runpy
import contextlib
import io
import unittest

ROOT = Path(__file__).resolve().parent.parent


class Docs(unittest.TestCase):
    def test_guide_code_runs(self):
        blocks = re.findall(r"```python\n(.*?)```", (ROOT / "docs/FRAMEWORK.md").read_text(encoding="utf-8"), re.S)
        self.assertEqual(len(blocks), 4)
        exec(compile("\n".join(blocks), "docs/FRAMEWORK.md", "exec"), {"__name__": "guide"})

    def test_example_runs(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            runpy.run_path(str(ROOT / "examples/check_my_adapter.py"), run_name="__main__")
        self.assertEqual(out.getvalue().count("BAD"), 1)

    def test_local_links(self):
        for name in ("README.md", "docs/FRAMEWORK.md", "CONTRIBUTING.md", "llms.txt"):
            page = ROOT / name
            for link in re.findall(r"\]\(([^)#]+)[^)]*\)", page.read_text(encoding="utf-8")):
                if not link.startswith("http"):
                    self.assertTrue((page.parent / link).exists(), f"{name}: {link}")


if __name__ == "__main__":
    unittest.main()
