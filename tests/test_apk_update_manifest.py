"""In-app updater wiring: app-update.json must match both Android apps.

The Kotlin UpdateChecker only fetches a versionCode from
/static/app-update.json and installs /static/*.apk; if the manifest drifts
from gradle (or the APK is missing), phones silently never update.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "aios" / "dashboard" / "static"
APPS = {
    "aios": ("aios-android", Path("aios-app.apk")),
    "meet": ("meet-android", Path("aios-meet.apk")),
}


def _gradle_version(app_dir: str) -> tuple[int, str]:
    text = (ROOT / app_dir / "app" / "build.gradle").read_text()
    code = re.search(r"versionCode\s*=\s*(\d+)", text)
    name = re.search(r'versionName\s*=\s*"([^"]+)"', text)
    assert code and name, app_dir
    return int(code.group(1)), name.group(1)


def test_app_update_json_matches_gradle_and_apks_exist():
    data = json.loads((STATIC / "app-update.json").read_text())
    for key, (app_dir, apk) in APPS.items():
        entry = data[key]
        code, name = _gradle_version(app_dir)
        assert entry["versionCode"] == code, key
        assert entry["versionName"] == name, key
        assert entry["apkUrl"] == f"/static/{apk.name}", key
        assert (STATIC / apk).exists(), apk


def test_updater_wiring_both_apps():
    for app_dir, _ in APPS.values():
        pkg = {"aios-android": "aios", "meet-android": "meet"}[app_dir]
        kotlin = list((ROOT / app_dir / "app" / "src" / "main" / "java" / "app" / "pixor" / pkg).glob("UpdateChecker.kt"))
        assert kotlin, app_dir
        manifest = (ROOT / app_dir / "app" / "src" / "main" / "AndroidManifest.xml").read_text()
        assert "REQUEST_INSTALL_PACKAGES" in manifest, app_dir
        assert "FileProvider" in manifest, app_dir
        assert (ROOT / app_dir / "app" / "src" / "main" / "res" / "xml" / "file_paths.xml").exists(), app_dir
