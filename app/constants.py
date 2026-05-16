import sys
from pathlib import Path


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


APP_DIR = app_dir()
PROJECT_ROOT = APP_DIR
CONFIG_FILE = str(APP_DIR / "config.ini")
LEGACY_ROOT_CONFIG_FILE = (
    str(APP_DIR.parent / "config.ini")
    if getattr(sys, "frozen", False) and APP_DIR.name.lower() == "dist"
    else ""
)
ADMIN_USER = "admin"
ADMIN_PASS = "medeveloper"
