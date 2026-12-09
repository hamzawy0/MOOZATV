"""
MOOZATV — Desktop Plugin Compatibility Scanner & Auto-Repair Utility.
1. Automatically repairs broken .cs3 manifest.json `pluginClassName` mismatches
   (e.g. TopCinema / EgyDead / Anime4Up / AnimeWitcher repackaged plugins) by
   checking converted *-jvm5.jar / DEX class definitions, and prunes stale entries
   from installed_plugins.json.
2. Parses ~/.cncverse_bridge/app.log & .cs3 DEX bytecode to surface honest, clear
   red diagnostic messages for plugins requiring Android-only APIs or reporting
   runtime load errors.
"""
from __future__ import annotations

import json
import re
import struct
import zipfile
from pathlib import Path

_BRIDGE_DIR = Path.home() / ".cncverse_bridge"
_INSTALLED_FILE = _BRIDGE_DIR / "installed_plugins.json"
_PLUGINS_DIR = _BRIDGE_DIR / "plugins"
_LOG_FILE = _BRIDGE_DIR / "app.log"


def _read_uleb128(buf: bytes, off: int) -> tuple[int, int]:
    res = 0
    shift = 0
    while off < len(buf):
        b = buf[off]
        off += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return res, off


def _dex_defined_class_names(dex: bytes) -> list[str]:
    """Read actual defined class names (com.pkg.Class) from DEX class_defs table."""
    if len(dex) < 0x70 or not dex.startswith(b"dex\n"):
        return []
    try:
        string_ids_size, string_ids_off = struct.unpack_from("<II", dex, 0x38)
        type_ids_size, type_ids_off = struct.unpack_from("<II", dex, 0x40)
        class_defs_size, class_defs_off = struct.unpack_from("<II", dex, 0x60)

        def get_string(idx: int) -> str:
            if idx >= string_ids_size:
                return ""
            (sdata_off,) = struct.unpack_from("<I", dex, string_ids_off + idx * 4)
            _, cur = _read_uleb128(dex, sdata_off)
            end = dex.find(b"\x00", cur)
            return dex[cur:end].decode("utf-8", errors="ignore") if end > cur else ""

        def get_type(idx: int) -> str:
            if idx >= type_ids_size:
                return ""
            (str_idx,) = struct.unpack_from("<I", dex, type_ids_off + idx * 4)
            return get_string(str_idx)

        classes: list[str] = []
        for i in range(class_defs_size):
            (type_idx,) = struct.unpack_from("<I", dex, class_defs_off + i * 32)
            desc = get_type(type_idx)
            if desc.startswith("L") and desc.endswith(";"):
                classes.append(desc[1:-1].replace("/", "."))
        return classes
    except Exception:
        return []


def _find_plugin_classes(cs3_path: Path, dex: bytes) -> list[str]:
    """Find candidate top-level *Plugin classes using jvm5.jar if available, else DEX class_defs."""
    jar = cs3_path.with_name(f"{cs3_path.stem}-jvm5.jar")
    if jar.is_file():
        try:
            with zipfile.ZipFile(jar, "r") as zj:
                clss = [
                    n[:-6].replace("/", ".")
                    for n in zj.namelist()
                    if n.endswith("Plugin.class") and "$" not in n
                ]
                if clss:
                    return clss
        except Exception:
            pass
    return [
        c for c in _dex_defined_class_names(dex)
        if c.endswith("Plugin") and "$" not in c
        and not c.startswith(("com.lagradost.", "androidx.", "android."))
    ]


def fix_single_cs3_manifest(cs3_path: Path) -> str | None:
    """Ensure manifest.json pluginClassName matches the actual *Plugin class."""
    if not cs3_path.is_file():
        return None
    try:
        entries_data: dict[str, bytes] = {}
        with zipfile.ZipFile(cs3_path, "r") as zin:
            names = zin.namelist()
            if "manifest.json" not in names or "classes.dex" not in names:
                return None
            man = json.loads(zin.read("manifest.json").decode("utf-8", errors="ignore"))
            cls_name = str(man.get("pluginClassName") or "").strip()
            if not cls_name:
                return None
            dex = zin.read("classes.dex")
            plugin_classes = _find_plugin_classes(cs3_path, dex)
            if not plugin_classes or cls_name in plugin_classes:
                return None

            pkg_prefix = cls_name.rsplit(".", 1)[0] if "." in cls_name else ""
            real_cls = next((c for c in plugin_classes if pkg_prefix and c.startswith(pkg_prefix)), plugin_classes[0])
            if real_cls == cls_name:
                return None

            man["pluginClassName"] = real_cls
            new_man_bytes = json.dumps(man, ensure_ascii=False).encode("utf-8")
            for item in zin.infolist():
                entries_data[item.filename] = (
                    new_man_bytes if item.filename == "manifest.json" else zin.read(item.filename)
                )

        tmp_path = cs3_path.with_suffix(".cs3.tmp")
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for fname, data in entries_data.items():
                zout.writestr(fname, data)
        tmp_path.replace(cs3_path)

        jvm_jar = cs3_path.with_name(f"{cs3_path.stem}-jvm5.jar")
        if jvm_jar.exists():
            try:
                jvm_jar.unlink()
            except Exception:
                pass
        return f"{man.get('name', cs3_path.stem)} ({real_cls})"
    except Exception:
        return None


def repair_desktop_plugins() -> dict[str, object]:
    """Repair mismatched .cs3 manifests and prune phantom entries missing from disk."""
    repaired: list[str] = []
    pruned: int = 0

    if _PLUGINS_DIR.is_dir():
        for cs3 in sorted(_PLUGINS_DIR.glob("*.cs3")):
            res = fix_single_cs3_manifest(cs3)
            if res:
                repaired.append(res)

    if _INSTALLED_FILE.is_file():
        try:
            raw = json.loads(_INSTALLED_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                kept = []
                for entry in raw:
                    lp = entry.get("localPath", "")
                    if lp and Path(lp).is_file():
                        kept.append(entry)
                    else:
                        pruned += 1
                if pruned > 0:
                    _INSTALLED_FILE.write_text(
                        json.dumps(kept, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
        except Exception:
            pass

    return {"repaired": repaired, "pruned": pruned}


def _scan_cs3_android_apis(cs3_path: Path) -> str | None:
    """Return an explicit Android-only incompatibility reason when DEX uses unsupported OS hooks."""
    if not cs3_path.is_file():
        return None
    try:
        with zipfile.ZipFile(cs3_path, "r") as z:
            if "classes.dex" not in z.namelist():
                return None
            dex = z.read("classes.dex")
    except Exception:
        return None

    reasons: list[str] = []
    if b"ActivityLifecycleCallbacks" in dex or b"OnSharedPreferenceChangeListener" in dex:
        reasons.append("Needs CommonActivity / ActivityLifecycleCallbacks (Android app only)")
    if b"android/webkit/WebView" in dex and b"GatewaySolver" in dex:
        reasons.append("Requires Android WebView gateway solver")

    if reasons:
        return "Can't run on desktop: " + " • ".join(reasons)
    return None


def get_desktop_diagnostics(installed: dict[str, dict]) -> dict[str, dict[str, str]]:
    """Return {normalized_name: {'severity': ..., 'message': ...}} from app.log + DEX scan."""
    diag: dict[str, dict[str, str]] = {}

    def norm(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (s or "").lower())

    # 1. Inspect runtime load errors ONLY from the latest Bridge boot session in app.log
    loaded_ok: set[str] = set()
    if _LOG_FILE.is_file():
        try:
            all_lines = _LOG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines()[-2000:]
            # Find start of the latest boot session (either startup banner or timestamp backwards jump)
            session_start = 0
            prev_ts = ""
            for idx, ln in enumerate(all_lines):
                if "Headless" in ln or "Starting CNCVerse" in ln or "Loading plugins from" in ln:
                    session_start = idx
                elif len(ln) >= 8 and ln[2] == ":" and ln[5] == ":" and ln[:8].replace(":", "").isdigit():
                    ts = ln[:8]
                    if prev_ts and ts < prev_ts:
                        session_start = idx
                    prev_ts = ts
            lines = all_lines[session_start:]

            for ln in lines:
                m_ok = re.search(r"Loaded '([^']+)' on desktop", ln)
                if m_ok:
                    ok_key = norm(re.sub(r"\([^)]*\)", "", m_ok.group(1).strip()) or m_ok.group(1).strip())
                    if ok_key:
                        loaded_ok.add(ok_key)
                        diag.pop(ok_key, None)

                m_fail = re.search(r"Failed to load '([^']+)':\s*(.+)$", ln)
                if m_fail:
                    pname = m_fail.group(1).strip()
                    err = m_fail.group(2).strip()
                    key = norm(re.sub(r"\([^)]*\)", "", pname) or pname)
                    if not key:
                        continue
                    if "ActivityLifecycleCallbacks" in err or "SharedPreferences" in err or "CommonActivity" in err:
                        diag[key] = {
                            "severity": "android_only",
                            "message": "Can't run on desktop: Needs Android Activity / CommonActivity",
                        }
                    elif "VerifyError" in err:
                        diag[key] = {
                            "severity": "fixable",
                            "message": "Desktop JVM VerifyError — Reload Engine in v2.1 fixes bytecode check",
                        }
                    elif "ClassNotFoundException" in err:
                        diag[key] = {
                            "severity": "fixable",
                            "message": "Manifest class mismatch — Click 'Fix Desktop Plugins' & Reload Engine",
                        }
                    else:
                        diag[key] = {
                            "severity": "error",
                            "message": f"Desktop load error: {err[:120]}",
                        }

                m_ssl = re.search(r"getMainPage section .* error \(([^)]+)\):\s*(.+)$", ln)
                if m_ssl:
                    pname, err = m_ssl.group(1).strip(), m_ssl.group(2).strip()
                    key = norm(pname)
                    if key and key not in diag and ("PKIX" in err or "Timed out" in err):
                        diag[key] = {
                            "severity": "warning",
                            "message": "Source unreachable / SSL certificate blocked on this network",
                        }
        except Exception:
            pass

    # 2. Scan installed .cs3 files directly ONLY if not already reported as Loaded cleanly in latest session
    for iname, entry in installed.items():
        lp = Path(str(entry.get("localPath") or ""))
        dname = str(entry.get("displayName") or iname)
        k_in = norm(iname)
        k_dn = norm(re.sub(r"\([^)]*\)", "", dname) or dname)

        if not lp.is_file():
            msg = "Missing .cs3 file on disk — Click 'Fix Desktop Plugins' or Reinstall"
            if k_in:
                diag[k_in] = {"severity": "fixable", "message": msg}
            if k_dn:
                diag[k_dn] = {"severity": "fixable", "message": msg}
            continue

        if k_in in loaded_ok or (k_dn and k_dn in loaded_ok):
            continue

        android_msg = _scan_cs3_android_apis(lp)
        if android_msg:
            if k_in and (k_in not in diag or diag[k_in]["severity"] != "error"):
                diag[k_in] = {"severity": "android_only", "message": android_msg}
            if k_dn and (k_dn not in diag or diag[k_dn]["severity"] != "error"):
                diag[k_dn] = {"severity": "android_only", "message": android_msg}

    return diag
