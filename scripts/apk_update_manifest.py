#!/usr/bin/env python3
"""Regenerate aios/dashboard/static/app-update.json from the Android gradle
versionCode/versionName of both apps. Run after building/copying new APKs to
aios/dashboard/static/ (aios-app.apk / aios-meet.apk) and before deploying —
the in-app UpdateChecker keys off these versionCodes.

Usage: python3 scripts/apk_update_manifest.py [--notes-aios "..."] [--notes-meet "..."]
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "aios" / "dashboard" / "static"
OUT = STATIC / "app-update.json"

APPS = {
    "aios": ("aios-android/app/build.gradle", "aios-app.apk"),
    "meet": ("meet-android/app/build.gradle", "aios-meet.apk"),
}


def gradle_version(gradle: Path) -> tuple[int, str]:
    text = gradle.read_text()
    code = re.search(r"versionCode\s*=\s*(\d+)", text)
    name = re.search(r'versionName\s*=\s*"([^"]+)"', text)
    if not code or not name:
        raise SystemExit(f"versionCode/versionName not found in {gradle}")
    return int(code.group(1)), name.group(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes-aios", default="")
    ap.add_argument("--notes-meet", default="")
    args = ap.parse_args()
    notes = {"aios": args.notes_aios, "meet": args.notes_meet}

    existing = json.loads(OUT.read_text()) if OUT.exists() else {}
    data = {}
    for key, (gradle_rel, apk_name) in APPS.items():
        if not (STATIC / apk_name).exists():
            print(f"missing {STATIC / apk_name} — build the APK first", file=sys.stderr)
            return 1
        code, name = gradle_version(ROOT / gradle_rel)
        prev = existing.get(key, {})
        data[key] = {
            "versionCode": code,
            "versionName": name,
            "apkUrl": f"/static/{apk_name}",
            "mandatory": bool(prev.get("mandatory", False)),
            "notes": notes[key] or prev.get("notes", ""),
        }
    OUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {OUT}: {json.dumps(data, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
