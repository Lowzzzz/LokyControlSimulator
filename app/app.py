"""Loky Control Simulator: local mobile-to-PC keyboard bridge for FS25."""
from __future__ import annotations

import ctypes
import base64
from copy import deepcopy
import html
import io
import json
import os
import re
import secrets
import socket
import shutil
import struct
import sys
import threading
import time
import ipaddress
import urllib.request
import webbrowser
import zipfile
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

IS_FROZEN = bool(getattr(sys, "frozen", False))  # True cuando corre como .exe instalado
RES_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))  # páginas e imágenes (solo lectura)
APP_DIR = Path(sys.executable).resolve().parent if IS_FROZEN else Path(__file__).resolve().parent  # carpeta del programa


def _data_dir():
    """Dónde se guardan perfiles, código QR y fondo: separado del programa cuando está instalado."""
    override = os.environ.get("LOKY_DATA", "").strip()
    if override:
        return Path(override).expanduser()
    if IS_FROZEN:
        return Path(os.environ.get("APPDATA") or (Path.home() / ".config")) / "LokyControl"
    return APP_DIR


DATA_DIR = _data_dir()
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "loky-config.json"
TOKEN_FILE = DATA_DIR / ".loky-token"
BACKGROUND_SETTINGS_FILE = DATA_DIR / "loky-background.json"
DEVICES_FILE = DATA_DIR / "loky-devices.json"
UPDATE_PENDING = (DATA_DIR if IS_FROZEN else APP_DIR) / "update-pending.zip"
OVERRIDE_DIR = DATA_DIR / "update"  # en el .exe: páginas y código actualizados desde el panel (los aplica el lanzador)


def _res(name):
    """Archivo de la app: la copia actualizada desde el panel si existe, si no la incluida en el programa."""
    if IS_FROZEN:
        candidate = OVERRIDE_DIR / name
        if candidate.is_file():
            return candidate
    return RES_DIR / name
HOST = "0.0.0.0"
PORT = int(os.environ.get("LOKY_PORT", "8765"))


def _migrate_legacy_data():
    """Si había datos junto al programa (versión portátil), cópialos a la carpeta de datos una sola vez."""
    if DATA_DIR == APP_DIR:
        return
    names = [".loky-token", "loky-config.json", "loky-background.json"] + [f"loky-background-custom{e}" for e in (".png", ".jpg", ".jpeg", ".webp")]
    for name in names:
        source, target = APP_DIR / name, DATA_DIR / name
        if source.is_file() and not target.exists():
            try:
                shutil.copy2(source, target)
            except OSError:
                pass


def _load_meta():
    try:
        data = json.loads((_res("app-meta.json")).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    url = os.environ.get("LOKY_UPDATE_URL") or data.get("update_url", "")
    return str(data.get("version", "1.0.0")), str(url).strip()


APP_VERSION, UPDATE_URL = _load_meta()
_migrate_legacy_data()


def _new_token():
    value = secrets.token_urlsafe(16)
    TOKEN_FILE.write_text(value, encoding="utf-8")
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass
    return value


try:
    TOKEN = TOKEN_FILE.read_text(encoding="utf-8").strip()
    if len(TOKEN) < 8:
        raise ValueError("Pairing token too short")
except (OSError, ValueError):
    TOKEN = _new_token()

VEHICLE_TYPES = {"tractor": "Tractor", "harvester": "Cosechadora", "truck": "Camión", "truck_ats": "Camión (American Truck Simulator)", "seeder": "Sembradora / Implemento", "trailer": "Remolque / Tolva", "excavator": "Excavadora", "controller": "Mando virtual", "custom": "Personalizado"}
ACTIONS = {
    "steerLeft": ("Girar a la izquierda", "hold", "Dirección"),
    "steerRight": ("Girar a la derecha", "hold", "Dirección"),
    "accelerate": ("Acelerar", "hold", "Conducción"),
    "brake": ("Frenar / reversa", "hold", "Conducción"),
    "handbrake": ("Cambiar sentido", "tap", "Conducción"),
    "gearUp": ("Marcha arriba", "tap", "Conducción"),
    "gearDown": ("Marcha abajo", "tap", "Conducción"),
    "engine": ("Encender / apagar motor", "tap", "Conducción"),
    "horn": ("Bocina", "hold", "Conducción"),
    "light": ("Luces", "tap", "Luces y señales"),
    "beacon": ("Baliza", "tap", "Luces y señales"),
    "indicatorLeft": ("Direccional izquierda", "tap", "Luces y señales"),
    "indicatorRight": ("Direccional derecha", "tap", "Luces y señales"),
    "toolLower": ("Subir / bajar implemento", "tap", "Herramienta"),
    "toolRaise": ("Cambiar implemento", "tap", "Herramienta"),
    "attach": ("Acoplar / desacoplar", "tap", "Herramienta"),
    "pto": ("TDF / función extra", "tap", "Herramienta"),
    "cruise": ("Control de crucero", "tap", "Herramienta"),
    "enterExit": ("Entrar / salir del vehículo", "tap", "Conducción"),
    "nextVehicle": ("Siguiente vehículo", "tap", "Conducción"),
    "prevVehicle": ("Vehículo anterior", "tap", "Conducción"),
    "cameraSwitch": ("Cambiar cámara", "tap", "Conducción"),
    "aiWorker": ("Ayudante IA (contratar / despedir)", "tap", "Conducción"),
    "highBeam": ("Luces largas", "tap", "Luces y señales"),
    "hazard": ("Intermitentes de emergencia", "tap", "Luces y señales"),
    "workLightFront": ("Faros de trabajo delanteros", "tap", "Luces y señales"),
    "workLightBack": ("Faros de trabajo traseros", "tap", "Luces y señales"),
    "foldTool": ("Plegar / desplegar implemento", "tap", "Herramienta"),
    "allToolsLower": ("Subir / bajar TODOS los implementos", "tap", "Herramienta"),
    "allToolsOn": ("Activar / desactivar TODOS los implementos", "tap", "Herramienta"),
    "allToolsFold": ("Plegar / desplegar TODOS los implementos", "tap", "Herramienta"),
    "unload": ("Descargar", "tap", "Cosecha y carga"),
    "unloadGround": ("Descargar en el suelo", "tap", "Cosecha y carga"),
    "pipe": ("Extender / recoger tubo de descarga", "tap", "Cosecha y carga"),
    "tipSide": ("Cambiar lado de descarga", "tap", "Cosecha y carga"),
    "cover": ("Abrir / cerrar lona o tapa", "tap", "Cosecha y carga"),
    "minimap": ("Mini mapa", "tap", "Juego y ayuda"),
    "radioToggle": ("Radio on / off", "tap", "Juego y ayuda"),
    "radioNext": ("Radio: siguiente emisora", "tap", "Juego y ayuda"),
    "radioPrev": ("Radio: emisora anterior", "tap", "Juego y ayuda"),
    "help": ("Ayuda de controles (F1)", "tap", "Juego y ayuda"),
    "parkingBrake": ("Freno de estacionamiento", "tap", "Conducción"),
    "engineBrake": ("Freno de motor / retardador", "tap", "Conducción"),
    "wipers": ("Limpiaparabrisas", "tap", "Luces y señales"),
}
KEYS = {
    **{chr(n): n for n in range(ord("A"), ord("Z") + 1)},
    **{str(n): ord(str(n)) for n in range(10)},
    "Space": 0x20, "Enter": 0x0D, "Escape": 0x1B, "Tab": 0x09, "Shift": 0x10,
    "Ctrl": 0x11, "Alt": 0x12, "ArrowUp": 0x26, "ArrowDown": 0x28,
    "ArrowLeft": 0x25, "ArrowRight": 0x27, "Comma": 0xBC,
    "Period": 0xBE, "Minus": 0xBD, "Equal": 0xBB, "Home": 0x24,
    "Numpad1": 0x61, "Numpad2": 0x62, "Numpad3": 0x63, "Numpad4": 0x64, "Numpad5": 0x65, "Numpad6": 0x66, "NumpadAdd": 0x6B, "NumpadSubtract": 0x6D,
    "BracketLeft": 0xDB, "BracketRight": 0xDD,
    **{f"F{n}": 0x70 + n - 1 for n in range(1, 13)},
}
# Combinaciones de teclas que FS25 usa por defecto (se pulsan y se sueltan juntas).
CHORD_KEYS = ["Ctrl+F", "Shift+F", "Alt+F", "Ctrl+I", "Ctrl+V", "Ctrl+B", "Ctrl+X", "Ctrl+Q", "Shift+Tab", "Ctrl+Tab"]


def key_parts(key):
    return key.split("+") if "+" in key else [key]


def is_valid_key(key):
    return isinstance(key, str) and (key in KEYS or key in CHORD_KEYS)


UPDATE_FILES = {"app.py", "index.html", "setup.html", "cab.svg", "field.svg", "sunset.svg", "night.svg", "icon.svg", "manifest.json", "LEEME.txt", "INICIAR LOKY.bat", "Servidor Loky.bat", "apply_update.py", "INSTALAR PEDALES.bat", "app-meta.json"}
UPDATE_REQUIRED = {"app.py", "index.html", "setup.html", "cab.svg", "field.svg", "sunset.svg", "night.svg", "Servidor Loky.bat", "apply_update.py"}
BACKGROUND_PRESETS = {
    "cab": {"name": "Cabina actual", "file": "cab.svg"},
    "field": {"name": "Campo verde", "file": "field.svg"},
    "sunset": {"name": "Atardecer", "file": "sunset.svg"},
    "night": {"name": "Noche", "file": "night.svg"},
}
BACKGROUND_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
BACKGROUND_LOCK = threading.RLock()
DEFAULT_KEYS = {
    "steerLeft": "A", "steerRight": "D", "accelerate": "W", "brake": "S",
    "handbrake": "Space", "gearUp": "NumpadAdd", "gearDown": "NumpadSubtract", "engine": "Enter",
    "horn": "O", "light": "F", "beacon": "Home", "indicatorLeft": "Numpad1",
    "indicatorRight": "Numpad3", "toolLower": "V", "toolRaise": "G",
    "attach": "Q", "pto": "B", "cruise": "3",
    "enterExit": "E", "nextVehicle": "Tab", "prevVehicle": "Shift+Tab", "cameraSwitch": "C", "aiWorker": "H",
    "highBeam": "Ctrl+F", "hazard": "Numpad2", "workLightFront": "Numpad5", "workLightBack": "Numpad6",
    "foldTool": "X", "allToolsLower": "Ctrl+V", "allToolsOn": "Ctrl+B", "allToolsFold": "Ctrl+X",
    "unload": "I", "unloadGround": "Ctrl+I", "pipe": "O", "tipSide": "U", "cover": "N",
    "minimap": "9", "radioToggle": "5", "radioNext": "6", "radioPrev": "4", "help": "F1",
    "parkingBrake": "Space", "engineBrake": "B", "wipers": "P",
}
# Teclas reales por defecto de American Truck Simulator, para precargar el perfil "Camión (ATS)".
# Solo se listan las acciones donde ATS usa una tecla distinta a la de DEFAULT_KEYS.
CAMERA_LOOK_KEYS = {"left": "ArrowLeft", "right": "ArrowRight", "up": "ArrowUp", "down": "ArrowDown"}
# American Truck Simulator usa las flechas como teclas alternas de conducción (acelerar/frenar/girar),
# así que la vista libre del "ojo" chocaría con el volante. Usamos las teclas de vista del numpad que
# ATS ya trae libres para mirar alrededor (no las usa ningún botón del perfil truck_ats).
VEHICLE_CAMERA_LOOK_KEYS = {
    "truck_ats": {"left": "Numpad4", "right": "Numpad6", "up": "Numpad8", "down": "Numpad2"},
}
# Vehículos donde el volante en pantalla NO debe mandar al mando virtual (XInput), aunque haya vgamepad
# disponible: ATS exige elegir "Solo teclado" o "Teclado + Mando", y mezclar ambos a la vez rompe el
# autocentrado del volante. Para estos perfiles el volante siempre simula las teclas steerLeft/steerRight.
KEYBOARD_ONLY_STEERING_VEHICLES = {"truck_ats"}
VEHICLE_DEFAULT_KEYS = {
    "truck_ats": {
        "gearUp": "Shift", "gearDown": "Ctrl", "engine": "E",
        "parkingBrake": "Space", "engineBrake": "B",
        "horn": "H", "light": "L", "highBeam": "K",
        "indicatorLeft": "BracketLeft", "indicatorRight": "BracketRight",
        "hazard": "F", "wipers": "P", "cruise": "C", "attach": "T",
        "cameraSwitch": "9", "minimap": "M", "radioToggle": "R",
    },
}
FS_KEY_NAMES = {
    "key_space": "Space", "key_return": "Enter", "key_escape": "Escape",
    "key_home": "Home", "key_comma": "Comma", "key_period": "Period",
    "key_minus": "Minus", "key_equal": "Equal", "key_kp_1": "Numpad1",
    "key_kp_3": "Numpad3", "key_kp_plus": "NumpadAdd", "key_kp_minus": "NumpadSubtract",
    "key_up": "ArrowUp", "key_down": "ArrowDown", "key_left": "ArrowLeft", "key_right": "ArrowRight",
    "key_tab": "Tab", "key_lctrl": "Ctrl", "key_rctrl": "Ctrl", "key_lshift": "Shift", "key_rshift": "Shift",
    "key_lalt": "Alt", "key_ralt": "Alt", "key_kp_2": "Numpad2", "key_kp_4": "Numpad4", "key_kp_5": "Numpad5", "key_kp_6": "Numpad6",
}
FS_ACTION_KEYS = {
    "steerLeft": ("AXIS_MOVE_SIDE_VEHICLE", "-"),
    "steerRight": ("AXIS_MOVE_SIDE_VEHICLE", "+"),
    "accelerate": ("AXIS_ACCELERATE_VEHICLE", "+"),
    "brake": ("AXIS_BRAKE_VEHICLE", "+"),
    "handbrake": ("DIRECTION_CHANGE", "+"),
    "gearUp": ("SHIFT_GEAR_UP", "+"),
    "gearDown": ("SHIFT_GEAR_DOWN", "+"),
    "engine": ("TOGGLE_MOTOR_STATE", "+"),
    "horn": ("HONK", "+"),
    "light": ("TOGGLE_LIGHTS", "+"),
    "beacon": ("TOGGLE_BEACON_LIGHTS", "+"),
    "indicatorLeft": ("TOGGLE_TURNLIGHT_LEFT", "+"),
    "indicatorRight": ("TOGGLE_TURNLIGHT_RIGHT", "+"),
    "toolLower": ("LOWER_IMPLEMENT", "+"),
    "toolRaise": ("SWITCH_IMPLEMENT", "+"),
    "attach": ("ATTACH", "+"),
    "pto": ("IMPLEMENT_EXTRA", "+"),
    "cruise": ("TOGGLE_CRUISE_CONTROL", "+"),
    "enterExit": ("ENTER", "+"), "nextVehicle": ("SWITCH_VEHICLE", "+"), "prevVehicle": ("SWITCH_VEHICLE_BACK", "+"),
    "cameraSwitch": ("CAMERA_SWITCH", "+"), "aiWorker": ("TOGGLE_AI", "+"),
    "highBeam": ("TOGGLE_HIGH_BEAM_LIGHT", "+"), "hazard": ("TOGGLE_TURNLIGHT_HAZARD", "+"),
    "workLightFront": ("TOGGLE_WORKLIGHT_FRONT", "+"), "workLightBack": ("TOGGLE_WORKLIGHT_BACK", "+"),
    "foldTool": ("TOGGLE_FOLD", "+"), "allToolsLower": ("LOWER_ALL_IMPLEMENTS", "+"),
    "allToolsOn": ("ACTIVATE_ALL_IMPLEMENTS", "+"), "allToolsFold": ("TOGGLE_FOLD_ALL", "+"),
    "unload": ("TOGGLE_DISCHARGE", "+"), "unloadGround": ("TOGGLE_DISCHARGE_TO_GROUND", "+"),
    "pipe": ("TOGGLE_PIPE", "+"), "tipSide": ("TOGGLE_TIPSTATE", "+"), "cover": ("TOGGLE_COVER", "+"),
    "minimap": ("TOGGLE_MAP_SIZE", "+"), "radioToggle": ("RADIO_TOGGLE", "+"),
    "radioNext": ("RADIO_NEXT_CHANNEL", "+"), "radioPrev": ("RADIO_PREVIOUS_CHANNEL", "+"), "help": ("TOGGLE_HELP_TEXT", "+"),
}
PAD_BUTTONS = {
    "padA": ("A · Activar", "A", "XUSB_GAMEPAD_A", "Botones de acción"),
    "padB": ("B · Aceptar", "B", "XUSB_GAMEPAD_B", "Botones de acción"),
    "padX": ("X · Atrás", "X", "XUSB_GAMEPAD_X", "Botones de acción"),
    "padY": ("Y · Cancelar", "Y", "XUSB_GAMEPAD_Y", "Botones de acción"),
    "padLB": ("LB · Función avanzada", "LB", "XUSB_GAMEPAD_LEFT_SHOULDER", "Hombros"),
    "padRB": ("RB · Función avanzada", "RB", "XUSB_GAMEPAD_RIGHT_SHOULDER", "Hombros"),
    "padStart": ("START · Menú", "☰", "XUSB_GAMEPAD_START", "Sistema"),
    "padBack": ("BACK · Mapa / vista", "▤", "XUSB_GAMEPAD_BACK", "Sistema"),
    "padL3": ("L3 · Clic izquierdo", "L3", "XUSB_GAMEPAD_LEFT_THUMB", "Sistema"),
    "padR3": ("R3 · Clic derecho", "R3", "XUSB_GAMEPAD_RIGHT_THUMB", "Sistema"),
    "dpadUp": ("Cruceta arriba", "▲", "XUSB_GAMEPAD_DPAD_UP", "Cruceta"),
    "dpadDown": ("Cruceta abajo", "▼", "XUSB_GAMEPAD_DPAD_DOWN", "Cruceta"),
    "dpadLeft": ("Cruceta izquierda", "◀", "XUSB_GAMEPAD_DPAD_LEFT", "Cruceta"),
    "dpadRight": ("Cruceta derecha", "▶", "XUSB_GAMEPAD_DPAD_RIGHT", "Cruceta"),
}

try:
    import vgamepad as _vg
    _GAMEPAD = _vg.VX360Gamepad()
    ANALOG_ERROR = ""
except Exception as exc:
    _vg = None
    _GAMEPAD = None
    ANALOG_ERROR = str(exc)[:180]
PAD_LOCK = threading.Lock()


# Los gatillos del mando virtual tienen una "zona muerta": el juego no reacciona hasta ~18 %. La saltamos para que el
# pedal responda desde el primer toque. Se puede ajustar con la variable LOKY_PEDAL_DEADZONE (0 = sin compensar).
try:
    PEDAL_DEADZONE = max(0.0, min(0.4, float(os.environ.get("LOKY_PEDAL_DEADZONE", "0.19"))))
except ValueError:
    PEDAL_DEADZONE = 0.19


def pedal_output(value):
    amount = max(0.0, min(1.0, float(value)))
    if amount <= 0.005:
        return 0.0
    return PEDAL_DEADZONE + amount * (1.0 - PEDAL_DEADZONE)


def set_pedal_axis(action, value):
    if _GAMEPAD is None or _vg is None or action not in ("accelerate", "brake"):
        return False
    amount = pedal_output(value)
    with PAD_LOCK:
        if action == "accelerate":
            _GAMEPAD.right_trigger_float(value_float=amount)
        else:
            _GAMEPAD.left_trigger_float(value_float=amount)
        _GAMEPAD.update()
    return True


def set_steering_axis(value):
    if _GAMEPAD is None or _vg is None:
        return False
    amount = max(-1.0, min(1.0, float(value)))
    with PAD_LOCK:
        _GAMEPAD.left_joystick_float(x_value_float=amount, y_value_float=0.0)
        _GAMEPAD.update()
    return True


def set_stick_axes(stick, x, y):
    if _GAMEPAD is None or _vg is None or stick not in ("left", "right"):
        return False
    x, y = max(-1.0, min(1.0, float(x))), max(-1.0, min(1.0, float(y)))
    with PAD_LOCK:
        setter = _GAMEPAD.left_joystick_float if stick == "left" else _GAMEPAD.right_joystick_float
        setter(x_value_float=x, y_value_float=y)
        _GAMEPAD.update()
    return True


def set_pad_button(action, pressed):
    if _GAMEPAD is None or _vg is None or action not in PAD_BUTTONS:
        return False
    button = getattr(_vg.XUSB_BUTTON, PAD_BUTTONS[action][2])
    with PAD_LOCK:
        if pressed:
            _GAMEPAD.press_button(button=button)
        else:
            _GAMEPAD.release_button(button=button)
        _GAMEPAD.update()
    return True


def reset_pedal_axes():
    if _GAMEPAD is None or _vg is None:
        return
    with PAD_LOCK:
        _GAMEPAD.left_trigger(value=0)
        _GAMEPAD.right_trigger(value=0)
        _GAMEPAD.left_joystick_float(x_value_float=0.0, y_value_float=0.0)
        _GAMEPAD.right_joystick_float(x_value_float=0.0, y_value_float=0.0)
        _GAMEPAD.update()


_CORE_ACTIONS = ["steerLeft", "steerRight", "accelerate", "brake", "handbrake", "gearUp", "gearDown", "engine", "horn", "light", "beacon", "indicatorLeft", "indicatorRight", "toolLower", "toolRaise", "attach", "pto", "cruise"]
_COMMON_EXTRA = ["enterExit", "nextVehicle", "cameraSwitch", "aiWorker", "hazard", "workLightFront", "workLightBack"]
DEFAULT_VISIBLE = {
    "tractor": _CORE_ACTIONS + _COMMON_EXTRA + ["foldTool", "allToolsLower"],
    "harvester": _CORE_ACTIONS + _COMMON_EXTRA + ["foldTool", "unload", "pipe", "cover", "tipSide"],
    "seeder": _CORE_ACTIONS + _COMMON_EXTRA + ["foldTool", "allToolsLower", "allToolsOn", "allToolsFold"],
    "trailer": _CORE_ACTIONS + _COMMON_EXTRA + ["unload", "unloadGround", "tipSide", "cover", "pipe"],
    "truck": ["steerLeft", "steerRight", "accelerate", "brake", "handbrake", "gearUp", "gearDown", "engine", "horn", "light", "highBeam", "beacon", "indicatorLeft", "indicatorRight", "hazard", "workLightFront", "workLightBack", "cruise", "attach", "enterExit", "nextVehicle", "cameraSwitch", "unload", "tipSide", "cover", "radioToggle", "radioNext"],
    "truck_ats": ["steerLeft", "steerRight", "accelerate", "brake", "gearUp", "gearDown", "engine", "parkingBrake", "engineBrake", "horn", "light", "highBeam", "indicatorLeft", "indicatorRight", "hazard", "wipers", "cruise", "attach", "cameraSwitch", "minimap", "radioToggle"],
    "excavator": ["stickLeft", "stickRight", "trackLeft", "trackRight", "engine", "horn", "light", "beacon", "toolLower", "toolRaise", "attach", "workLightFront", "enterExit", "nextVehicle", "cameraSwitch"],
    "controller": ["padStick", "padStickRight", "dpadUp", "dpadDown", "dpadLeft", "dpadRight", "padA", "padB", "padX", "padY", "padLB", "padRB", "padStart", "padBack", "padL3", "padR3"],
    "custom": _CORE_ACTIONS + _COMMON_EXTRA + ["foldTool", "allToolsLower"],
}


def _clean_layout(layout):
    if not isinstance(layout, dict):
        return {}
    clean = {}
    allowed_targets = set(ACTIONS) | set(PAD_BUTTONS) | {"wheel", "stickLeft", "stickRight", "padStick", "padStickRight", "viewStick", "cameraToggle", "tracks", "trackLeft", "trackRight"}
    for target, item in list(layout.items())[: len(ACTIONS) + len(PAD_BUTTONS) + 10]:
        if target not in allowed_targets or not isinstance(item, dict):
            continue
        try:
            x, y, w = float(item.get("x", 0)), float(item.get("y", 0)), float(item.get("w", 8))
            opacity = float(item.get("opacity", 1))
        except (TypeError, ValueError):
            continue
        clean[target] = {"x": round(max(0, min(100, x)), 2), "y": round(max(0, min(100, y)), 2), "w": round(max(4, min(45, w)), 2), "opacity": round(max(0.2, min(1, opacity)), 2)}
    return clean


def _profile(profile_id, name, vehicle, keys=None, visible=None, layout=None):
    vehicle = vehicle if vehicle in VEHICLE_TYPES else "custom"
    clean_keys = {action: DEFAULT_KEYS[action] for action in ACTIONS}
    clean_keys.update(VEHICLE_DEFAULT_KEYS.get(vehicle, {}))
    if isinstance(keys, dict):
        for action, key in keys.items():
            if action in ACTIONS and is_valid_key(key):
                clean_keys[action] = key
    if isinstance(visible, list):
        if vehicle == "controller":
            allowed_visible = set(PAD_BUTTONS) | {"padStick", "padStickRight"}
        else:
            allowed_visible = set(ACTIONS) | ({"stickLeft", "stickRight", "tracks", "trackLeft", "trackRight"} if vehicle == "excavator" else set())
        clean_visible = list(dict.fromkeys(action for action in visible if action in allowed_visible))
    else:
        clean_visible = list(DEFAULT_VISIBLE[vehicle])
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(profile_id))[:40] or "profile"
    safe_name = str(name).strip()[:40] or "Perfil nuevo"
    return {"id": safe_id, "name": safe_name, "vehicle": vehicle, "keys": clean_keys, "visible": clean_visible, "layout": _clean_layout(layout)}


CONFIG_SCHEMA = 4


def track_mix(left, right):
    """Dos palancas de oruga (-1 atrás … +1 adelante) -> (avance, giro). Giro > 0 = a la derecha."""
    left, right = max(-1.0, min(1.0, float(left))), max(-1.0, min(1.0, float(right)))
    throttle, steer = (left + right) / 2.0, (left - right) / 2.0
    if abs(throttle) < 0.06:
        throttle = 0.0
    return throttle, steer


def _migrate_excavator(profiles, schema):
    """Esquema 3: la excavadora conduce con dos palancas de oruga independientes (izquierda y derecha)."""
    for profile in profiles:
        if profile["vehicle"] != "excavator":
            continue
        visible = [a for a in profile["visible"]]
        if "tracks" in visible:  # versión intermedia con una sola caja de palancas
            index = visible.index("tracks")
            visible[index:index + 1] = ["trackLeft", "trackRight"]
        elif schema < 2:  # configuración antigua con pedales
            visible = [a for a in visible if a not in ("accelerate", "brake")] + ["trackLeft", "trackRight"]
        profile["visible"] = list(dict.fromkeys(visible))
        profile["layout"].pop("tracks", None)
        profile["layout"].setdefault("trackLeft", {"x": 37.0, "y": 58.0, "w": 9.0, "opacity": 1})
        profile["layout"].setdefault("trackRight", {"x": 49.0, "y": 58.0, "w": 9.0, "opacity": 1})


def _migrate_default_keys(profiles):
    """Esquema 4: los perfiles de teclado vuelven a las teclas por defecto de FS25 (había teclas ajenas al juego, p. ej. H como bocina)."""
    for profile in profiles:
        if profile["vehicle"] != "controller":
            profile["keys"] = {action: DEFAULT_KEYS[action] for action in ACTIONS}
            profile["keys"].update(VEHICLE_DEFAULT_KEYS.get(profile["vehicle"], {}))


def default_config():
    return {"schema": CONFIG_SCHEMA, "profiles": [
        _profile("tractor", "Tractor", "tractor"),
        _profile("harvester", "Cosechadora", "harvester"),
        _profile("truck", "Camión", "truck"),
        _profile("excavator", "Excavadora", "excavator"),
        _profile("controller", "Mando virtual", "controller"),
    ]}


def load_config():
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
    else:
        raw = {}
    clean = default_config()
    if isinstance(raw, dict) and isinstance(raw.get("profiles"), list):
        profiles = []
        for i, item in enumerate(raw["profiles"][:24]):
            if not isinstance(item, dict):
                continue
            profile = _profile(item.get("id", f"profile-{i+1}"), item.get("name", "Perfil nuevo"), item.get("vehicle", "custom"), item.get("keys"), item.get("visible"), item.get("layout"))
            if not any(existing["id"] == profile["id"] for existing in profiles):
                profiles.append(profile)
        if not any(profile["id"] == "excavator" for profile in profiles) and len(profiles) < 24:
            profiles.append(_profile("excavator", "Excavadora", "excavator"))
        if not any(profile["id"] == "controller" for profile in profiles) and len(profiles) < 24:
            profiles.append(_profile("controller", "Mando virtual", "controller"))
        profiles = profiles or clean["profiles"]
        result = {"profiles": profiles, "schema": CONFIG_SCHEMA}
        schema = raw.get("schema", 1)
        if not isinstance(schema, int) or schema < CONFIG_SCHEMA:
            old_schema = schema if isinstance(schema, int) else 1
            _migrate_excavator(profiles, old_schema)
            if old_schema < 4:
                _migrate_default_keys(profiles)
            try:
                CONFIG_FILE.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass
        return result
    # Migrate the earlier fixed-profile file format.
    if isinstance(raw, dict):
        migrated = []
        for profile_id, name in (("tractor", "Tractor"), ("harvester", "Cosechadora"), ("truck", "Camión")):
            keys = raw.get(profile_id, {})
            migrated.append(_profile(profile_id, name, profile_id, keys if isinstance(keys, dict) else None))
        migrated.append(_profile("excavator", "Excavadora", "excavator"))
        migrated.append(_profile("controller", "Mando virtual", "controller"))
        return {"profiles": migrated, "schema": CONFIG_SCHEMA}
    return clean


CONFIG = load_config()
CONFIG_REV = int(time.time())  # sube con cada cambio; los clientes la comparan para saber si deben recargar


class ConfigConflict(ValueError):
    """El panel de PC intentó guardar sobre cambios más nuevos (por ejemplo, hechos desde el móvil)."""


def _bump_rev():
    global CONFIG_REV
    CONFIG_REV += 1
    return CONFIG_REV
def load_background_settings():
    try:
        data = json.loads(BACKGROUND_SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    preset = data.get("preset") if isinstance(data, dict) else None
    ext = data.get("ext") if isinstance(data, dict) else None
    if preset not in BACKGROUND_PRESETS and preset != "custom":
        preset = "cab"
    if ext not in BACKGROUND_TYPES:
        ext = ".png"
    custom_path = DATA_DIR / f"loky-background-custom{ext}"
    if preset == "custom" and not custom_path.is_file():
        preset = "cab"
    try:
        revision = int(data.get("revision", 0)) if isinstance(data, dict) else 0
    except (TypeError, ValueError):
        revision = 0
    return {"preset": preset, "ext": ext, "revision": max(0, revision)}


BACKGROUND_SETTINGS = load_background_settings()
CONFIG_LOCK = threading.Lock()
ACTIVE_KEYS: set[str] = set()
ACTIVE_LOCK = threading.Lock()
CONNECTED_CLIENT = None
CONNECTED_LOCK = threading.Lock()


def save_background_preset(preset):
    global BACKGROUND_SETTINGS
    if preset not in BACKGROUND_PRESETS and preset != "custom":
        raise ValueError("Fondo predeterminado no válido")
    with BACKGROUND_LOCK:
        ext = BACKGROUND_SETTINGS["ext"]
        if preset == "custom" and not (DATA_DIR / f"loky-background-custom{ext}").is_file():
            raise ValueError("Primero carga una imagen personalizada")
        updated = {"preset": preset, "ext": ext, "revision": BACKGROUND_SETTINGS["revision"] + 1}
        BACKGROUND_SETTINGS_FILE.write_text(json.dumps(updated), encoding="utf-8")
        BACKGROUND_SETTINGS = updated
        return dict(updated)


def save_custom_background(name, encoded):
    global BACKGROUND_SETTINGS
    suffix = Path(str(name)).suffix.lower()
    if suffix not in BACKGROUND_TYPES:
        raise ValueError("Usa una imagen PNG, JPG o WebP")
    if not isinstance(encoded, str) or len(encoded) > 14 * 1024 * 1024:
        raise ValueError("La imagen supera el límite permitido de 10 MB")
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ValueError("La imagen no se pudo leer") from exc
    if not payload or len(payload) > 10 * 1024 * 1024:
        raise ValueError("La imagen supera el límite permitido de 10 MB")
    valid = (suffix == ".png" and payload.startswith(b"\x89PNG\r\n\x1a\n")) or (suffix in (".jpg", ".jpeg") and payload.startswith(b"\xff\xd8\xff")) or (suffix == ".webp" and payload.startswith(b"RIFF") and payload[8:12] == b"WEBP")
    if not valid:
        raise ValueError("El contenido no coincide con PNG, JPG o WebP")
    with BACKGROUND_LOCK:
        old_ext = BACKGROUND_SETTINGS["ext"]
        target = DATA_DIR / f"loky-background-custom{suffix}"
        temp = DATA_DIR / f"loky-background-custom{suffix}.tmp"
        temp.write_bytes(payload)
        os.replace(temp, target)
        if old_ext != suffix:
            (DATA_DIR / f"loky-background-custom{old_ext}").unlink(missing_ok=True)
        updated = {"preset": "custom", "ext": suffix, "revision": BACKGROUND_SETTINGS["revision"] + 1}
        BACKGROUND_SETTINGS_FILE.write_text(json.dumps(updated), encoding="utf-8")
        BACKGROUND_SETTINGS = updated
        return dict(updated)


def background_snapshot(token=None):
    token = token or TOKEN
    with BACKGROUND_LOCK:
        settings = dict(BACKGROUND_SETTINGS)
    custom_path = DATA_DIR / f"loky-background-custom{settings['ext']}"
    custom_available = custom_path.is_file()
    preset = settings["preset"]
    if preset == "custom" and custom_available:
        image_url = f"/background/custom?token={token}&v={settings['revision']}"
        name = "Imagen personalizada"
    else:
        preset = preset if preset in BACKGROUND_PRESETS else "cab"
        image_url = f"/background/preset/{preset}?v={settings['revision']}"
        name = BACKGROUND_PRESETS[preset]["name"]
    return {"preset": preset, "name": name, "revision": settings["revision"], "image_url": image_url, "custom_available": custom_available, "presets": [{"id": key, "name": value["name"]} for key, value in BACKGROUND_PRESETS.items()]}


DEVICES_LOCK = threading.Lock()
DEVICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
MAX_DEVICES = 24


def _load_devices():
    try:
        raw = json.loads(DEVICES_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raw = {}
    devices = []
    if isinstance(raw, dict) and isinstance(raw.get("devices"), list):
        for item in raw["devices"][:MAX_DEVICES]:
            if not isinstance(item, dict) or not DEVICE_ID_RE.match(str(item.get("id", ""))):
                continue
            status = item.get("status") if item.get("status") in ("approved", "pending", "denied") else "pending"
            devices.append({"id": str(item["id"]), "name": str(item.get("name", "Móvil"))[:40] or "Móvil", "status": status,
                            "ip": str(item.get("ip", ""))[:45], "first_seen": int(item.get("first_seen") or 0), "last_seen": int(item.get("last_seen") or 0)})
    # Por defecto NO se pide aprobación: el QR ya es la llave. Solo se exige si la persona lo activó a propósito.
    explicit = isinstance(raw, dict) and bool(raw.get("approval_set"))
    require = bool(raw.get("require_approval")) if explicit else False
    if not require:
        for item in devices:
            if item["status"] == "pending":
                item["status"] = "approved"
    return {"require_approval": require, "approval_set": explicit, "devices": devices}


DEVICES = _load_devices()


def _save_devices():
    temporary = DEVICES_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(DEVICES, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, DEVICES_FILE)


def devices_snapshot():
    with DEVICES_LOCK:
        return {"require_approval": DEVICES["require_approval"], "devices": [dict(d) for d in DEVICES["devices"]],
                "pending": sum(1 for d in DEVICES["devices"] if d["status"] == "pending")}


def device_status(device_id):
    with DEVICES_LOCK:
        return next((d["status"] for d in DEVICES["devices"] if d["id"] == device_id), None)


def register_device(device_id, name, ip):
    """Un móvil pide acceso. Devuelve 'approved', 'pending' o 'denied'."""
    if not DEVICE_ID_RE.match(device_id or ""):
        raise ValueError("Identificador de móvil no válido")
    clean_name = re.sub(r"[^\w .()+\-]", "", str(name))[:40].strip() or "Móvil"
    now = int(time.time())
    with DEVICES_LOCK:
        item = next((d for d in DEVICES["devices"] if d["id"] == device_id), None)
        if item:
            item.update(name=clean_name, ip=str(ip)[:45], last_seen=now)
        else:
            if len(DEVICES["devices"]) >= MAX_DEVICES:
                spare = [d for d in DEVICES["devices"] if d["status"] != "approved"]
                if not spare:
                    raise ValueError("Hay demasiados móviles registrados. Quita alguno en el panel de la PC.")
                DEVICES["devices"].remove(min(spare, key=lambda d: d["last_seen"]))
            base = re.sub(r"\s*\(icono\)$", "", clean_name)
            same_phone = any(d["status"] == "approved" and d["ip"] == str(ip)[:45]
                             and re.sub(r"\s*\(icono\)$", "", d["name"]) == base for d in DEVICES["devices"])
            status = "approved" if (same_phone or not DEVICES["require_approval"]) else "pending"
            item = {"id": device_id, "name": clean_name, "status": status, "ip": str(ip)[:45], "first_seen": now, "last_seen": now}
            DEVICES["devices"].append(item)
            if status == "pending":
                print(f"[MÓVIL] Nuevo móvil pendiente de aprobación: {clean_name} ({ip}). Apruébalo en el panel de la PC.")
        _save_devices()
        return item["status"]


def device_action(device_id, action):
    with DEVICES_LOCK:
        item = next((d for d in DEVICES["devices"] if d["id"] == device_id), None)
        if item is None:
            raise ValueError("Ese móvil ya no está en la lista")
        if action == "approve":
            item["status"] = "approved"
        elif action == "deny":
            item["status"] = "denied"
        elif action == "remove":
            DEVICES["devices"].remove(item)
        else:
            raise ValueError("Acción no válida")
        _save_devices()
    return {}


def device_settings(require_approval):
    with DEVICES_LOCK:
        DEVICES["require_approval"] = bool(require_approval)
        DEVICES["approval_set"] = True
        if not DEVICES["require_approval"]:
            for item in DEVICES["devices"]:
                if item["status"] == "pending":
                    item["status"] = "approved"
        _save_devices()
    return {}


def regenerate_token():
    """Nuevo código QR: los móviles actuales dejan de funcionar y hay que volver a emparejar."""
    global TOKEN
    with DEVICES_LOCK:
        TOKEN = _new_token()
        DEVICES["devices"] = []
        _save_devices()
    return {"token_changed": True}


def _version_tuple(value):
    return tuple(int(part) for part in re.findall(r"\d+", str(value))[:4])


_UPDATE_CACHE = {"time": 0.0, "result": None}


def check_for_update(force=False):
    """Pregunta a la web si hay una versión nueva. No descarga ni instala nada."""
    result = {"enabled": bool(UPDATE_URL), "current": APP_VERSION}
    if not UPDATE_URL:
        return result
    if not (UPDATE_URL.startswith("https://") or UPDATE_URL.startswith("http://127.0.0.1")):
        return {**result, "error": "La dirección de actualizaciones no es segura"}
    if not force and _UPDATE_CACHE["result"] and time.time() - _UPDATE_CACHE["time"] < 600:
        return _UPDATE_CACHE["result"]
    try:
        request = urllib.request.Request(UPDATE_URL, headers={"User-Agent": f"LokyControl/{APP_VERSION}"})
        with urllib.request.urlopen(request, timeout=6) as response:
            data = json.loads(response.read(65536).decode("utf-8"))
        latest = str(data.get("version", ""))
        download = str(data.get("download_url", ""))
        if not _version_tuple(latest):
            raise ValueError("versión no válida")
        result.update(latest=latest, update_available=_version_tuple(latest) > _version_tuple(APP_VERSION),
                      download_url=download if download.startswith("https://") else "", notes=str(data.get("notes", ""))[:400])
    except Exception:
        result["error"] = "No se pudo comprobar. Revisa tu conexión a internet."
        return result  # los errores no se guardan en caché
    _UPDATE_CACHE.update(time=time.time(), result=result)
    return result


def find_profile(profile_id):
    return next((profile for profile in CONFIG["profiles"] if profile["id"] == profile_id), CONFIG["profiles"][0])


def sync_profile_keys_from_fs25(profile_id):
    """Read FS25's active keyboard bindings into one Loky vehicle profile."""
    roots = []
    home = Path.home()
    roots.extend((home / "Documents", home / "OneDrive" / "Documents"))
    for variable in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial", "USERPROFILE"):
        value = os.environ.get(variable)
        if value:
            root = Path(value)
            roots.extend((root / "Documents", root))
    candidates = []
    seen = set()
    for root in roots:
        candidate = root / "My Games" / "FarmingSimulator2025" / "inputBinding.xml"
        try:
            resolved = candidate.resolve()
            if resolved in seen or not resolved.is_file():
                continue
            seen.add(resolved)
            tree = ET.parse(resolved)
            if tree.getroot().tag != "inputBinding":
                continue
            candidates.append((resolved.stat().st_mtime, resolved, tree))
        except (OSError, ET.ParseError):
            continue
    if not candidates:
        raise ValueError("No encontré un inputBinding.xml válido de Farming Simulator 25 en Documentos/My Games.")
    _, source_path, tree = max(candidates, key=lambda item: item[0])
    fs_names = dict(FS_KEY_NAMES)
    for letter in "abcdefghijklmnopqrstuvwxyz":
        fs_names[f"key_{letter}"] = letter.upper()
    for digit in "0123456789":
        fs_names[f"key_{digit}"] = digit
    for number in range(1, 13):
        fs_names[f"key_f{number}"] = f"F{number}"
    updates, missing = {}, []
    for action, (fs_action, component) in FS_ACTION_KEYS.items():
        found = None
        for action_binding in tree.iter("actionBinding"):
            if action_binding.get("action") != fs_action:
                continue
            for binding in action_binding.findall("binding"):
                if binding.get("device", "KB_MOUSE_DEFAULT") not in ("KB_MOUSE_DEFAULT", "0_KB_MOUSE_DEFAULT"):
                    continue
                if binding.get("axisComponent", component) != component:
                    continue
                tokens = binding.get("input", "").lower().split()
                names = [fs_names.get(token) for token in tokens]
                if tokens and all(names):
                    combo = "+".join(names)
                    if is_valid_key(combo):
                        found = combo
                        break
            if found:
                break
        if found:
            updates[action] = found
        else:
            missing.append(action)
    with CONFIG_LOCK:
        profile = next((p for p in CONFIG["profiles"] if p["id"] == profile_id), None)
        if profile is None:
            raise ValueError("No se encontró el perfil que quieres sincronizar.")
        if profile["vehicle"] == "controller":
            raise ValueError("El perfil Mando virtual usa XInput y no se sincroniza con teclas.")
        profile["keys"].update(updates)
        CONFIG_FILE.write_text(json.dumps(CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
        rev = _bump_rev()
    return {"profile": profile["id"], "keys": dict(profile["keys"]), "matched": len(updates), "missing": missing, "file": str(source_path), "rev": rev}


def sync_all_profiles_from_fs25():
    """Importa las teclas reales de FS25 a todos los perfiles de teclado."""
    with CONFIG_LOCK:
        ids = [p["id"] for p in CONFIG["profiles"] if p["vehicle"] != "controller"]
    matched, missing, count = 0, [], 0
    for profile_id in ids:
        result = sync_profile_keys_from_fs25(profile_id)
        matched, missing, count = max(matched, result["matched"]), result["missing"], count + 1
    return {"count": count, "matched": matched, "missing": missing, "rev": CONFIG_REV}


def save_profile_layout(profile_id, layout, visible=None):
    global CONFIG
    with CONFIG_LOCK:
        profile = next((p for p in CONFIG["profiles"] if p["id"] == profile_id), None)
        if profile is None:
            raise ValueError("El perfil seleccionado ya no existe")
        profile["layout"] = _clean_layout(layout)
        if isinstance(visible, list):
            if profile["vehicle"] == "controller":
                allowed_visible = set(PAD_BUTTONS) | {"padStick", "padStickRight"}
            else:
                allowed_visible = set(ACTIONS) | ({"stickLeft", "stickRight", "tracks", "trackLeft", "trackRight"} if profile["vehicle"] == "excavator" else set())
            profile["visible"] = list(dict.fromkeys(action for action in visible if action in allowed_visible))
        CONFIG_FILE.write_text(json.dumps(CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
        rev = _bump_rev()
        return {"layout": profile["layout"], "visible": profile["visible"], "rev": rev}


def stage_update(payload):
    if len(payload) > 50 * 1024 * 1024:
        raise ValueError("El paquete supera 50 MB")
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        items = [item for item in archive.infolist() if not item.is_dir()]
        names = [item.filename for item in items]
        if len(names) != len(set(names)) or any(name not in UPDATE_FILES or "/" in name or "\\" in name for name in names):
            raise ValueError("El ZIP contiene archivos no permitidos")
        if sum(item.file_size for item in items) > 50 * 1024 * 1024:
            raise ValueError("El tamaño descomprimido supera 50 MB")
        if not UPDATE_REQUIRED.issubset(set(names)) or archive.testzip() is not None:
            raise ValueError("El ZIP no es un paquete Loky válido o está dañado")
    temporary = UPDATE_PENDING.with_suffix(".tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, UPDATE_PENDING)


def configure_fs25_excavator_bindings():
    """Apply the dual-stick ISO layout to FS25's XInput excavator axes."""
    roots = []
    home = Path.home()
    roots.extend((home / "Documents", home / "OneDrive" / "Documents"))
    for variable in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial", "USERPROFILE"):
        value = os.environ.get(variable)
        if value:
            root = Path(value)
            roots.extend((root / "Documents", root))
    candidates = []
    seen = set()
    for root in roots:
        candidate = root / "My Games" / "FarmingSimulator2025" / "inputBinding.xml"
        try:
            resolved = candidate.resolve()
            if resolved in seen or not resolved.is_file():
                continue
            seen.add(resolved)
            source = resolved.read_text(encoding="utf-8-sig")
            if "<inputBinding" in source and 'action="AXIS_CRANE_ARM"' in source and "XINPUT_GAMEPAD" in source:
                candidates.append((resolved.stat().st_mtime, resolved, source))
        except (OSError, UnicodeError):
            continue
    if not candidates:
        raise ValueError("No encontré inputBinding.xml de Farming Simulator 25 en Documentos/My Games")
    _, target, source = max(candidates, key=lambda item: item[0])
    devices = sorted(set(re.findall(r'device="(\d+_XINPUT_GAMEPAD)"', source))) or ["0_XINPUT_GAMEPAD"]
    # Match GIANTS' two-stick FarmJoystick preset: left stick owns ARM/ARM3;
    # right stick owns ARM2/TOOL2. The generic XInput look axes must be cleared
    # in vehicles, otherwise the same right stick also moves the camera.
    axis_for_action = {
        "AXIS_CRANE_ARM": "AXIS_1",       # joystick izquierdo X: giro de cabina
        "AXIS_CRANE_ARM3": "AXIS_2",      # joystick izquierdo Y: brazo secundario
        "AXIS_CRANE_ARM2": "AXIS_4",      # joystick derecho Y: pluma/brazo principal
        "AXIS_CRANE_TOOL2": "AXIS_3",     # joystick derecho X: cucharón/implemento
    }
    binding_pattern = re.compile(r'<binding\b(?=[^>]*\bdevice="\d+_XINPUT_GAMEPAD")(?=[^>]*\binput="[^"]*AXIS_)[^>]*/>')
    written = set()
    block_pattern = re.compile(r'(<actionBinding\b(?=[^>]*\baction="(AXIS_CRANE_ARM(?:2|3)?|AXIS_CRANE_TOOL2)")[^>]*>)(.*?)(</actionBinding>)', re.DOTALL)

    def update_block(match):
        action = match.group(2)
        if action not in axis_for_action:
            return match.group(0)
        written.add(action)
        body = binding_pattern.sub("", match.group(3))
        axis = axis_for_action[action]
        bindings = "\n".join(
            f'        <binding device="{device}" input="{axis}{sign}" axisComponent="{sign}" />'
            for device in devices for sign in ("+", "-")
        )
        return f"{match.group(1)}{body.rstrip()}\n{bindings}\n    {match.group(4)}"

    updated = block_pattern.sub(update_block, source)
    missing = set(axis_for_action) - written
    if missing:
        raise ValueError("El archivo de FS25 no contiene las acciones de excavadora: " + ", ".join(sorted(missing)))
    look_pattern = re.compile(r'(<actionBinding\b(?=[^>]*\baction="AXIS_LOOK_(?:LEFTRIGHT|UPDOWN)_VEHICLE")[^>]*>)(.*?)(</actionBinding>)', re.DOTALL)
    updated = look_pattern.sub(lambda match: f"{match.group(1)}{binding_pattern.sub('', match.group(2))}{match.group(3)}", updated)
    if updated == source:
        raise ValueError("No se pudo preparar la asignación de ejes para FS25")
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    backup = target.with_name(f"inputBinding.xml.loky-backup-{timestamp}")
    suffix = 1
    while backup.exists():
        backup = target.with_name(f"inputBinding.xml.loky-backup-{timestamp}-{suffix}")
        suffix += 1
    backup.write_text(source, encoding="utf-8")
    temporary = target.with_name("inputBinding.xml.loky-tmp")
    temporary.write_text(updated, encoding="utf-8")
    os.replace(temporary, target)
    return {"file": str(target), "backup": str(backup), "devices": devices}


def save_config(value, base_rev=None, force=False):
    global CONFIG
    if not isinstance(value, dict) or not isinstance(value.get("profiles"), list):
        raise ValueError("La configuración no es válida")
    profiles = []
    for item in value["profiles"][:24]:
        if not isinstance(item, dict):
            continue
        profile = _profile(item.get("id", f"profile-{len(profiles)+1}"), item.get("name", "Perfil nuevo"), item.get("vehicle", "custom"), item.get("keys"), item.get("visible"), item.get("layout"))
        if not any(existing["id"] == profile["id"] for existing in profiles):
            profiles.append(profile)
    if not profiles:
        raise ValueError("Guarda al menos un perfil")
    clean = {"profiles": profiles, "schema": CONFIG_SCHEMA}
    with CONFIG_LOCK:
        if base_rev is not None and not force and base_rev != CONFIG_REV:
            raise ConfigConflict("La configuración cambió desde que abriste el panel (probablemente desde el móvil).")
        # Las posiciones de los botones las gestiona el móvil: el panel de PC no debe pisarlas con una copia vieja.
        old_layouts = {p["id"]: p["layout"] for p in CONFIG["profiles"]}
        for p in profiles:
            if p["id"] in old_layouts:
                p["layout"] = old_layouts[p["id"]]
        CONFIG_FILE.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        CONFIG = clean
        return _bump_rev()


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_int32), ("dy", ctypes.c_int32), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_uint16), ("wScan", ctypes.c_uint16), ("dwFlags", ctypes.c_uint32),
                ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16), ("wParamH", ctypes.c_uint16)]


class _INPUTUNION(ctypes.Union):
    # Debe incluir MOUSEINPUT: Windows exige que sizeof(INPUT) sea 40 bytes (64 bits) o 28 (32 bits).
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


_EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x6F}
_USER32 = None


def _send_key(key: str, down: bool):
    """Envía una tecla a Windows con scancode (FS25 lee scancodes, no solo códigos virtuales)."""
    global _USER32
    if os.name != "nt" or key not in KEYS:
        return
    if _USER32 is None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.MapVirtualKeyW.argtypes = [ctypes.c_uint, ctypes.c_uint]
        user32.MapVirtualKeyW.restype = ctypes.c_uint
        user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
        user32.SendInput.restype = ctypes.c_uint
        _USER32 = user32
    vk = KEYS[key]
    scan = _USER32.MapVirtualKeyW(vk, 0)  # MAPVK_VK_TO_VSC
    flags = 0x0008 if scan else 0          # KEYEVENTF_SCANCODE
    if vk in _EXTENDED_VKS:
        flags |= 0x0001                    # KEYEVENTF_EXTENDEDKEY
    if not down:
        flags |= 0x0002                    # KEYEVENTF_KEYUP
    inp = _INPUT(type=1)
    inp.ki = _KEYBDINPUT(0 if scan else vk, scan, flags, 0, 0)
    if _USER32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) != 1:
        raise OSError(ctypes.get_last_error(), "Windows no aceptó la entrada de teclado")


ACTIVE_COUNTS: dict[str, int] = {}


def key_down(key):
    """Pulsa una tecla o una combinación (p. ej. Ctrl+F); las teclas compartidas se cuentan."""
    with ACTIVE_LOCK:
        if key in ACTIVE_KEYS:
            return
        for part in key_parts(key):
            if ACTIVE_COUNTS.get(part, 0) == 0:
                _send_key(part, True)
            ACTIVE_COUNTS[part] = ACTIVE_COUNTS.get(part, 0) + 1
        ACTIVE_KEYS.add(key)


def key_up(key):
    with ACTIVE_LOCK:
        if key not in ACTIVE_KEYS:
            return
        ACTIVE_KEYS.discard(key)
        for part in reversed(key_parts(key)):
            remaining = ACTIVE_COUNTS.get(part, 0) - 1
            if remaining <= 0:
                ACTIVE_COUNTS.pop(part, None)
                try:
                    _send_key(part, False)
                except OSError:
                    pass
            else:
                ACTIVE_COUNTS[part] = remaining


def release_all():
    with ACTIVE_LOCK:
        for part in tuple(ACTIVE_COUNTS):
            try:
                _send_key(part, False)
            except OSError:
                pass
        ACTIVE_COUNTS.clear()
        ACTIVE_KEYS.clear()
    reset_pedal_axes()


def get_lan_ip():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


# Compact QR encoder for the local URL used here (QR version 4-L, mask 0).
def qr_svg(text, scale=8, border=4):
    data = text.encode("utf-8")
    if len(data) > 78:
        raise ValueError("La dirección es demasiado larga para el QR local")
    bits = [0, 1, 0, 0]
    bits += [(len(data) >> i) & 1 for i in range(7, -1, -1)]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, 640 - len(bits))
    while len(bits) % 8:
        bits.append(0)
    words = [sum(bits[i + j] << (7 - j) for j in range(8)) for i in range(0, len(bits), 8)]
    pads = [0xEC, 0x11]
    n = 0
    while len(words) < 80:
        words.append(pads[n % 2]); n += 1

    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x; log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]

    def mul(a, b):
        return 0 if a == 0 or b == 0 else exp[log[a] + log[b]]

    gen = [1]
    for i in range(20):
        nxt = [0] * (len(gen) + 1)
        for j, c in enumerate(gen):
            nxt[j] ^= c
            nxt[j + 1] ^= mul(c, exp[i])
        gen = nxt
    rem = words + [0] * 20
    for i in range(len(words)):
        factor = rem[i]
        if factor:
            for j, c in enumerate(gen):
                rem[i + j] ^= mul(c, factor)
    codewords = words + rem[-20:]
    data_bits = [(b >> i) & 1 for b in codewords for i in range(7, -1, -1)]

    size = 33
    matrix = [[None] * size for _ in range(size)]

    def finder(top, left):
        for dy in range(-1, 8):
            for dx in range(-1, 8):
                r, c = top + dy, left + dx
                if 0 <= r < size and 0 <= c < size:
                    dark = 0 <= dx <= 6 and 0 <= dy <= 6 and (dx in (0, 6) or dy in (0, 6) or (2 <= dx <= 4 and 2 <= dy <= 4))
                    matrix[r][c] = dark

    finder(0, 0); finder(0, size - 7); finder(size - 7, 0)
    for i in range(8, size - 8):
        matrix[6][i] = (i % 2 == 0)
        matrix[i][6] = (i % 2 == 0)
    for dy in range(-2, 3):
        for dx in range(-2, 3):
            matrix[size - 7 + dy][size - 7 + dx] = max(abs(dx), abs(dy)) != 1

    fmt_data = (0b01 << 3) | 0  # error correction L, mask 0
    rem_fmt = fmt_data << 10
    for i in range(14, 9, -1):
        if (rem_fmt >> i) & 1:
            rem_fmt ^= 0x537 << (i - 10)
    fmt = ((fmt_data << 10) | rem_fmt) ^ 0x5412
    for i in range(15):
        bit = ((fmt >> i) & 1) != 0
        if i < 6: matrix[i][8] = bit
        elif i < 8: matrix[i + 1][8] = bit
        elif i == 8: matrix[8][7] = bit
        else: matrix[8][14 - i] = bit
        if i < 8: matrix[8][size - 1 - i] = bit
        else: matrix[size - 15 + i][8] = bit
    matrix[size - 8][8] = True

    bit_i = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        for step in range(size):
            row = size - 1 - step if upward else step
            for dc in (0, 1):
                c = col - dc
                if matrix[row][c] is None:
                    bit = data_bits[bit_i] if bit_i < len(data_bits) else 0
                    bit_i += 1
                    matrix[row][c] = bool(bit ^ (1 if (row + c) % 2 == 0 else 0))
        upward = not upward
        col -= 2

    full = size + border * 2
    rects = []
    for r in range(size):
        for c in range(size):
            if matrix[r][c]:
                rects.append(f'<rect x="{(c + border) * scale}" y="{(r + border) * scale}" width="{scale}" height="{scale}"/>')
    pixels = full * scale
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {pixels} {pixels}" role="img" aria-label="QR para conectar Loky Control Simulator">'
            f'<rect width="100%" height="100%" fill="#fff"/><g fill="#10211b">{"".join(rects)}</g></svg>')


def ws_read_exact(sock, count, buffer):
    while len(buffer) < count:
        chunk = sock.recv(max(4096, count - len(buffer)))
        if not chunk:
            raise ConnectionError("Cliente desconectado")
        buffer.extend(chunk)
    out = bytes(buffer[:count])
    del buffer[:count]
    return out


def ws_send(sock, payload, opcode=1):
    length = len(payload)
    head = bytearray([0x80 | opcode])
    if length < 126:
        head.append(length)
    elif length < 65536:
        head.append(126); head.extend(struct.pack("!H", length))
    else:
        head.append(127); head.extend(struct.pack("!Q", length))
    sock.sendall(head + payload)


class Handler(BaseHTTPRequestHandler):
    server_version = "LokyControl/1.0"

    def log_message(self, fmt, *args):
        print("[HTTP] " + fmt % args)

    def send_bytes(self, body, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _loopback(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _query(self, parsed, name):
        return parse_qs(parsed.query).get(name, [""])[0]

    def _token_ok(self, parsed):
        token = self._query(parsed, "token")
        return bool(token) and secrets.compare_digest(token, TOKEN)

    def _authorized(self, parsed):
        """Desde la PC, o desde un móvil con el código del QR Y aprobado en la PC."""
        if self._loopback():
            return True
        return self._token_ok(parsed) and device_status(self._query(parsed, "device")) == "approved"

    _can_configure = _authorized

    def _host_ok(self):
        """Evita ataques de 'DNS rebinding': solo se acepta acceso por IP o localhost."""
        host = (self.headers.get("Host") or "").strip()
        name = host[1:].split("]")[0] if host.startswith("[") else (host.rsplit(":", 1)[0] if host.count(":") == 1 else host)
        if name.lower() == "localhost":
            return True
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            return False

    def _origin_ok(self):
        """Una página web externa no puede mandar órdenes a Loky desde el navegador de la PC."""
        origin = self.headers.get("Origin")
        return origin is None or urlparse(origin).netloc == (self.headers.get("Host") or "")

    def _json(self, payload, status=200):
        return self.send_bytes(json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def _read_json(self, limit):
        length = min(int(self.headers.get("Content-Length", "0") or 0), limit)
        data = json.loads(self.rfile.read(length) or b"{}")
        return data if isinstance(data, dict) else {}

    def _is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1", get_lan_ip())

    def do_GET(self):
        parsed = urlparse(self.path)
        if not self._host_ok():
            return self.send_bytes(b"Bad host", "text/plain", 400)
        if parsed.path in ("/api/info", "/qr.svg", "/api/status", "/api/devices", "/api/update/check", "/setup") and not self._is_local():
            return self.send_bytes(b"Only available on the PC running Loky.", "text/plain", 403)
        if parsed.path in ("/api/config", "/api/rev", "/api/background") and not self._authorized(parsed):
            return self._json({"error": "No autorizado. Escanea de nuevo el QR y aprueba el móvil en la PC.", "code": "unauthorized"}, 403)
        if parsed.path == "/api/pair/status":
            if not self._token_ok(parsed):
                return self._json({"error": "Código QR no válido", "code": "bad_token"}, 403)
            return self._json({"status": "approved" if self._loopback() else (device_status(self._query(parsed, "device")) or "unknown")})
        if parsed.path == "/api/devices":
            return self._json(devices_snapshot())
        if parsed.path == "/api/update/check":
            return self._json(check_for_update(force=self._query(parsed, "force") == "1"))
        if parsed.path == "/api/config":
            with CONFIG_LOCK:
                payload = {"vehicle_types": VEHICLE_TYPES, "actions": {a: {"label": v[0], "mode": v[1], "group": v[2]} for a, v in ACTIONS.items()}, "virtual_buttons": {a: {"label": v[0], "glyph": v[1], "group": v[3]} for a, v in PAD_BUTTONS.items()}, "keys": list(KEYS) + CHORD_KEYS, "default_visible": DEFAULT_VISIBLE, "default_keys": DEFAULT_KEYS, "vehicle_default_keys": VEHICLE_DEFAULT_KEYS, "profiles": CONFIG["profiles"], "analog_pedals": _GAMEPAD is not None, "virtual_gamepad": _GAMEPAD is not None, "analog_error": ANALOG_ERROR, "background": background_snapshot(), "rev": CONFIG_REV, "version": APP_VERSION, "frozen": IS_FROZEN}
            return self.send_bytes(json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8")
        if parsed.path == "/api/rev":
            return self.send_bytes(json.dumps({"rev": CONFIG_REV}).encode(), "application/json")
        if parsed.path == "/api/background":
            return self.send_bytes(json.dumps(background_snapshot(), ensure_ascii=False).encode(), "application/json; charset=utf-8")
        if parsed.path == "/api/info":
            return self.send_bytes(json.dumps({"token": TOKEN, "port": PORT, "ip": get_lan_ip()}).encode(), "application/json")
        if parsed.path == "/api/profiles/export":
            if not self._is_local():
                return self.send_bytes(b"Only available on the PC running Loky.", "text/plain", 403)
            with CONFIG_LOCK:
                payload = {"loky_export": 1, "version": APP_VERSION, "profiles": CONFIG["profiles"]}
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="loky-perfiles.json"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except OSError:
                pass
            return None
        if parsed.path == "/api/status":
            with CONNECTED_LOCK:
                client = CONNECTED_CLIENT
            return self.send_bytes(json.dumps({"connected": client is not None, "client": client or ""}).encode(), "application/json")
        if parsed.path == "/manifest.json":
            manifest = json.loads((_res("manifest.json")).read_text(encoding="utf-8"))
            manifest["start_url"] = f"/?token={TOKEN}" if self._token_ok(parsed) else "/"
            body = json.dumps(manifest).encode()
            return self.send_bytes(body, "application/manifest+json; charset=utf-8")
        if parsed.path == "/icon.svg":
            body = (_res("icon.svg")).read_bytes()
            return self.send_bytes(body, "image/svg+xml; charset=utf-8")
        if parsed.path == "/cab.svg":
            body = (_res("cab.svg")).read_bytes()
            return self.send_bytes(body, "image/svg+xml; charset=utf-8")
        if parsed.path.startswith("/background/preset/"):
            preset = parsed.path.rsplit("/", 1)[-1]
            if preset not in BACKGROUND_PRESETS:
                return self.send_bytes(b"Not found", "text/plain", 404)
            body = (_res(BACKGROUND_PRESETS[preset]["file"])).read_bytes()
            return self.send_bytes(body, "image/svg+xml; charset=utf-8")
        if parsed.path == "/background/custom":
            token = parse_qs(parsed.query).get("token", [""])[0]
            if not secrets.compare_digest(token, TOKEN):
                return self.send_bytes(b"Unauthorized", "text/plain", 403)
            with BACKGROUND_LOCK:
                ext = BACKGROUND_SETTINGS["ext"]
                image_path = DATA_DIR / f"loky-background-custom{ext}"
            try:
                body = image_path.read_bytes()
            except OSError:
                return self.send_bytes(b"Background not found", "text/plain", 404)
            return self.send_bytes(body, BACKGROUND_TYPES[ext])
        if parsed.path == "/qr.svg":
            url = f"http://{get_lan_ip()}:{PORT}/?token={TOKEN}"
            return self.send_bytes(qr_svg(url).encode(), "image/svg+xml; charset=utf-8")
        if parsed.path == "/ws":
            return self.handle_websocket(self._query(parsed, "token"), self._query(parsed, "device"))
        target = "setup.html" if parsed.path == "/setup" else "index.html"
        try:
            body = (_res(target)).read_bytes()
        except OSError:
            return self.send_bytes(b"Loky files missing", "text/plain", 404)
        if target == "index.html" and self._token_ok(parsed):
            # El enlace del manifest ya lleva el código: así el icono de inicio del móvil abre con él.
            body = body.replace(b'href="/manifest.json"', f'href="/manifest.json?token={TOKEN}"'.encode())
        return self.send_bytes(body, "text/html; charset=utf-8")

    def do_POST(self):
        parsed = urlparse(self.path)
        if not self._host_ok() or not self._origin_ok():
            return self._json({"error": "Solicitud no permitida"}, 403)
        if parsed.path == "/api/pair/request":
            if not self._token_ok(parsed):
                return self._json({"error": "Código QR no válido o renovado", "code": "bad_token"}, 403)
            if self._loopback():
                return self._json({"ok": True, "status": "approved"})
            try:
                data = self._read_json(2000)
                return self._json({"ok": True, "status": register_device(str(data.get("device", "")), str(data.get("name", "")), self.client_address[0])})
            except (ValueError, json.JSONDecodeError) as exc:
                return self._json({"error": str(exc)}, 400)
        if parsed.path in ("/api/devices/action", "/api/devices/settings", "/api/token/regenerate"):
            if not self._loopback():
                return self._json({"error": "Solo desde el panel de la PC"}, 403)
            try:
                data = self._read_json(2000)
                if parsed.path == "/api/devices/action":
                    result = device_action(str(data.get("id", "")), str(data.get("action", "")))
                elif parsed.path == "/api/devices/settings":
                    result = device_settings(bool(data.get("require_approval", True)))
                else:
                    result = regenerate_token()
                return self._json({"ok": True, **result, **devices_snapshot()})
            except (ValueError, json.JSONDecodeError, OSError) as exc:
                return self._json({"error": str(exc)}, 400)
        if parsed.path == "/api/fs25/excavator-iso":
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                return self.send_bytes(json.dumps({"error": "Ejecuta esta configuración desde el panel de la PC"}, ensure_ascii=False).encode(), "application/json", 403)
            try:
                result = configure_fs25_excavator_bindings()
                return self.send_bytes(json.dumps({"ok": True, **result}, ensure_ascii=False).encode(), "application/json")
            except (ValueError, OSError) as exc:
                return self.send_bytes(json.dumps({"error": str(exc)}, ensure_ascii=False).encode(), "application/json", 400)
        if parsed.path == "/api/fs25/sync-keys":
            if not self._can_configure(parsed):
                return self.send_bytes(json.dumps({"error": "Sincroniza las teclas desde el panel de esta PC"}, ensure_ascii=False).encode(), "application/json", 403)
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 20_000)
                data = json.loads(self.rfile.read(length))
                result = sync_all_profiles_from_fs25() if data.get("all") else sync_profile_keys_from_fs25(str(data.get("profile", "")))
                return self.send_bytes(json.dumps({"ok": True, **result}, ensure_ascii=False).encode(), "application/json")
            except (ValueError, json.JSONDecodeError, OSError) as exc:
                return self.send_bytes(json.dumps({"error": str(exc)}, ensure_ascii=False).encode(), "application/json", 400)
        if parsed.path in ("/api/background", "/api/background/upload"):
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                return self.send_bytes(b'{"error":"Configura fondos desde esta PC"}', "application/json", 403)
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 15 * 1024 * 1024:
                    raise ValueError("Tamaño de imagen no válido (máximo 10 MB)")
                data = json.loads(self.rfile.read(length))
                if parsed.path == "/api/background/upload":
                    settings = save_custom_background(data.get("name", ""), data.get("data", ""))
                else:
                    settings = save_background_preset(data.get("preset", ""))
                return self.send_bytes(json.dumps({"ok": True, **background_snapshot()}).encode(), "application/json")
            except (ValueError, json.JSONDecodeError, OSError) as exc:
                return self.send_bytes(json.dumps({"error": str(exc)}).encode(), "application/json", 400)
        if parsed.path == "/api/profiles/import":
            if not self._loopback():
                return self._json({"error": "Solo desde el panel de la PC"}, 403)
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 5_000_000)
                data = json.loads(self.rfile.read(length))
                incoming = data.get("profiles")
                mode = str(data.get("mode", "add"))
                if not isinstance(incoming, list) or not incoming:
                    raise ValueError("El archivo no contiene perfiles válidos")
                if mode == "replace":
                    merged = incoming
                else:
                    with CONFIG_LOCK:
                        current = deepcopy(CONFIG["profiles"])
                    existing_ids = {p.get("id") for p in current}
                    fixed = []
                    for raw in incoming:
                        if not isinstance(raw, dict):
                            continue
                        item = dict(raw)
                        if item.get("id") in existing_ids:
                            item["id"] = secrets.token_hex(8)
                        fixed.append(item)
                        existing_ids.add(item["id"])
                    merged = current + fixed
                rev = save_config({"profiles": merged[:24]}, force=True)
                return self._json({"ok": True, "imported": len(incoming), "rev": rev, **{"profiles": CONFIG["profiles"]}})
            except (ValueError, json.JSONDecodeError, OSError) as exc:
                return self._json({"error": str(exc)}, 400)
        if parsed.path == "/api/layout":
            if not self._authorized(parsed):
                return self.send_bytes('{"error":"Móvil no autorizado: escanea el QR y aprueba el móvil en la PC"}'.encode("utf-8"), "application/json", 403)
            try:
                length = min(int(self.headers.get("Content-Length", "0")), 20_000)
                data = json.loads(self.rfile.read(length))
                saved = save_profile_layout(str(data.get("profile", "")), data.get("layout"), data.get("visible"))
                return self.send_bytes(json.dumps({"ok": True, **saved}).encode(), "application/json")
            except (ValueError, json.JSONDecodeError, OSError) as exc:
                return self.send_bytes(json.dumps({"error": str(exc)}).encode(), "application/json", 400)
        if parsed.path in ("/api/update", "/api/update/apply"):
            if self.client_address[0] not in ("127.0.0.1", "::1"):
                return self.send_bytes(b'{"error":"Actualiza desde la PC"}', "application/json", 403)
            if parsed.path == "/api/update/apply":
                if not UPDATE_PENDING.is_file():
                    return self.send_bytes('{"error":"Primero carga el ZIP de actualización"}'.encode("utf-8"), "application/json", 409)
                response = self.send_bytes(b'{"ok":true,"restarting":true}', "application/json")
                threading.Timer(0.6, self.server.shutdown).start()
                return response
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 50 * 1024 * 1024:
                    raise ValueError("Tamaño de ZIP no válido (máximo 50 MB)")
                stage_update(self.rfile.read(length))
                return self.send_bytes(b'{"ok":true}', "application/json")
            except (ValueError, zipfile.BadZipFile, OSError) as exc:
                return self.send_bytes(json.dumps({"error": str(exc)}).encode(), "application/json", 400)
        if parsed.path != "/api/config":
            return self.send_bytes(b"Not found", "text/plain", 404)
        if not self._can_configure(parsed):
            return self.send_bytes(b"Configuring requires the pairing token (scan the QR again).", "text/plain", 403)
        try:
            length = min(int(self.headers.get("Content-Length", "0")), 100_000)
            data = json.loads(self.rfile.read(length))
            base_rev = data.get("base_rev") if isinstance(data, dict) else None
            rev = save_config(data, base_rev if isinstance(base_rev, int) else None, bool(data.get("force")) if isinstance(data, dict) else False)
            return self.send_bytes(json.dumps({"ok": True, "rev": rev}).encode(), "application/json")
        except ConfigConflict as exc:
            return self.send_bytes(json.dumps({"error": str(exc), "conflict": True, "rev": CONFIG_REV}, ensure_ascii=False).encode(), "application/json", 409)
        except (ValueError, json.JSONDecodeError, OSError) as exc:
            return self.send_bytes(json.dumps({"error": str(exc)}).encode(), "application/json", 400)

    def handle_websocket(self, token, device=""):
        global CONNECTED_CLIENT
        if not secrets.compare_digest(token, TOKEN):
            return self.send_bytes(b"Pair using the QR shown on the PC.", "text/plain", 403)
        local_client = self._loopback()
        if not local_client and device_status(device) != "approved":
            return self.send_bytes(b"This phone is not approved. Approve it in the PC panel.", "text/plain", 403)
        session_token, last_auth_check = TOKEN, time.monotonic()
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            return self.send_bytes(b"WebSocket required", "text/plain", 400)
        import base64, hashlib
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        profile_id = CONFIG["profiles"][0]["id"]
        held = {}
        pad_held = set()
        camera_held = set()
        buffer = bytearray()
        last_seen = time.monotonic()
        with CONNECTED_LOCK:
            CONNECTED_CLIENT = self.client_address[0]
        print(f"[MÓVIL] Control conectado desde {self.client_address[0]}")
        self.connection.settimeout(1.0)
        try:
            while True:
                try:
                    if time.monotonic() - last_auth_check > 1.0:
                        last_auth_check = time.monotonic()
                        if TOKEN != session_token or (not local_client and device_status(device) != "approved"):
                            print("[MÓVIL] Acceso revocado; desconectando el móvil")
                            break
                    head = ws_read_exact(self.connection, 2, buffer)
                    opcode = head[0] & 0x0F
                    masked = (head[1] & 0x80) != 0
                    length = head[1] & 0x7F
                    if length == 126: length = struct.unpack("!H", ws_read_exact(self.connection, 2, buffer))[0]
                    elif length == 127: length = struct.unpack("!Q", ws_read_exact(self.connection, 8, buffer))[0]
                    if length > 65536:
                        raise ConnectionError("Mensaje demasiado grande")
                    mask = ws_read_exact(self.connection, 4, buffer) if masked else b""
                    payload = bytearray(ws_read_exact(self.connection, length, buffer))
                    if masked:
                        for i in range(length): payload[i] ^= mask[i % 4]
                    if opcode == 8:
                        break
                    if opcode == 9:
                        ws_send(self.connection, payload, 10); continue
                    if opcode != 1:
                        continue
                    last_seen = time.monotonic()
                    try: msg = json.loads(payload.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError): continue
                    if msg.get("type") == "camera":
                        try:
                            x = max(-1.0, min(1.0, float(msg.get("x", 0))))
                            y = max(-1.0, min(1.0, float(msg.get("y", 0))))
                        except (TypeError, ValueError):
                            continue
                        with CONFIG_LOCK:
                            look_keys = VEHICLE_CAMERA_LOOK_KEYS.get(find_profile(profile_id)["vehicle"], CAMERA_LOOK_KEYS)
                        wanted = set()
                        if x <= -0.18: wanted.add(look_keys["left"])
                        elif x >= 0.18: wanted.add(look_keys["right"])
                        if y >= 0.18: wanted.add(look_keys["up"])
                        elif y <= -0.18: wanted.add(look_keys["down"])
                        for camera_key in camera_held - wanted:
                            if camera_key not in held.values():
                                try: key_up(camera_key)
                                except OSError as exc: print(f"[VISTA] {exc}")
                        for camera_key in wanted - camera_held:
                            if camera_key not in held.values():
                                try: key_down(camera_key)
                                except OSError as exc: print(f"[VISTA] {exc}")
                        camera_held = wanted
                        continue
                    if msg.get("type") == "stick":
                        stick = msg.get("stick")
                        if stick not in ("left", "right"):
                            continue
                        try:
                            x = max(-1.0, min(1.0, float(msg.get("x", 0))))
                            y = max(-1.0, min(1.0, float(msg.get("y", 0))))
                        except (TypeError, ValueError):
                            continue
                        with CONFIG_LOCK:
                            selected = find_profile(profile_id)
                            stick_id = ("padStick" if stick == "left" else "padStickRight") if selected["vehicle"] == "controller" else "stickLeft" if stick == "left" else "stickRight"
                            if stick_id not in selected["visible"]:
                                x = y = 0.0
                        if _GAMEPAD is not None:
                            try: set_stick_axes(stick, x, y)
                            except Exception as exc: print(f"[JOYSTICK] {exc}")
                        continue
                    if msg.get("type") == "pad":
                        action, state = msg.get("action"), msg.get("state")
                        if action not in PAD_BUTTONS or state not in ("down", "up") or _GAMEPAD is None:
                            continue
                        with CONFIG_LOCK:
                            selected = find_profile(profile_id)
                            allowed = selected["vehicle"] == "controller" and action in selected["visible"]
                        if not allowed:
                            continue
                        if state == "down" and action not in pad_held:
                            try:
                                set_pad_button(action, True)
                                pad_held.add(action)
                            except Exception as exc: print(f"[MANDO] {exc}")
                        elif state == "up" and action in pad_held:
                            try: set_pad_button(action, False)
                            except Exception as exc: print(f"[MANDO] {exc}")
                            pad_held.discard(action)
                        continue
                    if msg.get("type") == "tracks":
                        try:
                            left, right = float(msg.get("left", 0)), float(msg.get("right", 0))
                        except (TypeError, ValueError):
                            continue
                        with CONFIG_LOCK:
                            selected = find_profile(profile_id)
                            is_excavator = selected["vehicle"] == "excavator"
                            allow_left = is_excavator and "trackLeft" in selected["visible"]
                            allow_right = is_excavator and "trackRight" in selected["visible"]
                            track_keys = dict(selected["keys"])
                        if not allow_left: left = 0.0
                        if not allow_right: right = 0.0
                        throttle, steer = track_mix(left, right)
                        wanted = {}
                        if steer <= -0.2: wanted["trkSteerLeft"] = track_keys["steerLeft"]
                        elif steer >= 0.2: wanted["trkSteerRight"] = track_keys["steerRight"]
                        if _GAMEPAD is not None:
                            try:
                                set_pedal_axis("accelerate", max(throttle, 0.0))
                                set_pedal_axis("brake", max(-throttle, 0.0))
                            except Exception as exc: print(f"[ORUGAS] {exc}")
                        elif throttle >= 0.1: wanted["trkAccelerate"] = track_keys["accelerate"]
                        elif throttle <= -0.1: wanted["trkBrake"] = track_keys["brake"]
                        for name in ("trkSteerLeft", "trkSteerRight", "trkAccelerate", "trkBrake"):
                            if name in held and name not in wanted:
                                old_key = held.pop(name)
                                if old_key not in held.values() and old_key not in camera_held:
                                    try: key_up(old_key)
                                    except OSError as exc: print(f"[TECLADO] {exc}")
                        for name, key_name in wanted.items():
                            if name not in held:
                                held[name] = key_name
                                try: key_down(key_name)
                                except OSError as exc: print(f"[TECLADO] {exc}")
                        continue
                    if msg.get("type") == "appBack":
                        state = msg.get("state")
                        if state == "down" and "__appBack" not in held:
                            held["__appBack"] = "Escape"
                            try: key_down("Escape")
                            except OSError as exc: print(f"[TECLADO] {exc}")
                        elif state == "up" and "__appBack" in held:
                            key_name = held.pop("__appBack")
                            if key_name not in held.values() and key_name not in camera_held:
                                try: key_up(key_name)
                                except OSError as exc: print(f"[TECLADO] {exc}")
                        continue
                    if msg.get("type") == "axis":
                        action = msg.get("action")
                        if action == "steer":
                            try: value = max(-1.0, min(1.0, float(msg.get("value", 0))))
                            except (TypeError, ValueError): continue
                            with CONFIG_LOCK:
                                selected_profile = find_profile(profile_id)
                                if value < 0 and "steerLeft" not in selected_profile["visible"]:
                                    value = 0.0
                                elif value > 0 and "steerRight" not in selected_profile["visible"]:
                                    value = 0.0
                                steering_keys = selected_profile["keys"]
                                steering_visible = selected_profile["visible"]
                                steering_vehicle = selected_profile["vehicle"]
                            if _GAMEPAD is not None and steering_vehicle not in KEYBOARD_ONLY_STEERING_VEHICLES:
                                try: set_steering_axis(value)
                                except Exception as exc: print(f"[DIRECCIÓN] {exc}")
                            else:
                                wanted = "steerLeft" if value < -0.05 else "steerRight" if value > 0.05 else None
                                if wanted and wanted not in steering_visible:
                                    wanted = None
                                for direction in ("steerLeft", "steerRight"):
                                    if direction in held and direction != wanted:
                                        old_key = held.pop(direction)
                                        if old_key not in held.values() and old_key not in camera_held:
                                            try: key_up(old_key)
                                            except OSError as exc: print(f"[TECLADO] {exc}")
                                if wanted and wanted not in held:
                                    key_name = steering_keys[wanted]
                                    held[wanted] = key_name
                                    try: key_down(key_name)
                                    except OSError as exc: print(f"[TECLADO] {exc}")
                            continue
                        if action not in ("accelerate", "brake"):
                            continue
                        try: value = max(0.0, min(1.0, float(msg.get("value", 0))))
                        except (TypeError, ValueError): continue
                        with CONFIG_LOCK:
                            selected_profile = find_profile(profile_id)
                            if action not in selected_profile["visible"]:
                                value = 0.0
                            key_name = selected_profile["keys"][action]
                        if _GAMEPAD is not None:
                            try: set_pedal_axis(action, value)
                            except Exception as exc: print(f"[PEDALES] {exc}")
                        elif value >= 0.04 and action not in held:
                            held[action] = key_name
                            try: key_down(key_name)
                            except OSError as exc: print(f"[TECLADO] {exc}")
                        elif value < 0.04 and action in held:
                            key_name = held.pop(action)
                            if key_name not in held.values() and key_name not in camera_held:
                                try: key_up(key_name)
                                except OSError as exc: print(f"[TECLADO] {exc}")
                        continue
                    if msg.get("type") == "profile":
                        for key_name in set(held.values()):
                            try: key_up(key_name)
                            except OSError: pass
                        held.clear()
                        for camera_key in camera_held:
                            try: key_up(camera_key)
                            except OSError: pass
                        camera_held.clear()
                        for pad_action in tuple(pad_held):
                            try: set_pad_button(pad_action, False)
                            except Exception: pass
                        pad_held.clear()
                        with CONFIG_LOCK:
                            if any(item["id"] == msg.get("profile") for item in CONFIG["profiles"]):
                                profile_id = msg["profile"]
                        reset_pedal_axes()
                        continue
                    action = msg.get("action")
                    state = msg.get("state")
                    if action not in ACTIONS or state not in ("down", "up"):
                        continue
                    if state == "down" and action not in held:
                        with CONFIG_LOCK:
                            selected_profile = find_profile(profile_id)
                            if action not in selected_profile["visible"]:
                                continue
                            key_name = selected_profile["keys"][action]
                        held[action] = key_name
                        if _GAMEPAD is not None and action in ("accelerate", "brake"):
                            try: set_pedal_axis(action, 1.0)
                            except Exception as exc: print(f"[PEDALES] {exc}")
                        elif _GAMEPAD is not None and action in ("steerLeft", "steerRight"):
                            try: set_steering_axis(-1.0 if action == "steerLeft" else 1.0)
                            except Exception as exc: print(f"[DIRECCIÓN] {exc}")
                        else:
                            try: key_down(key_name)
                            except OSError as exc: print(f"[TECLADO] {exc}")
                    elif state == "up" and action in held:
                        key_name = held.pop(action)
                        # Only release the key if no other held action uses it.
                        if _GAMEPAD is not None and action in ("accelerate", "brake"):
                            try: set_pedal_axis(action, 0.0)
                            except Exception as exc: print(f"[PEDALES] {exc}")
                        elif _GAMEPAD is not None and action in ("steerLeft", "steerRight"):
                            remaining = -1.0 if "steerLeft" in held else 1.0 if "steerRight" in held else 0.0
                            try: set_steering_axis(remaining)
                            except Exception as exc: print(f"[DIRECCIÓN] {exc}")
                        elif key_name not in held.values() and key_name not in camera_held:
                            try: key_up(key_name)
                            except OSError as exc: print(f"[TECLADO] {exc}")
                except socket.timeout:
                    if time.monotonic() - last_seen > 12:
                        break
        except (OSError, ConnectionError) as exc:
            if not isinstance(exc, ConnectionError): print(f"[MÓVIL] {exc}")
        finally:
            with CONNECTED_LOCK:
                CONNECTED_CLIENT = None
            for key_name in set(held.values()):
                try: key_up(key_name)
                except OSError: pass
            for camera_key in camera_held:
                try: key_up(camera_key)
                except OSError: pass
            for pad_action in tuple(pad_held):
                try: set_pad_button(pad_action, False)
                except Exception: pass
            reset_pedal_axes()
            print("[MÓVIL] Control desconectado; teclas liberadas")


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    panel_url = f"http://127.0.0.1:{PORT}/setup"
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        try:  # ¿ya hay otra copia de Loky abierta? Entonces solo mostramos su panel.
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/status", timeout=2) as response:
                if "connected" in json.loads(response.read(2000)):
                    print("Loky ya está abierto: abriendo su panel.")
                    webbrowser.open(panel_url)
                    return
        except Exception:
            pass
        print(f"No pude abrir el puerto {PORT}: {exc}")
        input("Presiona Enter para cerrar…")
        return
    server.daemon_threads = True
    ip = get_lan_ip()
    print("=" * 62)
    print(f" LOKY CONTROL v{APP_VERSION}")
    print(f" Configurar desde esta PC: {panel_url}")
    print(f" Móvil (misma Wi-Fi):     http://{ip}:{PORT}/")
    print(" Escanea el QR desde el panel para conectar rápidamente.")
    print(f" Tus datos: {DATA_DIR}")
    print(" Mantén esta ventana abierta mientras juegas. Ctrl+C para salir.")
    print("=" * 62)
    if IS_FROZEN and "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(panel_url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrando Loky…")
    finally:
        release_all()
        server.server_close()


if __name__ == "__main__":
    main()
