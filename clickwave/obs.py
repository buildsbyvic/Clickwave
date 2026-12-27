"""OBS setup check: is OBS going to hear the clicks?

Only looks, never changes anything: the list of running programs, the
version of obs64.exe, and the active OBS scene file (read-only). The sync
test also reads OBS's newest log, for the clip it just saved. OBS
writes that file when scenes change or it closes, so a source added a
moment ago can take a little while to show up.
"""

import configparser
import ctypes
import glob
import json
import os
import sys
from ctypes import wintypes

from .common import log

OBS_EXES = ("obs64.exe", "obs32.exe")
APP_CAPTURE = "wasapi_process_output_capture"
DESKTOP_CAPTURE = "wasapi_output_capture"
DEVICE_CAPTURE = "wasapi_input_capture"
MATCH_EXE = 2            # OBS "Window Match Priority": any window of the same program
OK, WARN, BAD, WAIT = "ok", "warn", "bad", "wait"


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


def processes():
    """{exe name lowercase: pid} for everything running."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    out = {}
    if not snap or snap == wintypes.HANDLE(-1).value:
        return out
    try:
        e = _PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.setdefault(e.szExeFile.lower(), e.th32ProcessID)
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    return out


def file_version(path):
    """(major, minor, patch) of an exe, or None."""
    try:
        v = ctypes.WinDLL("version")
        v.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
        size = v.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        v.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        v.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
        if not v.GetFileVersionInfoW(path, 0, size, buf):
            return None
        ptr, n = ctypes.c_void_p(), wintypes.UINT()
        if not v.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(n)):
            return None
        words = ctypes.cast(ptr, ctypes.POINTER(wintypes.DWORD))
        return words[2] >> 16, words[2] & 0xFFFF, words[3] >> 16
    except (OSError, ValueError):
        return None


def obs_dir():
    return os.path.join(os.environ.get("APPDATA") or "", "obs-studio")


def scene_file(folder=None):
    """The active scene collection's .json, else the newest one."""
    folder = folder or obs_dir()
    scenes = os.path.join(folder, "basic", "scenes")
    for ini in ("user.ini", "global.ini"):          # OBS 31+ keeps it in user.ini
        try:
            cp = configparser.ConfigParser(strict=False, interpolation=None)
            cp.read(os.path.join(folder, ini), encoding="utf-8-sig")
            name = cp.get("Basic", "SceneCollectionFile", fallback="")
            if name:
                path = os.path.join(scenes, name if name.endswith(".json") else name + ".json")
                if os.path.isfile(path):
                    return path
        except (configparser.Error, OSError, UnicodeDecodeError):
            pass
    files = glob.glob(os.path.join(scenes, "*.json"))
    return max(files, key=os.path.getmtime) if files else None


_read = (None, [])        # what the last scene file held, so it's only read again when OBS writes it


def read_sources(path):
    """[{id, name, muted, volume, settings}] from a scene file, global audio devices included."""
    global _read
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
    except (OSError, TypeError):
        return []
    if _read[0] != key:
        _read = (key, _read_sources(path))
    return [dict(s) for s in _read[1]]


def _read_sources(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError, TypeError):
        return []
    if not isinstance(data, dict):
        return []
    raw = [s for s in (data.get("sources") or []) if isinstance(s, dict)]
    raw += [v for k, v in data.items()
            if k.startswith(("DesktopAudioDevice", "AuxAudioDevice")) and isinstance(v, dict)]
    out = []
    for s in raw:
        settings = s.get("settings")
        vol, sync = s.get("volume", 1.0), s.get("sync", 0)
        out.append({"id": str(s.get("id", "")), "name": str(s.get("name", "")), "muted": bool(s.get("muted")),
                    "volume": float(vol) if isinstance(vol, (int, float)) else 1.0,
                    "sync": round(sync / 1e6) if isinstance(sync, (int, float)) else 0,      # ms
                    "settings": settings if isinstance(settings, dict) else {}})
    return out


def is_ours(s, exe="clickwave.exe"):
    """An app capture source that is pointed at Clickwave."""
    return s["id"] == APP_CAPTURE and str(s["settings"].get("window", "")).lower().endswith(exe)


def app_captured():
    """Is OBS set up to capture this window's sound? Then it has to stay where OBS can find it: OBS skips hidden
    windows (minimized is fine)."""
    path = scene_file()
    return bool(path) and any(is_ours(s) and not s["muted"] for s in read_sources(path))


def click_source(mode, cable=None, names=None):
    """{name, sync (ms), device_time} of the OBS source that carries the clicks, or None.
    device_time is None where the choice doesn't exist."""
    path = scene_file()
    sources = read_sources(path) if path else []
    if mode == "app":
        ours = [s for s in sources if is_ours(s)]
    else:
        ours = [s for s, _ in cable_sources(sources, names or {}, cable)]
    ours.sort(key=lambda s: (s["muted"], s["volume"] <= 0.001))
    if not ours:
        return None
    s = ours[0]
    return {"name": s["name"], "sync": s["sync"],
            "device_time": bool(s["settings"].get("use_device_timing")) if s["id"] == DEVICE_CAPTURE else None}


CABLE_FAMILIES = (("voicemeeter", "vaio"), ("cable", "vb-audio"))


def cable_family(name):
    """Which virtual cable a device name belongs to: "CABLE Input" and "CABLE Output" are one family."""
    low = (name or "").lower()
    return next((i for i, words in enumerate(CABLE_FAMILIES) if any(w in low for w in words)), None)


def cable_sources(sources, names, cable):
    """[(source, device name)] of the audio inputs that are the other end of our cable."""
    ours, family = [], cable_family(cable)
    for s in sources:
        name = names.get(str(s["settings"].get("device_id", ""))) if s["id"] == DEVICE_CAPTURE else None
        if cable_family(name) is not None and (family is None or cable_family(name) == family):
            ours.append((s, name))
    return ours


def judge_cable(sources, names, cable):
    """Is one of OBS's audio inputs the other end of our cable, and is it live?"""
    inputs = [s for s in sources if s["id"] == DEVICE_CAPTURE]
    fix = "Add an Audio Input Capture source and pick your virtual cable."
    if not inputs:
        return BAD, "OBS has no source for your cable", fix
    ours = cable_sources(sources, names, cable)
    if not ours:
        known = [n for n in (names.get(str(s["settings"].get("device_id", ""))) for s in inputs) if n]
        if not known:
            return WARN, "Couldn't tell which device OBS uses", f"Make sure '{inputs[0]['name']}' is set to your virtual cable."
        return BAD, "OBS isn't listening to your cable", f"It only has {known[0]}. {fix}"
    live = [(s, n) for s, n in ours if not s["muted"] and s["volume"] > 0.001]
    if not live:
        return BAD, f"'{ours[0][0]['name']}' is muted in OBS", "Unmute it in the Audio Mixer."
    if len(live) > 1 and len({n for _, n in live}) < len(live):
        return WARN, "Your cable is in OBS twice", "Viewers hear doubled clicks. Remove one of the two sources."
    return OK, f"OBS is listening to {live[0][1]}", ""


def judge(sources, mode, exe="clickwave.exe", cable=None, names=None):
    """(state, headline, how to fix) for how OBS is set up. Pure logic, no Windows calls."""
    if mode == "cable" and names:
        return judge_cable(sources, names, cable)
    if mode == "cable":
        found = [s for s in sources if s["id"] == DEVICE_CAPTURE and s["settings"].get("device_id") not in (None, "", "default")]
        if not found:
            return WARN, "No cable source in OBS", "Add an Audio Input Capture source and pick your virtual cable."
        if all(s["muted"] for s in found):
            return WARN, "Your audio input sources are muted", "Unmute the one that carries your clicks."
        return OK, "OBS has an audio input source", ""
    caps = [s for s in sources if s["id"] == APP_CAPTURE]
    mine = [s for s in caps if is_ours(s, exe)]
    if not mine:
        if caps:
            other = str(caps[0]["settings"].get("window", "")).rsplit(":", 1)[-1] or "nothing"
            return BAD, f"OBS is capturing {other}, not Clickwave", "Open that source and choose Clickwave.exe, or add another one."
        return BAD, "OBS has no source for Clickwave", "Add an Application Audio Capture source and choose Clickwave.exe."
    live = [s for s in mine if not s["muted"] and s["volume"] > 0.001]
    if not live:
        return BAD, f"'{mine[0]['name']}' is muted in OBS", "Unmute it in the Audio Mixer."
    old = [s for s in live if ":tktoplevel:" in str(s["settings"].get("window", "")).lower()
           and s["settings"].get("priority") != MATCH_EXE]
    if len(old) == len(live):
        return WARN, "OBS remembers the old Clickwave", (f"Open '{old[0]['name']}' in OBS and pick Clickwave.exe again. "
                                                         "You only do this once.")
    if len(live) > 1:
        return WARN, "Clickwave is in OBS twice", "Viewers hear doubled clicks. Remove one of the two sources."
    desktop = [s for s in sources if s["id"] == DESKTOP_CAPTURE and not s["muted"] and s["volume"] > 0.001]
    if desktop:
        return WARN, "Clicks may be doubled", (f"'{desktop[0]['name']}' can pick them up too. Mute it, or remove the "
                                               "Clickwave source and let that one do the job.")
    return OK, "OBS is capturing Clickwave", ""


def check(mode, engine_running, device_name, last_click_age, cable=None, names=None):
    """[(state, title, detail)] for the Stream page."""
    rows = []
    build = sys.getwindowsversion().build if sys.platform == "win32" else 0
    try:
        procs = processes()
    except OSError as e:
        log.warning("Process list failed: %s", e)
        procs = {}
    pid = next((procs[x] for x in OBS_EXES if x in procs), None)
    if pid is None:
        rows.append((WAIT, "OBS isn't open", "Open it to check the rest."))
    else:
        from .winutil import exe_of_pid
        path = exe_of_pid(pid)
        ver = file_version(path) if path else None
        if ver and ver[0] < 28 and mode == "app":
            rows.append((BAD, f"OBS {ver[0]}.{ver[1]} is too old", "Update to OBS 28 or newer."))
        else:
            rows.append((OK, "OBS is open" + (f" ({ver[0]}.{ver[1]})" if ver else ""), ""))
    if mode == "app" and build and build < 19041:
        rows.append((BAD, "Windows is too old for app capture", "Update Windows, or use a virtual cable."))
    path = scene_file()
    if path:
        rows.append(judge(read_sources(path), mode, cable=cable, names=names))
    elif pid is not None:
        rows.append((WARN, "Couldn't read your OBS scenes", "The rest of the check still works."))
    rows.append((OK, f"Playing on {device_name}", "") if device_name else
                (BAD, "No working output", "Pick another device under Settings."))
    if not engine_running:
        rows.append((WAIT, "Clickwave is stopped", "Press Start, then tap a key."))
    elif last_click_age is None:
        rows.append((WAIT, "Tap one of your keys", "This turns green when a click plays."))
    else:
        rows.append((OK, "Clicks are playing", ""))
    return rows
