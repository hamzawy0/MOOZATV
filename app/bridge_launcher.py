"""
MOOZATV — Embedded Headless Bridge Engine.
Runs CNCVerse Bridge's Ktor/CloudStream server completely headlessly using the
bundled JVM (jvm.dll) + HeadlessBridge.jar inside a hidden child process of
MOOZATV itself (`moozatv.exe --bridge` or `python moozatv.py --bridge`).
No external GUI window or separate app launch required!
"""
from __future__ import annotations

import atexit
import ctypes
import glob
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import requests

from app.plugin_diagnostics import repair_desktop_plugins

_bridge_proc: subprocess.Popen | None = None
_bridge_port: int = 18080


def _pick_free_port(start: int = 18080) -> int:
    for port in range(start, start + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return start


def get_bridge_url() -> str:
    return f"http://127.0.0.1:{_bridge_port}"


def _base_dirs() -> list[Path]:
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).parent)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            dirs.append(Path(meipass))
    else:
        dirs.append(Path(__file__).resolve().parent.parent)
    return dirs


def find_bridge_runtime() -> Path | None:
    """Locate the bundled JVM + Bridge JARs directory."""
    candidates: list[Path] = []
    for d in _base_dirs():
        candidates.extend([
            d / "CNCVerse Bridge",
            d / "bridge_runtime",
            d / "_internal" / "CNCVerse Bridge",
        ])
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    candidates.extend([
        Path(pf) / "CNCVerse Bridge",
        Path(pf86) / "CNCVerse Bridge",
    ])
    for c in candidates:
        if (c / "runtime" / "bin" / "server" / "jvm.dll").is_file() and (c / "app").is_dir():
            return c
    return None


def find_headless_jar() -> Path | None:
    for d in _base_dirs():
        for p in (
            d / "assets" / "HeadlessBridge.jar",
            d / "_internal" / "assets" / "HeadlessBridge.jar",
            d / "HeadlessBridge.jar",
        ):
            if p.is_file():
                return p
    return None


def is_bridge_alive(base_url: str = "http://127.0.0.1:8080") -> bool:
    try:
        r = requests.get(f"{base_url.rstrip('/')}/manifest.json", timeout=1.5)
        return r.status_code == 200
    except Exception:
        return False


def stop_embedded_bridge():
    """Terminate the embedded headless bridge subprocess cleanly."""
    global _bridge_proc
    if _bridge_proc is not None:
        try:
            if _bridge_proc.poll() is None:
                _bridge_proc.terminate()
                _bridge_proc.wait(timeout=3)
        except Exception:
            try:
                _bridge_proc.kill()
            except Exception:
                pass
        _bridge_proc = None


atexit.register(stop_embedded_bridge)


def ensure_bridge_running(base_url: str | None = None, wait_seconds: float = 25.0) -> bool:
    """Ensure the embedded headless bridge server is running on a dedicated free port."""
    global _bridge_proc, _bridge_port
    if _bridge_proc is not None and _bridge_proc.poll() is None and is_bridge_alive(get_bridge_url()):
        return True

    if _bridge_proc is None or _bridge_proc.poll() is not None:
        if not find_bridge_runtime() or not find_headless_jar():
            return False
        _bridge_port = _pick_free_port(18080)
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--bridge", f"--port={_bridge_port}"]
            cwd = str(Path(sys.executable).parent)
        else:
            root = Path(__file__).resolve().parent.parent
            cmd = [sys.executable, str(root / "moozatv.py"), "--bridge", f"--port={_bridge_port}"]
            cwd = str(root)

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        try:
            _bridge_proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                creationflags=creationflags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            return False

    target_url = get_bridge_url()
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if is_bridge_alive(target_url):
            return True
        if _bridge_proc is not None and _bridge_proc.poll() is not None:
            break
        time.sleep(0.4)
    return False


def restart_embedded_bridge(base_url: str | None = None) -> bool:
    """Restart the embedded headless bridge (used after adding/removing plugins)."""
    stop_embedded_bridge()
    time.sleep(0.5)
    return ensure_bridge_running(wait_seconds=25.0)


def run_headless_bridge_forever():
    """Entry point when launched with `--bridge`: loads jvm.dll + HeadlessBridge.jar."""
    bridge_dir = find_bridge_runtime()
    jar_path = find_headless_jar()
    if not bridge_dir or not jar_path:
        sys.exit(1)

    port = 18080
    for arg in sys.argv:
        if arg.startswith("--port="):
            try:
                port = int(arg.split("=", 1)[1])
            except ValueError:
                pass

    # Seed default CloudStream repositories on first run if no repos.txt exists
    cnc_dir = Path.home() / ".cncverse"
    repos_file = cnc_dir / "repos.txt"
    if not repos_file.exists():
        cnc_dir.mkdir(parents=True, exist_ok=True)
        repos_file.write_text(
            "https://raw.githubusercontent.com/Abodabodd/re-3arabi/refs/heads/main/repo.json\n"
            "https://raw.githubusercontent.com/mehdigm4life/mehdigm-stream/main/Mehdi.json\n",
            encoding="utf-8",
        )

    # Repair mismatched .cs3 manifests & prune missing plugin entries before loading JVM
    try:
        repair_desktop_plugins()
    except Exception:
        pass

    bin_dir = bridge_dir / "runtime" / "bin"
    srv_dir = bin_dir / "server"
    os.add_dll_directory(str(bin_dir))
    os.add_dll_directory(str(srv_dir))
    jvm = ctypes.CDLL(str(srv_dir / "jvm.dll"))

    jars = [str(jar_path)] + glob.glob(str(bridge_dir / "app" / "*.jar"))
    cp = ";".join(jars)

    class JavaVMOption(ctypes.Structure):
        _fields_ = [("optionString", ctypes.c_char_p), ("extraInfo", ctypes.c_void_p)]

    class JavaVMInitArgs(ctypes.Structure):
        _fields_ = [
            ("version", ctypes.c_int),
            ("nOptions", ctypes.c_int),
            ("options", ctypes.POINTER(JavaVMOption)),
            ("ignoreUnrecognized", ctypes.c_ubyte),
        ]

    opts = (JavaVMOption * 6)(
        JavaVMOption(f"-Djava.class.path={cp}".encode("utf-8"), None),
        JavaVMOption(f"-Dmoozatv.port={port}".encode("utf-8"), None),
        JavaVMOption(b"-Xmx1024m", None),
        JavaVMOption(b"-XX:+UnlockDiagnosticVMOptions", None),
        JavaVMOption(b"-XX:-BytecodeVerificationLocal", None),
        JavaVMOption(b"-XX:-BytecodeVerificationRemote", None),
    )
    args = JavaVMInitArgs(0x00010008, 6, opts, 1)
    pvm = ctypes.c_void_p()
    penv = ctypes.c_void_p()
    if jvm.JNI_CreateJavaVM(ctypes.byref(pvm), ctypes.byref(penv), ctypes.byref(args)) != 0:
        sys.exit(2)

    vtable = ctypes.cast(ctypes.cast(penv, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    FindClass = ctypes.WINFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)(vtable[6])
    GetStaticMethodID = ctypes.WINFUNCTYPE(
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p
    )(vtable[113])
    CallStaticVoidMethodA = ctypes.WINFUNCTYPE(
        None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)
    )(vtable[143])

    cls = FindClass(penv, b"HeadlessBridge")
    mid = GetStaticMethodID(penv, cls, b"main", b"([Ljava/lang/String;)V")
    CallStaticVoidMethodA(penv, cls, mid, (ctypes.c_uint64 * 1)(0))

    # Keep process alive while Ktor CIO server runs on JVM threads
    while True:
        time.sleep(60)
