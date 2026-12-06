"""Lanzador del .exe: aplica actualizaciones hechas desde el panel y arranca Loky.

El programa instalado trae su código dentro del .exe. Cuando se sube un ZIP de actualización en el panel,
el servidor se cierra, este lanzador copia los archivos nuevos a %APPDATA%\\LokyControl\\update y vuelve a abrir
Loky usando esa versión (solo si su número de versión es mayor que el del .exe). Si la versión nueva falla al
arrancar, se descarta y se usa la incluida.
"""
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

DATA = Path(os.environ.get("LOKY_DATA", "").strip() or (Path(os.environ.get("APPDATA") or (Path.home() / ".config")) / "LokyControl"))
OVERRIDE = DATA / "update"
PENDING = DATA / "update-pending.zip"
RES = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
APPLY = {"app.py", "index.html", "setup.html", "cab.svg", "field.svg", "sunset.svg", "night.svg", "icon.svg", "manifest.json", "app-meta.json"}


def version(path):
    try:
        text = json.loads(Path(path).read_text(encoding="utf-8"))["version"]
        return tuple(int(part) for part in re.findall(r"\d+", str(text))[:4]) or (0,)
    except Exception:
        return (0,)


def apply_pending():
    if not PENDING.is_file():
        return
    DATA.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".update-", dir=DATA))
    try:
        with zipfile.ZipFile(PENDING) as archive:
            for item in archive.infolist():
                if item.is_dir() or item.filename not in APPLY:
                    continue
                with archive.open(item) as source, (stage / item.filename).open("wb") as target:
                    shutil.copyfileobj(source, target)
        if (stage / "app.py").is_file() and (stage / "app-meta.json").is_file():
            shutil.rmtree(OVERRIDE, ignore_errors=True)
            os.replace(stage, OVERRIDE)
            print("Actualización aplicada.")
        else:
            print("El ZIP no trae app.py y app-meta.json: no se aplicó.")
    except Exception as exc:
        print(f"No se pudo aplicar la actualización: {exc}")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        try:
            PENDING.unlink()
        except OSError:
            pass


def main():
    apply_pending()
    if OVERRIDE.exists() and version(OVERRIDE / "app-meta.json") <= version(RES / "app-meta.json"):
        shutil.rmtree(OVERRIDE, ignore_errors=True)  # el programa instalado ya es igual o más nuevo
    started = False
    if (OVERRIDE / "app.py").is_file():
        try:
            started = True
            runpy.run_path(str(OVERRIDE / "app.py"), run_name="__main__")
        except SystemExit:
            raise
        except Exception:
            traceback.print_exc()
            print("La versión actualizada falló; se usa la incluida en el programa.")
            shutil.rmtree(OVERRIDE, ignore_errors=True)
            started = False
    if not started:
        import app
        app.main()
    if PENDING.is_file():  # se pidió actualizar: abrir otra vez para aplicar el paquete
        subprocess.Popen([sys.executable] + sys.argv[1:], close_fds=True)


if __name__ == "__main__":
    main()
