"""Static checks for agents/*.md: valid frontmatter, required sections, and referenced scripts that exist."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGENTS = sorted((ROOT / "agents").glob("super-seo-*.md"))
KNOWN_TOOLS = {"Read", "Grep", "Glob", "Bash", "Edit", "Write", "WebFetch", "WebSearch"}


def frontmatter(text: str) -> dict:
    m = re.match(r"---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not m:
        return {}
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


class AgentFileTests(unittest.TestCase):
    def test_agents_present(self):
        self.assertGreaterEqual(len(AGENTS), 15)

    def test_frontmatter_and_sections(self):
        for path in AGENTS:
            with self.subTest(agent=path.name):
                text = path.read_text(encoding="utf-8")
                fm = frontmatter(text)
                self.assertEqual(fm.get("name"), path.stem)
                self.assertGreater(len(fm.get("description", "")), 40)
                tools = {t.strip() for t in fm.get("tools", "").split(",") if t.strip()}
                self.assertTrue(tools, "tools missing")
                self.assertLessEqual(tools, KNOWN_TOOLS)
                if path.stem != "super-seo-fixer":
                    self.assertNotIn("Edit", tools, "only super-seo-fixer edits code")
                for section in ("## Inputs", "## Return"):
                    self.assertIn(section, text)

    def test_referenced_files_exist(self):
        rx = re.compile(r"(?:scripts|extensions/[a-z0-9_-]+|references|hooks)/[A-Za-z0-9_.-]+\.(?:py|md)")
        for path in AGENTS:
            text = path.read_text(encoding="utf-8")
            for ref in sorted(set(rx.findall(text))):
                with self.subTest(agent=path.name, ref=ref):
                    self.assertTrue((ROOT / ref).exists(), f"{ref} does not exist")


if __name__ == "__main__":
    unittest.main()
