"""Safely apply a Loky update package without touching user profiles."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
PENDING = APP_DIR / "update-pending.zip"
ALLOWED = {
    "app.py", "index.html", "setup.html", "cab.svg", "field.svg", "sunset.svg", "night.svg", "icon.svg", "manifest.json",
    "LEEME.txt", "INICIAR LOKY.bat", "Servidor Loky.bat", "apply_update.py", "INSTALAR PEDALES.bat", "app-meta.json",
}
REQUIRED = {"app.py", "index.html", "setup.html", "cab.svg", "field.svg", "sunset.svg", "night.svg", "Servidor Loky.bat", "apply_update.py"}


def main():
    package = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else PENDING
    if not package.is_file():
        raise SystemExit(f"No existe el paquete de actualización: {package}")
    stage = Path(tempfile.mkdtemp(prefix=".loky-update-", dir=APP_DIR))
    try:
        with zipfile.ZipFile(package) as archive:
            names = [item.filename for item in archive.infolist() if not item.is_dir()]
            if any(name not in ALLOWED or "/" in name or "\\" in name for name in names):
                raise ValueError("El ZIP contiene archivos fuera del paquete permitido")
            if sum(item.file_size for item in archive.infolist()) > 50 * 1024 * 1024:
                raise ValueError("El paquete descomprimido supera 50 MB")
            if not REQUIRED.issubset(set(names)):
                raise ValueError("El ZIP no parece un paquete de Loky completo")
            if archive.testzip() is not None:
                raise ValueError("El ZIP está dañado")
            for name in names:
                target = stage / name
                with archive.open(name) as source, target.open("wb") as destination:
                    shutil.copyfileobj(source, destination)
        # The launcher is executing this update and must remain unlocked on Windows.
        for name in sorted(names, key=lambda item: item == "apply_update.py"):
            if name in ("INICIAR LOKY.bat", "Servidor Loky.bat"):
                continue
            os.replace(stage / name, APP_DIR / name)
        if package.name == PENDING.name and package.parent == APP_DIR:
            package.unlink(missing_ok=True)
        print("Actualización aplicada. Iniciando Loky de nuevo…")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"No se pudo aplicar la actualización: {exc}")
        raise SystemExit(1)
