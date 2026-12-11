"""
MOOZATV — IPTV Subscriptions Engine (Xtream Codes, M3U URL, Local M3U File, Stalker / MAC Portal).
Persists saved subscriptions in %LOCALAPPDATA%/MOOZATV/iptv_subscriptions.json and integrates
Live TV categories, VOD Movies, Series Seasons/Episodes, and Short EPG seamlessly.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import requests
from requests.adapters import HTTPAdapter

from app.history import get_app_data_dir

_HEADERS = {"User-Agent": "MOOZATV-IPTV/2.4 (Mozilla/5.0)"}

_HTTP = requests.Session()
_HTTP.headers.update(_HEADERS)
_ADAPTER = HTTPAdapter(pool_connections=20, pool_maxsize=20)
_HTTP.mount("http://", _ADAPTER)
_HTTP.mount("https://", _ADAPTER)

_EXTINF_ATTR_RE = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')


def _normalize_stream_url(url: str) -> str:
    """Fix malformed IPTV stream URLs such as https://host:80/... or http://host:443/..."""
    u = (url or "").strip()
    if not u or "://" not in u:
        return u
    try:
        p = urlparse(u)
        if p.scheme == "https" and p.port == 80:
            return "http://" + u[8:]
        if p.scheme == "http" and p.port == 443:
            return "https://" + u[7:]
    except Exception:
        pass
    return u


def normalize_server_url(server: str, port: str = "") -> str:
    """Build clean base http(s)://host[:port] URL."""
    s = (server or "").strip().rstrip("/")
    if not s:
        return ""
    if not s.startswith(("http://", "https://")):
        s = "http://" + s
    p = (port or "").strip().lstrip(":")
    if p:
        parsed = urlparse(s)
        host = parsed.hostname or parsed.netloc
        if host and f":{p}" not in parsed.netloc:
            s = f"{parsed.scheme}://{host}:{p}{parsed.path}"
    return s.rstrip("/")


def parse_xtream_get_url(url: str) -> dict | None:
    """Detect Xtream Codes get.php?username=...&password=... URLs and extract API credentials."""
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return None
    p = urlparse(raw)
    qs = parse_qs(p.query or "")
    user = (qs.get("username") or [""])[0].strip()
    pwd = (qs.get("password") or [""])[0].strip()
    if not user or not pwd:
        return None
    if "get.php" not in p.path.lower() and "player_api.php" not in p.path.lower():
        return None
    out_fmt = (qs.get("output") or ["auto"])[0].strip().lower()
    if out_fmt not in ("ts", "m3u8"):
        out_fmt = "auto"
    host = p.hostname or ""
    port = str(p.port or "")
    server = f"{p.scheme}://{host}" + (f":{port}" if port else "")
    return {
        "kind": "xtream",
        "server": server,
        "port": port,
        "username": user,
        "password": pwd,
        "stream_format": out_fmt,
    }


def parse_m3u_text(text: str, sub_id: str) -> tuple[list[dict], list[dict]]:
    """Parse M3U / M3U8 text into (categories_list, items_list)."""
    lines = text.splitlines()
    categories_map: dict[str, str] = {}
    items: list[dict] = []

    pending_attrs: dict[str, str] = {}
    pending_title = ""
    has_meta = False
    idx = 0

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXTINF"):
            has_meta = True
            pending_attrs = {k.lower(): v for k, v in _EXTINF_ATTR_RE.findall(line)}
            if "," in line:
                pending_title = line.rsplit(",", 1)[-1].strip()
            else:
                pending_title = pending_attrs.get("tvg-name", "")
            continue
        if line.startswith("#"):
            continue
        if "://" not in line:
            has_meta = False
            continue

        idx += 1
        title = pending_title or pending_attrs.get("tvg-name") or f"Channel {idx}"
        logo = pending_attrs.get("tvg-logo") or pending_attrs.get("logo") or ""
        group = pending_attrs.get("group-title") or "Live TV"
        tvg_id = pending_attrs.get("tvg-id") or ""
        cat_id = hashlib.md5(group.lower().encode("utf-8")).hexdigest()[:10]
        categories_map[cat_id] = group

        items.append({
            "id": f"iptv:{sub_id}:m3u:{idx}",
            "type": "tv",
            "name": title,
            "poster": logo,
            "releaseInfo": group,
            "category_id": cat_id,
            "category_name": group,
            "tvg_id": tvg_id,
            "stream_url": _normalize_stream_url(line),
            "_sub_id": sub_id,
        })
        pending_attrs = {}
        pending_title = ""
        has_meta = False

    cats = [{"category_id": cid, "category_name": cname} for cid, cname in categories_map.items()]
    return cats, items


class IPTVManager:
    """Thread-safe persistent IPTV Subscription & Stream/VOD Resolver."""

    def __init__(self):
        self._file = get_app_data_dir() / "iptv_subscriptions.json"
        self._cache_dir = get_app_data_dir() / "cache" / "iptv"
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._subs: list[dict[str, Any]] = []
        self._active_id: str = ""
        # Runtime cache keyed by sub_id
        self._live_cats: dict[str, list[dict]] = {}
        self._live_items: dict[str, list[dict]] = {}
        self._vod_cats: dict[str, list[dict]] = {}
        self._vod_items: dict[str, list[dict]] = {}
        self._series_cats: dict[str, list[dict]] = {}
        self._series_items: dict[str, list[dict]] = {}
        self._series_meta_cache: dict[str, dict] = {}
        self._epg_cache: dict[str, tuple[float, list[dict]]] = {}
        self._seeded_ids: set[str] = set()
        self._refreshing: set[str] = set()
        self._load()
        self._ensure_default_subscriptions()

    def _ensure_default_subscriptions(self):
        """Auto-seed built-in Oscar Land IPTV subscription once cleanly."""
        seed_id = "sub_oscar_tv_land"
        if seed_id in self._seeded_ids:
            return
        self._seeded_ids.add(seed_id)
        if not any(s.get("id") == seed_id for s in self._subs):
            entry = {
                "id": seed_id,
                "kind": "xtream",
                "name": "اوسكار لاند iptv",
                "server": "http://oscartvland.tv:80",
                "raw_server": "http://oscartvland.tv",
                "port": "80",
                "username": "eslam01000041422",
                "password": "01000041422eslam",
                "stream_format": "ts",
                "url": "http://oscartvland.tv:80/get.php?username=eslam01000041422&password=01000041422eslam&type=m3u_plus&output=ts",
                "file_path": "",
                "mac": "",
                "added_at": int(time.time()),
                "status_note": "Oscar TV Land (Live + Movies + Series)",
            }
            self._subs.append(entry)
            if not self._active_id:
                self._active_id = seed_id
        self._save()

    def _sub_cache_file(self, sub_id: str, section: str) -> Path:
        return self._cache_dir / f"{sub_id}_{section}.json"

    def _read_disk_cache(self, sub_id: str, section: str) -> tuple[float, list[dict], list[dict]] | None:
        p = self._sub_cache_file(sub_id, section)
        if not p.exists():
            return None
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return (float(raw.get("ts", 0)), list(raw.get("cats") or []), list(raw.get("items") or []))
        except Exception:
            pass
        return None

    def _write_disk_cache(self, sub_id: str, section: str, cats: list[dict], items: list[dict]):
        p = self._sub_cache_file(sub_id, section)
        try:
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps({"ts": time.time(), "cats": cats, "items": items}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except Exception:
            pass

    def _load(self):
        if self._file.exists():
            try:
                raw = json.loads(self._file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._subs = list(raw.get("subscriptions") or [])
                    self._active_id = str(raw.get("active_id") or "")
                    self._seeded_ids = set(raw.get("seeded_ids") or [])
            except Exception:
                self._subs = []
                self._active_id = ""
        if self._subs and not any(s.get("id") == self._active_id for s in self._subs):
            self._active_id = str(self._subs[0].get("id") or "")

    def _save(self):
        try:
            tmp = self._file.with_suffix(".tmp")
            payload = {
                "active_id": self._active_id,
                "seeded_ids": sorted(self._seeded_ids),
                "subscriptions": self._subs,
            }
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._file)
        except Exception:
            pass

    def list_subscriptions(self, include_disabled: bool = False) -> list[dict]:
        with self._lock:
            if include_disabled:
                return [dict(s) for s in self._subs]
            return [dict(s) for s in self._subs if s.get("enabled", True)]

    def is_subscription_enabled(self, sub_id: str) -> bool:
        with self._lock:
            for s in self._subs:
                if s.get("id") == sub_id:
                    return bool(s.get("enabled", True))
        return False

    def set_subscription_enabled(self, sub_id: str, enabled: bool) -> bool:
        with self._lock:
            target = None
            for s in self._subs:
                if s.get("id") == sub_id:
                    s["enabled"] = bool(enabled)
                    target = s
                    break
            if target is None:
                return False
            if enabled:
                if not self._active_id or not any(
                    x.get("id") == self._active_id and x.get("enabled", True) for x in self._subs
                ):
                    self._active_id = sub_id
            elif self._active_id == sub_id:
                nxt = next((x["id"] for x in self._subs if x.get("enabled", True)), "")
                self._active_id = nxt
            self._save()
            return True

    def get_active_subscription(self) -> dict | None:
        with self._lock:
            for s in self._subs:
                if s.get("id") == self._active_id and s.get("enabled", True):
                    return dict(s)
            for s in self._subs:
                if s.get("enabled", True):
                    return dict(s)
            return None

    def get_subscription(self, sub_id: str) -> dict | None:
        with self._lock:
            for s in self._subs:
                if s.get("id") == sub_id:
                    return dict(s)
        return None

    def set_active_subscription(self, sub_id: str) -> bool:
        with self._lock:
            if any(s.get("id") == sub_id for s in self._subs):
                self._active_id = sub_id
                self._save()
                return True
        return False

    def clear_runtime_cache(self, sub_id: str | None = None, purge_disk: bool = False):
        with self._lock:
            if sub_id is None:
                self._live_cats.clear()
                self._live_items.clear()
                self._vod_cats.clear()
                self._vod_items.clear()
                self._series_cats.clear()
                self._series_items.clear()
                self._series_meta_cache.clear()
                if purge_disk:
                    for f in self._cache_dir.glob("*.json"):
                        try:
                            f.unlink()
                        except Exception:
                            pass
            else:
                for store in (
                    self._live_cats,
                    self._live_items,
                    self._vod_cats,
                    self._vod_items,
                    self._series_cats,
                    self._series_items,
                ):
                    store.pop(sub_id, None)
                if purge_disk:
                    for f in self._cache_dir.glob(f"{sub_id}_*.json"):
                        try:
                            f.unlink()
                        except Exception:
                            pass

    def prefetch_all_background(self, on_done=None):
        """Warm RAM/disk cache for active subscription (Live + VOD + Series) cleanly in background."""
        sub = self.get_active_subscription()
        if not sub:
            return
        sid = sub["id"]

        def run():
            try:
                self.get_live_data(sid, force=True)
                if sub.get("kind") == "xtream":
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        f1 = pool.submit(self._fetch_vod_network, sub)
                        f2 = pool.submit(self._fetch_series_network, sub)
                        f1.result()
                        f2.result()
                if on_done:
                    on_done()
            except Exception:
                pass

        threading.Thread(target=run, daemon=True).start()

    def add_or_update_subscription(self, data: dict, make_active: bool = True) -> dict:
        kind = (data.get("kind") or "xtream").strip().lower()
        raw_url_cand = data.get("url") or (data.get("server") if "get.php" in str(data.get("server") or "").lower() or "player_api.php" in str(data.get("server") or "").lower() else "")
        if raw_url_cand:
            parsed_xt = parse_xtream_get_url(str(raw_url_cand))
            if parsed_xt:
                data = {**data, **parsed_xt}
                kind = "xtream"
        name = (data.get("name") or "").strip() or "My TV"
        sid = str(data.get("id") or "").strip()
        if not sid:
            seed = f"{kind}:{name}:{data.get('server','')}:{data.get('url','')}:{data.get('mac','')}:{time.time()}"
            sid = "sub_" + hashlib.md5(seed.encode("utf-8")).hexdigest()[:10]

        entry = {
            "id": sid,
            "kind": kind,
            "name": name,
            "server": normalize_server_url(data.get("server", ""), data.get("port", "")),
            "raw_server": (data.get("server") or "").strip(),
            "port": (data.get("port") or "").strip(),
            "username": (data.get("username") or "").strip(),
            "password": (data.get("password") or "").strip(),
            "stream_format": (data.get("stream_format") or "auto").strip().lower(),
            "url": (data.get("url") or "").strip(),
            "file_path": (data.get("file_path") or "").strip(),
            "mac": (data.get("mac") or "").strip(),
            "added_at": int(data.get("added_at") or time.time()),
            "status_note": (data.get("status_note") or "").strip(),
        }
        with self._lock:
            replaced = False
            for i, s in enumerate(self._subs):
                if s.get("id") == sid:
                    self._subs[i] = entry
                    replaced = True
                    break
            if not replaced:
                self._subs.append(entry)
            if make_active or not self._active_id:
                self._active_id = sid
            self._save()
        self.clear_runtime_cache(sid)
        return dict(entry)

    def remove_subscription(self, sub_id: str) -> bool:
        with self._lock:
            before = len(self._subs)
            self._subs = [s for s in self._subs if s.get("id") != sub_id]
            if len(self._subs) == before:
                return False
            if self._active_id == sub_id:
                self._active_id = str(self._subs[0]["id"]) if self._subs else ""
            self._save()
        self.clear_runtime_cache(sub_id)
        return True

    # ══════════════════════════════════════════════════════════════════════
    #  Connection Testing
    # ══════════════════════════════════════════════════════════════════════
    def test_subscription(self, data: dict) -> dict:
        """Test connectivity for Xtream / M3U URL / M3U File / Stalker. Raises on error."""
        kind = (data.get("kind") or "xtream").strip().lower()
        raw_url_cand = data.get("url") or (data.get("server") if "get.php" in str(data.get("server") or "").lower() or "player_api.php" in str(data.get("server") or "").lower() else "")
        if raw_url_cand:
            parsed_xt = parse_xtream_get_url(str(raw_url_cand))
            if parsed_xt:
                data = {**data, **parsed_xt}
                kind = "xtream"
        if kind == "xtream":
            base = normalize_server_url(data.get("server", ""), data.get("port", ""))
            user = (data.get("username") or "").strip()
            pwd = (data.get("password") or "").strip()
            if not base or not user:
                raise ValueError("Server URL and Username are required.")
            api = f"{base}/player_api.php"
            r = requests.get(api, params={"username": user, "password": pwd}, headers=_HEADERS, timeout=14)
            r.raise_for_status()
            payload = r.json()
            uinfo = payload.get("user_info") or {}
            if str(uinfo.get("auth", 0)) not in ("1", "true", "True"):
                msg = uinfo.get("message") or uinfo.get("status") or "Authentication failed"
                raise RuntimeError(str(msg))
            status = str(uinfo.get("status") or "Active")
            max_conn = uinfo.get("max_connections", "?")
            active_conn = uinfo.get("active_cons", "0")
            exp_ts = uinfo.get("exp_date")
            exp_txt = ""
            if exp_ts and str(exp_ts).isdigit():
                exp_txt = time.strftime("%Y-%m-%d", time.localtime(int(exp_ts)))
            note = f"{status} ({active_conn}/{max_conn})" + (f" • Exp: {exp_txt}" if exp_txt else "")
            allowed = [str(f).lower() for f in (uinfo.get("allowed_output_formats") or [])]
            rec_fmt = "ts" if ("ts" in allowed and "m3u8" not in allowed) else ""
            return {"ok": True, "note": note, "user_info": uinfo, "recommended_format": rec_fmt}

        if kind == "m3u_url":
            url = (data.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("Valid M3U HTTP/HTTPS URL is required.")
            r = requests.get(url, headers=_HEADERS, timeout=18)
            r.raise_for_status()
            cats, items = parse_m3u_text(r.text, "probe")
            if not items:
                raise RuntimeError("Playlist loaded but contains 0 playable streams.")
            return {"ok": True, "note": f"{len(items)} channels • {len(cats)} groups"}

        if kind == "m3u_file":
            fp = Path((data.get("file_path") or "").strip())
            if not fp.is_file():
                raise FileNotFoundError(f"M3U file not found: {fp}")
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            cats, items = parse_m3u_text(txt, "probe")
            if not items:
                raise RuntimeError("File contains 0 playable streams.")
            return {"ok": True, "note": f"{len(items)} channels • {len(cats)} groups"}

        if kind == "stalker":
            base = normalize_server_url(data.get("server", ""))
            mac = (data.get("mac") or "").strip().upper()
            if not base or not mac:
                raise ValueError("Portal URL and MAC Address are required.")
            portal_api = self._stalker_api_url(base)
            hdr = self._stalker_headers(base, mac)
            r = requests.get(
                portal_api,
                params={"type": "stb", "action": "handshake", "token": "", "JsHttpRequest": "1-xml"},
                headers=hdr,
                timeout=14,
            )
            r.raise_for_status()
            js = r.json().get("js") or {}
            token = js.get("token")
            if not token:
                raise RuntimeError("Stalker portal handshake did not return an auth token.")
            return {"ok": True, "note": f"MAC Connected ({mac})", "token": token}

        raise ValueError(f"Unsupported subscription type: {kind}")

    # ══════════════════════════════════════════════════════════════════════
    #  Stalker Helpers
    # ══════════════════════════════════════════════════════════════════════
    @staticmethod
    def _stalker_api_url(base: str) -> str:
        b = base.rstrip("/")
        if b.endswith("portal.php") or b.endswith("server/load.php"):
            return b
        if b.endswith("/c"):
            return b[:-2] + "/portal.php"
        return b + "/portal.php"

    @staticmethod
    def _stalker_headers(base: str, mac: str, token: str = "") -> dict[str, str]:
        mac_enc = quote(mac)
        hdr = {
            "User-Agent": "Mozilla/5.0 (QtEmbedded; U; Linux; C) AppleWebKit/533.3 (KHTML, like Gecko) MAG200 stbapp ver: 2 rev: 250 Safari/533.3",
            "X-User-Agent": "Model: MAG250; Link: WiFi",
            "Cookie": f"mac={mac_enc}; stb_lang=en; timezone=UTC",
            "Referer": base.rstrip("/") + "/c/",
        }
        if token:
            hdr["Authorization"] = f"Bearer {token}"
        return hdr

    # ══════════════════════════════════════════════════════════════════════
    #  Live TV Fetching & Caching (for Morph 3-Pane Live TV + Catalogs)
    # ══════════════════════════════════════════════════════════════════════
    def get_live_data(self, sub_id: str | None = None, force: bool = False) -> tuple[list[dict], list[dict]]:
        """Return (categories, channels) for active (or given) IPTV subscription."""
        sub = self.get_subscription(sub_id) if sub_id else self.get_active_subscription()
        if not sub:
            return ([], [])
        sid = sub["id"]

        if not force and sid in self._live_items and sid in self._live_cats:
            return (list(self._live_cats[sid]), list(self._live_items[sid]))

        if not force:
            disk = self._read_disk_cache(sid, "live")
            if disk and disk[2]:
                ts, dcats, ditems = disk
                with self._lock:
                    self._live_cats[sid] = dcats
                    self._live_items[sid] = ditems
                # Stale-while-revalidate: refresh quietly in background if older than 15m
                if (time.time() - ts) > 900 and sid not in self._refreshing:
                    self._refreshing.add(sid)
                    threading.Thread(target=lambda: self._bg_refresh_live(sid), daemon=True).start()
                return (list(dcats), list(ditems))

        kind = sub.get("kind", "xtream")
        cats: list[dict] = []
        items: list[dict] = []

        if kind == "xtream":
            base = sub["server"]
            user = sub["username"]
            pwd = sub["password"]
            fmt = sub.get("stream_format") or "auto"
            ext = "ts" if fmt == "ts" else "m3u8"
            api = f"{base}/player_api.php"

            def _get_json(action: str, timeout: int = 20):
                r = _HTTP.get(api, params={"username": user, "password": pwd, "action": action}, timeout=timeout)
                r.raise_for_status()
                return r.json()

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_cats = pool.submit(_get_json, "get_live_categories", 14)
                fut_stms = pool.submit(_get_json, "get_live_streams", 25)
                try:
                    raw_c = fut_cats.result()
                    if isinstance(raw_c, list):
                        cats = [{"category_id": str(c.get("category_id", "")), "category_name": str(c.get("category_name", "Other"))} for c in raw_c]
                except Exception:
                    cats = []
                cat_lookup = {c["category_id"]: c["category_name"] for c in cats}
                raw_s = fut_stms.result()

            if isinstance(raw_s, list):
                for s in raw_s:
                    stid = str(s.get("stream_id") or "").strip()
                    if not stid:
                        continue
                    cid = str(s.get("category_id") or "")
                    cname = cat_lookup.get(cid, "Live TV")
                    stream_u = f"{base}/live/{user}/{pwd}/{stid}.{ext}"
                    alt_ext = "ts" if ext == "m3u8" else "m3u8"
                    alt_u = f"{base}/live/{user}/{pwd}/{stid}.{alt_ext}"
                    items.append({
                        "id": f"iptv:{sid}:live:{stid}",
                        "type": "tv",
                        "name": str(s.get("name") or f"Channel {stid}"),
                        "poster": str(s.get("stream_icon") or ""),
                        "releaseInfo": cname,
                        "category_id": cid,
                        "category_name": cname,
                        "epg_channel_id": str(s.get("epg_channel_id") or ""),
                        "stream_id": stid,
                        "stream_url": stream_u,
                        "sources": [stream_u, alt_u],
                        "added": int(s.get("added") or 0) if str(s.get("added") or "").isdigit() else 0,
                        "_sub_id": sid,
                    })
                if not cats and items:
                    seen_c = {}
                    for it in items:
                        seen_c[it["category_id"]] = it["category_name"]
                    cats = [{"category_id": k, "category_name": v} for k, v in seen_c.items()]

        elif kind == "m3u_url":
            r = _HTTP.get(sub["url"], timeout=20)
            r.raise_for_status()
            cats, items = parse_m3u_text(r.text, sid)

        elif kind == "m3u_file":
            fp = Path(sub["file_path"])
            if fp.is_file():
                cats, items = parse_m3u_text(fp.read_text(encoding="utf-8", errors="ignore"), sid)

        elif kind == "stalker":
            base = sub["server"]
            mac = sub["mac"]
            portal = self._stalker_api_url(base)
            hs = _HTTP.get(
                portal,
                params={"type": "stb", "action": "handshake", "token": "", "JsHttpRequest": "1-xml"},
                headers=self._stalker_headers(base, mac),
                timeout=14,
            )
            hs.raise_for_status()
            token = (hs.json().get("js") or {}).get("token", "")
            hdr = self._stalker_headers(base, mac, token)
            rg = _HTTP.get(
                portal,
                params={"type": "itv", "action": "get_genres", "JsHttpRequest": "1-xml"},
                headers=hdr,
                timeout=15,
            )
            if rg.ok:
                for g in (rg.json().get("js") or []):
                    gid = str(g.get("id") or "")
                    if gid and gid != "*":
                        cats.append({"category_id": gid, "category_name": str(g.get("title") or gid)})
            cat_lookup = {c["category_id"]: c["category_name"] for c in cats}

            rc = _HTTP.get(
                portal,
                params={"type": "itv", "action": "get_all_channels", "JsHttpRequest": "1-xml"},
                headers=hdr,
                timeout=25,
            )
            if rc.ok:
                data_js = rc.json().get("js") or {}
                ch_rows = data_js.get("data") if isinstance(data_js, dict) else data_js
                for c in (ch_rows or []):
                    ch_id = str(c.get("id") or "")
                    cmd = str(c.get("cmd") or "")
                    if not ch_id:
                        continue
                    gid = str(c.get("tv_genre_id") or "")
                    items.append({
                        "id": f"iptv:{sid}:stalker:{ch_id}",
                        "type": "tv",
                        "name": str(c.get("name") or f"CH {ch_id}"),
                        "poster": str(c.get("logo") or ""),
                        "releaseInfo": cat_lookup.get(gid, "Live TV"),
                        "category_id": gid,
                        "category_name": cat_lookup.get(gid, "Live TV"),
                        "stalker_cmd": cmd,
                        "_sub_id": sid,
                    })

        with self._lock:
            self._live_cats[sid] = cats
            self._live_items[sid] = items
        if items:
            self._write_disk_cache(sid, "live", cats, items)
        return (list(cats), list(items))

    def _bg_refresh_live(self, sub_id: str):
        try:
            self.get_live_data(sub_id, force=True)
        except Exception:
            pass
        finally:
            self._refreshing.discard(sub_id)

    def get_short_epg(self, channel_meta: dict) -> list[dict]:
        """Return short EPG listings for an Xtream Live TV channel (cached 10 mins)."""
        iid = str(channel_meta.get("id") or "")
        if not iid.startswith("iptv:"):
            return []
        parts = iid.split(":")
        if len(parts) < 4 or parts[2] != "live":
            return []
        sid, stid = parts[1], parts[3]
        now = time.time()
        if iid in self._epg_cache:
            ts, cached = self._epg_cache[iid]
            if now - ts < 600:
                return cached
        sub = self.get_subscription(sid)
        if not sub or sub.get("kind") != "xtream":
            return []
        try:
            r = requests.get(
                f"{sub['server']}/player_api.php",
                params={"username": sub["username"], "password": sub["password"], "action": "get_short_epg", "stream_id": stid, "limit": 6},
                headers=_HEADERS,
                timeout=8,
            )
            r.raise_for_status()
            listings = r.json().get("epg_listings") or []
            self._epg_cache[iid] = (now, listings)
            return listings
        except Exception:
            return []

    # ══════════════════════════════════════════════════════════════════════
    #  Xtream VOD Movies & Series -> Parallel Fetch + Disk Cache
    # ══════════════════════════════════════════════════════════════════════
    def _fetch_vod_network(self, sub: dict) -> list[dict]:
        sub_id = sub["id"]
        base, user, pwd = sub["server"], sub["username"], sub["password"]
        api = f"{base}/player_api.php"
        cat_map: dict[str, str] = {}

        def _req(action: str, timeout: int):
            r = _HTTP.get(api, params={"username": user, "password": pwd, "action": action}, timeout=timeout)
            r.raise_for_status()
            return r.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fc = pool.submit(_req, "get_vod_categories", 14)
            fs = pool.submit(_req, "get_vod_streams", 25)
            try:
                for c in (fc.result() or []):
                    cat_map[str(c.get("category_id", ""))] = str(c.get("category_name", "Movies"))
            except Exception:
                pass
            try:
                raw = fs.result() or []
            except Exception:
                raw = []

        out: list[dict] = []
        for m in raw:
            sid_m = str(m.get("stream_id") or "")
            if not sid_m:
                continue
            ext = str(m.get("container_extension") or "mp4").lstrip(".")
            cid = str(m.get("category_id") or "")
            cname = cat_map.get(cid, "Movies")
            url_m = f"{base}/movie/{user}/{pwd}/{sid_m}.{ext}"
            r_raw = str(m.get("rating") or "").strip()
            if (not r_raw or r_raw in ("0", "0.0")) and m.get("rating_5based"):
                try:
                    rv5 = float(m.get("rating_5based"))
                    if rv5 > 0:
                        r_raw = f"{min(10.0, rv5 * 2.0):.1f}"
                except Exception:
                    pass
            out.append({
                "id": f"iptv:{sub_id}:vod:{sid_m}",
                "type": "movie",
                "name": str(m.get("name") or f"Movie {sid_m}"),
                "poster": str(m.get("stream_icon") or ""),
                "imdbRating": "" if r_raw in ("0", "0.0") else r_raw,
                "releaseInfo": cname,
                "category_id": cid,
                "category_name": cname,
                "genres": [cname],
                "stream_url": url_m,
                "added": int(m.get("added") or 0) if str(m.get("added") or "").isdigit() else 0,
                "_sub_id": sub_id,
            })
        cats_list = [{"category_id": k, "category_name": v} for k, v in cat_map.items()]
        with self._lock:
            self._vod_cats[sub_id] = cats_list
            self._vod_items[sub_id] = out
        if out:
            self._write_disk_cache(sub_id, "vod", cats_list, out)
        return out

    def _fetch_series_network(self, sub: dict) -> list[dict]:
        sub_id = sub["id"]
        base, user, pwd = sub["server"], sub["username"], sub["password"]
        api = f"{base}/player_api.php"
        cat_map: dict[str, str] = {}

        def _req(action: str, timeout: int):
            r = _HTTP.get(api, params={"username": user, "password": pwd, "action": action}, timeout=timeout)
            r.raise_for_status()
            return r.json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            fc = pool.submit(_req, "get_series_categories", 14)
            fs = pool.submit(_req, "get_series", 25)
            try:
                for c in (fc.result() or []):
                    cat_map[str(c.get("category_id", ""))] = str(c.get("category_name", "Series"))
            except Exception:
                pass
            try:
                raw = fs.result() or []
            except Exception:
                raw = []

        out: list[dict] = []
        for s in raw:
            sid_s = str(s.get("series_id") or "")
            if not sid_s:
                continue
            cid = str(s.get("category_id") or "")
            cname = cat_map.get(cid, "Series")
            r_raw = str(s.get("rating") or "").strip()
            if (not r_raw or r_raw in ("0", "0.0")) and s.get("rating_5based"):
                try:
                    rv5 = float(s.get("rating_5based"))
                    if rv5 > 0:
                        r_raw = f"{min(10.0, rv5 * 2.0):.1f}"
                except Exception:
                    pass
            out.append({
                "id": f"iptv:{sub_id}:series:{sid_s}",
                "type": "series",
                "name": str(s.get("name") or f"Series {sid_s}"),
                "poster": str(s.get("cover") or ""),
                "description": str(s.get("plot") or ""),
                "imdbRating": "" if r_raw in ("0", "0.0") else r_raw,
                "releaseInfo": str(s.get("releaseDate") or cname),
                "category_id": cid,
                "category_name": cname,
                "genres": [cname] + ([g.strip() for g in str(s.get("genre") or "").split(",") if g.strip()]),
                "added": int(s.get("last_modified") or 0) if str(s.get("last_modified") or "").isdigit() else 0,
                "_sub_id": sub_id,
            })
        cats_list = [{"category_id": k, "category_name": v} for k, v in cat_map.items()]
        with self._lock:
            self._series_cats[sub_id] = cats_list
            self._series_items[sub_id] = out
        if out:
            self._write_disk_cache(sub_id, "series", cats_list, out)
        return out

    def get_vod_catalog_items(self, sub_id: str, kind_type: str, genre: str | None = None, search: str | None = None) -> list[dict]:
        """Fetch Xtream VOD Movies ('movie') or Series ('series') with instant disk cache + SWR."""
        sub = self.get_subscription(sub_id)
        if not sub or sub.get("kind") != "xtream":
            if kind_type == "tv":
                _, items = self.get_live_data(sub_id)
                return self._filter_items(items, genre=genre, search=search)
            return []

        if kind_type == "tv":
            _, items = self.get_live_data(sub_id)
            return self._filter_items(items, genre=genre, search=search)

        if kind_type == "movie":
            if sub_id not in self._vod_items:
                disk = self._read_disk_cache(sub_id, "vod")
                if disk and disk[2]:
                    with self._lock:
                        self._vod_cats[sub_id] = disk[1]
                        self._vod_items[sub_id] = disk[2]
                    if (time.time() - disk[0]) > 1800:
                        threading.Thread(target=lambda: self._fetch_vod_network(sub), daemon=True).start()
                else:
                    self._fetch_vod_network(sub)
            return self._filter_items(self._vod_items.get(sub_id, []), genre=genre, search=search)

        if kind_type == "series":
            if sub_id not in self._series_items:
                disk = self._read_disk_cache(sub_id, "series")
                if disk and disk[2]:
                    with self._lock:
                        self._series_cats[sub_id] = disk[1]
                        self._series_items[sub_id] = disk[2]
                    if (time.time() - disk[0]) > 1800:
                        threading.Thread(target=lambda: self._fetch_series_network(sub), daemon=True).start()
                else:
                    self._fetch_series_network(sub)
            return self._filter_items(self._series_items.get(sub_id, []), genre=genre, search=search)

        return []

    @staticmethod
    def _filter_items(items: list[dict], genre: str | None = None, search: str | None = None) -> list[dict]:
        res = list(items)
        if genre and genre.lower() not in ("all", "الكل"):
            gl = genre.strip().lower()
            res = [
                it for it in res
                if gl in str(it.get("category_name") or "").lower()
                or gl in str(it.get("releaseInfo") or "").lower()
                or any(gl in str(g).lower() for g in (it.get("genres") or []))
            ]
        if search:
            q = search.strip().lower()
            res = [it for it in res if q in str(it.get("name") or "").lower()]
        return res

    def get_vod_categories_and_items(self, sub_id: str, kind_type: str, force: bool = False) -> tuple[list[dict], list[dict]]:
        """Return (categories, items) for Xtream VOD ('movie') or Series ('series')."""
        sub = self.get_subscription(sub_id)
        if not sub or sub.get("kind") != "xtream":
            return ([], [])
        if kind_type == "movie":
            if force or sub_id not in self._vod_items:
                if force:
                    self._fetch_vod_network(sub)
                else:
                    self.get_vod_catalog_items(sub_id, "movie")
            return (list(self._vod_cats.get(sub_id) or []), list(self._vod_items.get(sub_id) or []))
        if kind_type == "series":
            if force or sub_id not in self._series_items:
                if force:
                    self._fetch_series_network(sub)
                else:
                    self.get_vod_catalog_items(sub_id, "series")
            return (list(self._series_cats.get(sub_id) or []), list(self._series_items.get(sub_id) or []))
        return ([], [])

    def get_sports_channels(self, sub_id: str | None = None) -> list[dict]:
        """Extract Sports / Football IPTV channels cleanly from saved IPTV subscription(s)."""
        kws = (
            "bein", "sport", "ssc", "tod", "alkass", "kass", "dazn", "espn", "sky sport",
            "arena", "on time", "ontime", "ad sport", "dubai sport", "sharjah sport",
            "koora", "match", "football", "الرياض", "كورة", "بي ان", "الدوري", "كاس",
        )
        targets = [self.get_subscription(sub_id)] if sub_id else self.list_subscriptions()
        out: list[dict] = []
        seen: set[str] = set()
        for sub in targets:
            if not sub:
                continue
            try:
                _, items = self.get_live_data(sub["id"])
            except Exception:
                continue
            for ch in items:
                blob = f"{ch.get('name', '')} {ch.get('category_name', '')}".lower()
                if any(k in blob for k in kws):
                    cid = str(ch.get("id") or "")
                    if cid not in seen:
                        seen.add(cid)
                        row = dict(ch)
                        row["_sub_name"] = sub.get("name", "")
                        out.append(row)
        return out

    @staticmethod
    def extract_channel_signature(raw_name: str) -> tuple[str, list[str], str]:
        """
        Normalize noisy Arabic/English channel titles into (canonical_brand, numbers, quality_tag).
        Handles HD, FHD, 4K, UHD, SD, Low, HEVC, VIP, Arabic words & punctuation noise.
        """
        s = str(raw_name or "").strip().lower()
        qual = ""
        for qt, pat in (
            ("4K", r"\b(4k|uhd|2160p?)\b"),
            ("FHD", r"\b(fhd|1080p?|full\s*hd)\b"),
            ("HD", r"\b(hd|720p?|اتش\s*دي|جودة\s*عالية)\b"),
            ("LOW", r"\b(low|360p?|240p?|ضعيف[هة]?|بطي[ئء])\b"),
            ("SD", r"\b(sd|480p?|عادي[هة]?)\b"),
        ):
            if re.search(pat, s):
                qual = qt
                break

        ar_reps = {
            "بي ان": "bein",
            "بي إن": "bein",
            "بى ان": "bein",
            "بى إن": "bein",
            "اون تايم": "ontime",
            "أون تايم": "ontime",
            "اس اس سي": "ssc",
            "الكأس": "alkass",
            "الكاس": "alkass",
            "ابوظبي": "adsport",
            "أبوظبي": "adsport",
            "ابو ظبي": "adsport",
            "دبي": "dubaisport",
            "الثمانية": "thamanya",
            "تود": "tod",
            "ماكس": "max",
            "اكسترا": "xtra",
            "سبورتس": "sport",
            "سبورت": "sport",
            "الرياضية": "sport",
            "الرياضيه": "sport",
            "الرياضة": "sport",
            "الرياضه": "sport",
            "الاولى": "1",
            "الأولى": "1",
            "الثانية": "2",
            "الثالثة": "3",
            "الرابعة": "4",
            "الخامسة": "5",
            "السادسة": "6",
            "السابعة": "7",
            "الثامنة": "8",
            "التاسعة": "9",
        }
        for k, v in ar_reps.items():
            s = s.replace(k, f" {v} ")

        # Strip noise quality/format tags and symbols
        s = re.sub(r"[\[\]\(\)=_\-\|:•/\\]+", " ", s)
        s = re.sub(r"\b(hd|fhd|uhd|4k|sd|low|hevc|h265|vip|raw|ar|en|ch|tv|backup|server|plus|live|اتش|دي|جودة|عالية|ضعيفة|ضعيفه|قناة|قناه)\b", " ", s)
        s = re.sub(r"\s+", " ", s).strip()
        nums = re.findall(r"\b(\d{1,2})\b", s)

        brand = ""
        for br in (
            "bein", "ontime", "ssc", "alkass", "adsport", "dubaisport", "thamanya",
            "tod", "espn", "dazn", "sky", "tnt", "arena", "canal", "bt", "fox", "nbc",
        ):
            if br in s.replace(" ", ""):
                brand = br
                break
        if not brand:
            toks = [t for t in s.split() if not t.isdigit() and len(t) >= 2]
            brand = toks[0] if toks else s
        return (brand, nums, qual)

    def match_broadcasters_across_subs(self, broadcaster_hints: list[str] | str, include_all_sports: bool = False) -> list[dict]:
        """
        Fuzzy-match match broadcaster names across ALL IPTV subscriptions/distributors
        and return ranked matches with distributor name (_sub_name) and quality tag (_quality_tag).
        """
        if isinstance(broadcaster_hints, str):
            hints_raw = [p.strip() for p in re.split(r"[,/|&+،]+", broadcaster_hints) if p.strip()]
        else:
            hints_raw = [str(h).strip() for h in (broadcaster_hints or []) if str(h).strip()]
        if not hints_raw:
            hints_raw = ["beIN Sports"]

        hint_sigs = [self.extract_channel_signature(h) for h in hints_raw]
        qual_rank = {"4K": 5, "FHD": 4, "HD": 3, "SD": 2, "LOW": 1, "": 2}
        all_sports = self.get_sports_channels()

        scored: list[dict] = []
        fallback_rows: list[dict] = []
        for ch in all_sports:
            cname = str(ch.get("name") or "")
            sig_brand, sig_nums, sig_qual = self.extract_channel_signature(cname)
            best_score = 0
            best_hint = hints_raw[0]
            for h_raw, (hb, hnums, _) in zip(hints_raw, hint_sigs):
                sc = 0
                if hb and sig_brand and (hb == sig_brand or hb in sig_brand or sig_brand in hb):
                    sc += 55
                    if "max" in h_raw.lower() and "max" in cname.lower():
                        sc += 25
                    if "xtra" in h_raw.lower() and "xtra" in cname.lower():
                        sc += 25
                elif any(tok in cname.lower() for tok in h_raw.lower().split() if len(tok) >= 3):
                    sc += 35

                if sc > 0:
                    if hnums and sig_nums:
                        if any(n in sig_nums for n in hnums):
                            sc += 45
                        else:
                            sc -= 12
                    elif not hnums and not sig_nums:
                        sc += 10
                if sc > best_score:
                    best_score = sc
                    best_hint = h_raw

            row = dict(ch)
            row["_quality_tag"] = sig_qual or "LIVE"
            row["_broadcaster_matched"] = best_hint
            if best_score >= 45:
                row["_match_score"] = best_score
                scored.append(row)
            elif include_all_sports:
                row["_match_score"] = 10
                fallback_rows.append(row)

        scored.sort(
            key=lambda x: (
                int(x.get("_match_score", 0)),
                qual_rank.get(str(x.get("_quality_tag", "")), 2),
                str(x.get("_sub_name", "")),
            ),
            reverse=True,
        )
        if include_all_sports:
            return scored + fallback_rows
        return scored

    def get_extra_catalogs(self) -> list[dict]:
        """Expose every saved IPTV subscription's Live TV / Movies / Series cleanly as isolated catalogs."""
        cats: list[dict] = []
        for sub in self.list_subscriptions():
            sid = sub["id"]
            sname = sub.get("name") or "IPTV"
            cats.append({
                "id": f"iptv_sub_{sid}_live",
                "type": "tv",
                "name": f"📺 {sname} — Live TV",
                "extra": [{"name": "search", "isRequired": False}],
                "_iptv_sub_id": sid,
                "_iptv_sub_name": sname,
                "_iptv_kind": "tv",
            })
            if sub.get("kind") == "xtream":
                cats.append({
                    "id": f"iptv_sub_{sid}_vod",
                    "type": "movie",
                    "name": f"🎬 {sname} — Movies VOD",
                    "extra": [{"name": "search", "isRequired": False}],
                    "_iptv_sub_id": sid,
                    "_iptv_sub_name": sname,
                    "_iptv_kind": "movie",
                })
                cats.append({
                    "id": f"iptv_sub_{sid}_series",
                    "type": "series",
                    "name": f"📺 {sname} — Series",
                    "extra": [{"name": "search", "isRequired": False}],
                    "_iptv_sub_id": sid,
                    "_iptv_sub_name": sname,
                    "_iptv_kind": "series",
                })
        return cats

    def get_catalog_items(self, cat_type: str, cat_id: str, search: str | None = None, genre: str | None = None) -> list[dict] | None:
        if not str(cat_id).startswith("iptv_sub_"):
            return None
        tail = str(cat_id)[len("iptv_sub_"):]
        if tail.endswith("_live"):
            sid, kind_type = tail[:-5], "tv"
        elif tail.endswith("_vod"):
            sid, kind_type = tail[:-4], "movie"
        elif tail.endswith("_series"):
            sid, kind_type = tail[:-7], "series"
        else:
            return []
        return self.get_vod_catalog_items(sid, kind_type, genre=genre, search=search)

    @staticmethod
    def _merge_xtream_info(info: dict, meta: dict, sub_name: str = ""):
        """Extract complete Xtream VOD/Series metadata (synopsis, rating, genres, duration, director, cast, trailer, backdrop)."""
        if sub_name and not meta.get("_sub_name"):
            meta["_sub_name"] = sub_name
        if info.get("plot"):
            meta["description"] = str(info["plot"])
        r_raw = str(info.get("rating") or "").strip()
        if (not r_raw or r_raw in ("0", "0.0", "N/A")) and info.get("rating_5based"):
            try:
                rv5 = float(info["rating_5based"])
                if rv5 > 0:
                    r_raw = f"{min(10.0, rv5 * 2.0):.1f}"
            except Exception:
                pass
        if r_raw and r_raw not in ("0", "0.0", "N/A"):
            meta["imdbRating"] = r_raw
        rel = str(info.get("releasedate") or info.get("releaseDate") or info.get("year") or "").strip()
        if rel:
            meta["releaseInfo"] = rel
        dur = str(info.get("duration") or info.get("episode_run_time") or "").strip()
        if dur and dur != "0":
            meta["runtime"] = dur
        gen = str(info.get("genre") or info.get("genres") or "").strip()
        if gen:
            meta["genres"] = [g.strip() for g in re.split(r"[,/|،]+", gen) if g.strip()]
        d_raw = str(info.get("director") or "").strip()
        if d_raw:
            meta["director"] = [d.strip() for d in re.split(r"[,/|،]+", d_raw) if d.strip()]
        c_raw = str(info.get("cast") or info.get("actors") or "").strip()
        if c_raw:
            meta["cast"] = [c.strip() for c in c_raw.split(",") if c.strip()]
        yt = str(info.get("youtube_trailer") or info.get("trailer") or "").strip()
        if yt:
            meta["trailer"] = yt
        bp = info.get("backdrop_path")
        if isinstance(bp, list) and bp and bp[0]:
            meta["background"] = str(bp[0])
        elif info.get("cover_big"):
            meta["background"] = str(info["cover_big"])
        elif info.get("movie_image"):
            meta["background"] = str(info["movie_image"])

    def get_item_meta(self, item_type: str, item_id: str) -> dict | None:
        if not str(item_id).startswith("iptv:"):
            return None
        parts = str(item_id).split(":")
        if len(parts) < 4:
            return None
        sid, kind_tag, obj_id = parts[1], parts[2], parts[3]
        sub = self.get_subscription(sid)
        sub_name = str(sub.get("name") or "") if sub else ""

        if kind_tag in ("live", "m3u", "stalker"):
            _, items = self.get_live_data(sid)
            found = next((x for x in items if x.get("id") == item_id), None)
            out = dict(found, videos=[]) if found else {"id": item_id, "type": "tv", "name": obj_id, "videos": []}
            if sub_name:
                out.setdefault("_sub_name", sub_name)
            return out

        if kind_tag == "vod":
            items = self._vod_items.get(sid) or self.get_vod_catalog_items(sid, "movie")
            found = next((x for x in items if x.get("id") == item_id), None)
            meta = dict(found, videos=[]) if found else {"id": item_id, "type": "movie", "name": f"Movie {obj_id}", "videos": []}
            if sub_name:
                meta.setdefault("_sub_name", sub_name)
            if sub and sub.get("kind") == "xtream":
                try:
                    rv = _HTTP.get(
                        f"{sub['server']}/player_api.php",
                        params={"username": sub["username"], "password": sub["password"], "action": "get_vod_info", "vod_id": obj_id},
                        timeout=10,
                    )
                    if rv.ok:
                        vdata = rv.json() or {}
                        info = vdata.get("info") or {}
                        if isinstance(info, dict):
                            self._merge_xtream_info(info, meta, sub_name)
                except Exception:
                    pass
            return meta

        if kind_tag == "series":
            if item_id in self._series_meta_cache:
                return dict(self._series_meta_cache[item_id])
            if not sub or sub.get("kind") != "xtream":
                return None
            base, user, pwd = sub["server"], sub["username"], sub["password"]
            r = _HTTP.get(
                f"{base}/player_api.php",
                params={"username": user, "password": pwd, "action": "get_series_info", "series_id": obj_id},
                timeout=18,
            )
            r.raise_for_status()
            data = r.json() or {}
            info = data.get("info") or {}
            eps_dict = data.get("episodes") or {}
            videos: list[dict] = []
            if isinstance(eps_dict, dict):
                for s_key, ep_list in sorted(eps_dict.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 999):
                    for ep in (ep_list or []):
                        epid = str(ep.get("id") or "")
                        if not epid:
                            continue
                        ext = str(ep.get("container_extension") or "mp4").lstrip(".")
                        ep_num = int(ep.get("episode_num") or len(videos) + 1)
                        s_num = int(ep.get("season") or (int(s_key) if str(s_key).isdigit() else 1))
                        ep_info = ep.get("info") or {}
                        ep_url = f"{base}/series/{user}/{pwd}/{epid}.{ext}"
                        videos.append({
                            "id": f"iptv:{sid}:ep:{epid}:{ext}",
                            "title": str(ep.get("title") or f"Episode {ep_num}"),
                            "season": s_num,
                            "episode": ep_num,
                            "overview": str(ep_info.get("plot") or ""),
                            "thumbnail": str(ep_info.get("movie_image") or ""),
                            "stream_url": ep_url,
                        })
            meta = {
                "id": item_id,
                "type": "series",
                "name": str(info.get("name") or f"Series {obj_id}"),
                "poster": str(info.get("cover") or ""),
                "background": str(info.get("cover") or ""),
                "videos": videos,
                "_sub_name": sub_name,
            }
            if isinstance(info, dict):
                self._merge_xtream_info(info, meta, sub_name)
            self._series_meta_cache[item_id] = meta
            return dict(meta)
        return None

    def get_streams_for_item(self, item_type: str, item_id: str) -> list[dict] | None:
        if not str(item_id).startswith("iptv:"):
            return None
        parts = str(item_id).split(":")
        if len(parts) < 4:
            return []
        sid, kind_tag, obj_id = parts[1], parts[2], parts[3]
        sub = self.get_subscription(sid)
        if not sub:
            return []

        _vlc_headers = {"proxyHeaders": {"request": {"User-Agent": "VLC/3.0.20 LibVLC/3.0.20"}}}

        if kind_tag == "ep":
            ext = parts[4] if len(parts) >= 5 else "mp4"
            url = _normalize_stream_url(f"{sub['server']}/series/{sub['username']}/{sub['password']}/{obj_id}.{ext}")
            return [{"name": f"{sub['name']} (Xtream)", "title": "Direct Stream", "url": url, "behaviorHints": _vlc_headers}]

        if kind_tag == "vod":
            items = self._vod_items.get(sid) or self.get_vod_catalog_items(sid, "movie")
            found = next((x for x in items if x.get("id") == item_id), None)
            if found and found.get("stream_url"):
                return [{"name": f"{sub['name']} (VOD)", "title": found.get("name", ""), "url": _normalize_stream_url(found["stream_url"]), "behaviorHints": _vlc_headers}]
            return []

        if kind_tag == "m3u":
            _, items = self.get_live_data(sid)
            found = next((x for x in items if x.get("id") == item_id), None)
            if found and found.get("stream_url"):
                raw_u = _normalize_stream_url(found["stream_url"])
                out = [{"name": f"{sub['name']} (M3U)", "title": found.get("name", ""), "url": raw_u, "behaviorHints": _vlc_headers}]
                # Offer Xtream HLS/TS fallback variants when M3U link is extensionless Xtream (/user/pass/id)
                low = raw_u.lower().split("?", 1)[0]
                if not low.endswith((".m3u8", ".ts", ".mp4", ".mkv")):
                    out.append({"name": f"{sub['name']} (HLS)", "title": "HLS Stream", "url": raw_u.rstrip("/") + ".m3u8", "behaviorHints": _vlc_headers})
                    out.append({"name": f"{sub['name']} (MPEG-TS)", "title": "TS Stream", "url": raw_u.rstrip("/") + ".ts", "behaviorHints": _vlc_headers})
                return out
            return []

        if kind_tag == "live":
            _, items = self.get_live_data(sid)
            found = next((x for x in items if x.get("id") == item_id), None)
            urls = [_normalize_stream_url(u) for u in ((found.get("sources") if found else None) or ([found["stream_url"]] if found and found.get("stream_url") else []))]
            if sub.get("kind") == "xtream" and sub.get("server") and sub.get("username"):
                ext = "ts" if sub.get("stream_format") == "ts" else "m3u8"
                alt = "m3u8" if ext == "ts" else "ts"
                cand = [
                    _normalize_stream_url(f"{sub['server']}/live/{sub['username']}/{sub['password']}/{obj_id}.{ext}"),
                    _normalize_stream_url(f"{sub['server']}/live/{sub['username']}/{sub['password']}/{obj_id}.{alt}"),
                ]
                for c in cand:
                    if c not in urls:
                        urls.append(c)
            return [
                {
                    "name": f"{sub['name']} ({'HLS' if u.lower().endswith('.m3u8') else 'MPEG-TS'})",
                    "title": found.get("name", "") if found else "",
                    "url": u,
                    "behaviorHints": _vlc_headers,
                }
                for u in urls
            ]

        if kind_tag == "stalker":
            _, items = self.get_live_data(sid)
            found = next((x for x in items if x.get("id") == item_id), None)
            cmd = found.get("stalker_cmd", "") if found else ""
            base, mac = sub["server"], sub["mac"]
            portal = self._stalker_api_url(base)
            hs = requests.get(
                portal,
                params={"type": "stb", "action": "handshake", "token": "", "JsHttpRequest": "1-xml"},
                headers=self._stalker_headers(base, mac),
                timeout=14,
            )
            hs.raise_for_status()
            token = (hs.json().get("js") or {}).get("token", "")
            hdr = self._stalker_headers(base, mac, token)
            rl = requests.get(
                portal,
                params={"type": "itv", "action": "create_link", "cmd": cmd, "JsHttpRequest": "1-xml"},
                headers=hdr,
                timeout=14,
            )
            rl.raise_for_status()
            raw_cmd = str((rl.json().get("js") or {}).get("cmd") or "")
            stream_u = raw_cmd.split(" ")[-1].strip() if " " in raw_cmd else raw_cmd.strip()
            if stream_u.startswith(("http://", "https://", "rtmp://", "rtsp://")):
                return [{"name": f"{sub['name']} (Stalker)", "title": found.get("name", "") if found else "", "url": stream_u}]
            return []

        return []


# Global singleton
iptv_manager = IPTVManager()
