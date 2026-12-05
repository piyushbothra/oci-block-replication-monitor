"""Run the documented onboarding commands without OCI credentials or API calls."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]


def blocks(document):
    return [textwrap.dedent(block).strip() for block in
            re.findall(r"^[ \t]*```(?:sh|bash)\n(.*?)^[ \t]*```", document, re.M | re.S)]


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.guide = (ROOT / "START-HERE.md").read_text()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        shutil.copy2(ROOT / "replication_monitor.py", self.directory)

    def bash(self, command, input_text=""):
        env = {k: v for k, v in os.environ.items() if k not in {"BASH_ENV", "ENV"}}
        return subprocess.run(["bash", "--noprofile", "--norc", "-c", command],
                              cwd=self.directory, input=input_text, text=True,
                              capture_output=True, timeout=15, env=env)

    @unittest.skipUnless(shutil.which("bash"), "Documented logging command requires Bash")
    def test_watch_example_logs_startup_failure_and_returns_nonzero(self):
        command = next(block for block in blocks(self.guide) if "| tee -a monitor.log" in block)
        old_report = self.directory / "data/report.html"
        old_report.parent.mkdir()
        old_report.write_text("Scan: OK. Generated 2026-01-01T00:00:00Z")
        original = old_report.read_bytes()
        result = self.bash(command.replace("--config config.json", "--config missing-config.json"))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        message = "ERROR: Cannot read configuration JSON"
        self.assertIn(message, result.stdout)
        self.assertIn(message, (self.directory / "monitor.log").read_text())
        self.assertEqual(old_report.read_bytes(), original)
        self.assertFalse((self.directory / "data/checkpoint.json").exists())

    @unittest.skipUnless(shutil.which("bash"), "Guided command is documented for a shell")
    def test_guided_setup_repeat_preserves_config_with_helpful_message(self):
        command = next(block for block in blocks(self.guide) if "Created config.json" in block)
        first = self.bash(command, "us-ashburn-1\nocid1.compartment.oc1..testing\n")
        self.assertEqual(first.returncode, 0, first.stderr)
        config = self.directory / "config.json"
        original = config.read_bytes()
        second = self.bash(command)
        self.assertEqual(second.returncode, 1)
        self.assertIn("config.json already exists", second.stderr)
        self.assertIn("--check-config", second.stderr)
        self.assertIn("Edit it", second.stderr)
        self.assertNotIn("Traceback", second.stderr)
        self.assertEqual(config.read_bytes(), original)
        validated = self.bash("python3 replication_monitor.py --config config.json --check-config")
        self.assertEqual(validated.returncode, 0, validated.stderr)

    @unittest.skipUnless(shutil.which("bash"), "Demo command is documented for a shell")
    def test_both_guides_offer_working_demo_before_live_prerequisites(self):
        for name, live_heading in (("README.md", "## Setup, step by step"),
                                   ("START-HERE.md", "## 1. Confirm prerequisites")):
            with self.subTest(guide=name):
                document = (ROOT / name).read_text()
                demo_heading = document.index("## Preview the reports without OCI access")
                self.assertLess(demo_heading, document.index(live_heading))
                section = document[demo_heading:document.index(live_heading)]
                self.assertIn("Python 3.10", section)
                self.assertIn("synthetic data", section)
                self.assertIn("demo-output/report.html", section)
                command = next(block for block in blocks(section) if "--demo" in block)
                result = self.bash(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = self.directory / "demo-output"
                self.assertTrue((output / "report.html").is_file())
                report = json.loads((output / "report.json").read_text())
                self.assertTrue(all("SYNTHETIC DEMO" in row["display_name"] for row in report["replicas"]))
                self.assertFalse((self.directory / "config.json").exists())
                self.assertFalse((self.directory / "data").exists())
                shutil.rmtree(output)


if __name__ == "__main__":
    unittest.main()
