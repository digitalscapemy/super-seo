"""Offline tests for scripts/doctor.py (no network, temp Claude config folder and working directory)."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import doctor  # noqa: E402


class FakeVersion(tuple):
    major, minor, micro = 3, 9, 0


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.cfg = tempfile.TemporaryDirectory()
        self.cwd = tempfile.TemporaryDirectory()
        self.addCleanup(self.cfg.cleanup)
        self.addCleanup(self.cwd.cleanup)
        old = os.getcwd()
        os.chdir(self.cwd.name)
        self.addCleanup(os.chdir, old)
        env = {k: "" for k in ("PSI_API_KEY", "SUPER_SEO_GOOGLE_SA", "BING_WEBMASTER_API_KEY", "PLAUSIBLE_API_KEY",
                               "YANDEX_WEBMASTER_TOKEN")}
        env["CLAUDE_CONFIG_DIR"] = self.cfg.name
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def by_name(self, results):
        return {c["check"]: c for c in results}

    def test_fresh_machine(self):
        r = self.by_name(doctor.run(online=False))
        self.assertEqual(r["Python"]["status"], "ok")
        self.assertEqual(r["Scripts compile"]["status"], "ok", r["Scripts compile"])
        self.assertEqual(r["Specialist agents"]["status"], "warn")
        self.assertTrue(r["Specialist agents"]["detail"].startswith(f"0/{len(doctor.AGENTS)} "))
        self.assertEqual(r["JSON-LD hook"]["status"], "info")
        self.assertEqual(r["Write .seo/"]["status"], "ok")
        self.assertFalse((Path(self.cwd.name) / ".seo" / ".doctor-write-test").exists())
        self.assertFalse(any(c["check"].startswith("Env ") for c in r.values()))

    def test_agents_and_hook_installed(self):
        agents = Path(self.cfg.name) / "agents"
        agents.mkdir()
        for a in doctor.AGENTS:
            (agents / f"{a}.md").write_text("---\nname: x\n---\n", encoding="utf-8")
        (Path(self.cfg.name) / "settings.json").write_text(
            json.dumps({"hooks": {"PostToolUse": [{"command": "python validate_jsonld.py"}]}}), encoding="utf-8")
        r = self.by_name(doctor.run(online=False))
        n = len(doctor.AGENTS)
        self.assertEqual(r["Specialist agents"]["status"], "ok")
        self.assertTrue(r["Specialist agents"]["detail"].startswith(f"{n}/{n} "))
        self.assertEqual(r["JSON-LD hook"]["status"], "ok")

    def test_agent_list_matches_repo(self):
        shipped = {p.stem for p in (ROOT / "agents").glob("super-seo-*.md")}
        self.assertEqual(set(doctor.AGENTS), shipped)

    def test_env_values_hidden(self):
        with mock.patch.dict(os.environ, {"BING_WEBMASTER_API_KEY": "bing-secret-123"}), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            with self.assertRaises(SystemExit):
                doctor.main(["--json"])
        text = out.getvalue()
        self.assertNotIn("bing-secret-123", text)
        rows = {c["check"]: c for c in json.loads(text)}
        self.assertEqual(rows["Env BING_WEBMASTER_API_KEY"]["detail"], "set (value hidden)")

    def test_exit_codes(self):
        with mock.patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaises(SystemExit) as ok:
                doctor.main([])
        self.assertEqual(ok.exception.code, 0)
        with mock.patch.object(doctor.sys, "version_info", FakeVersion((3, 9, 0))), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            with self.assertRaises(SystemExit) as bad:
                doctor.main([])
        self.assertEqual(bad.exception.code, 1)
        self.assertIn("[FAIL] Python", out.getvalue())

    def test_online_check_uses_fetch(self):
        import crawl_audit
        with mock.patch.object(crawl_audit, "fetch", return_value={"status": 503, "error": "blocked"}), \
                mock.patch.object(crawl_audit, "set_network_mode"):
            r = self.by_name(doctor.run(online=True))
        self.assertEqual(r["Outbound HTTPS"]["status"], "fail")
        self.assertIn("503", r["Outbound HTTPS"]["detail"])


if __name__ == "__main__":
    unittest.main()
