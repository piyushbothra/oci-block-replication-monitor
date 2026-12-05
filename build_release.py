#!/usr/bin/env python3
"""Build an allowlisted release archive. Never include live configuration/state."""
import argparse
import hashlib
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
VERSION = "1.0.0"
FILES = ["replication_monitor.py", "config.example.json", "README.md", "CHANGELOG.md", "START-HERE.md", "ADMIN-PREREQUISITES.md", "VALIDATION.md", "requirements.txt",
         "Dockerfile", ".dockerignore", ".gitignore", "run.sh", "iam-policy.template.txt", "build_release.py",
         "tests/test_monitor.py", "tests/test_onboarding.py", "sample-output/report.html", "sample-output/report.json", "sample-output/report.csv"]


def build(destination):
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"oci-block-replication-monitor-{VERSION}.zip"
    for name in FILES:
        if not (ROOT / name).is_file():
            raise SystemExit(f"Missing release file: {name}")
    prefix = f"oci-block-replication-monitor-{VERSION}/"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            entry = zipfile.ZipInfo(prefix + name, date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
            z.writestr(entry, (ROOT / name).read_bytes())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    print(archive)
    print(f"SHA256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=str(ROOT.parent / "dist"))
    build(parser.parse_args().output)
