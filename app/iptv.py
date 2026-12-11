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
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import requests

from app.history import get_app_data_dir

_HEADERS = {"User-Agent": "MOOZATV-IPTV/2.4 (Mozilla/5.0)"}

_EXTINF_ATTR_RE = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')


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
            "stream_url": line,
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
        self._load()

    def _load(self):
        if self._file.exists():
            try:
                raw = json.loads(self._file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._subs = list(raw.get("subscriptions") or [])
                    self._active_id = str(raw.get("active_id") or "")
            except Exception:
                self._subs = []
                self._active_id = ""
        if self._subs and not any(s.get("id") == self._active_id for s in self._subs):
            self._active_id = str(self._subs[0].get("id") or "")

    def _save(self):
        try:
            tmp = self._file.with_suffix(".tmp")
            payload = {"active_id": self._active_id, "subscriptions": self._subs}
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._file)
        except Exception:
            pass

    def list_subscriptions(self) -> list[dict]:
        with self._lock:
            return [dict(s) for s in self._subs]

    def get_active_subscription(self) -> dict | None:
        with self._lock:
            for s in self._subs:
                if s.get("id") == self._active_id:
                    return dict(s)
            return dict(self._subs[0]) if self._subs else None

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

    def clear_runtime_cache(self, sub_id: str | None = None):
        with self._lock:
            if sub_id is None:
                self._live_cats.clear()
                self._live_items.clear()
                self._vod_cats.clear()
                self._vod_items.clear()
                self._series_cats.clear()
                self._series_items.clear()
                self._series_meta_cache.clear()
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

    def add_or_update_subscription(self, data: dict, make_active: bool = True) -> dict:
        kind = (data.get("kind") or "xtream").strip().lower()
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
            return {"ok": True, "note": note, "user_info": uinfo}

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
            try:
                rc = requests.get(api, params={"username": user, "password": pwd, "action": "get_live_categories"}, headers=_HEADERS, timeout=15)
                if rc.ok:
                    raw_c = rc.json()
                    if isinstance(raw_c, list):
                        cats = [{"category_id": str(c.get("category_id", "")), "category_name": str(c.get("category_name", "Other"))} for c in raw_c]
            except Exception:
                cats = []
            cat_lookup = {c["category_id"]: c["category_name"] for c in cats}

            rs = requests.get(api, params={"username": user, "password": pwd, "action": "get_live_streams"}, headers=_HEADERS, timeout=25)
            rs.raise_for_status()
            raw_s = rs.json()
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
            r = requests.get(sub["url"], headers=_HEADERS, timeout=22)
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
            hs = requests.get(
                portal,
                params={"type": "stb", "action": "handshake", "token": "", "JsHttpRequest": "1-xml"},
                headers=self._stalker_headers(base, mac),
                timeout=14,
            )
            hs.raise_for_status()
            token = (hs.json().get("js") or {}).get("token", "")
            hdr = self._stalker_headers(base, mac, token)
            rg = requests.get(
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

            rc = requests.get(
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
        return (list(cats), list(items))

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
    #  Xtream VOD Movies & Series -> Unified Bridge Catalog / Meta / Stream
    # ══════════════════════════════════════════════════════════════════════
    def get_vod_catalog_items(self, sub_id: str, kind_type: str, genre: str | None = None, search: str | None = None) -> list[dict]:
        """Fetch Xtream VOD Movies ('movie') or Series ('series') as unified MOOZATV metas."""
        sub = self.get_subscription(sub_id)
        if not sub or sub.get("kind") != "xtream":
            if kind_type == "tv":
                _, items = self.get_live_data(sub_id)
                return self._filter_items(items, genre=genre, search=search)
            return []

        base, user, pwd = sub["server"], sub["username"], sub["password"]
        api = f"{base}/player_api.php"

        if kind_type == "tv":
            _, items = self.get_live_data(sub_id)
            return self._filter_items(items, genre=genre, search=search)

        if kind_type == "movie":
            if sub_id not in self._vod_items:
                cat_map: dict[str, str] = {}
                try:
                    rc = requests.get(api, params={"username": user, "password": pwd, "action": "get_vod_categories"}, headers=_HEADERS, timeout=14)
                    if rc.ok:
                        for c in (rc.json() or []):
                            cat_map[str(c.get("category_id", ""))] = str(c.get("category_name", "Movies"))
                except Exception:
                    pass
                rs = requests.get(api, params={"username": user, "password": pwd, "action": "get_vod_streams"}, headers=_HEADERS, timeout=25)
                rs.raise_for_status()
                out: list[dict] = []
                for m in (rs.json() or []):
                    sid_m = str(m.get("stream_id") or "")
                    if not sid_m:
                        continue
                    ext = str(m.get("container_extension") or "mp4").lstrip(".")
                    cid = str(m.get("category_id") or "")
                    cname = cat_map.get(cid, "Movies")
                    url_m = f"{base}/movie/{user}/{pwd}/{sid_m}.{ext}"
                    out.append({
                        "id": f"iptv:{sub_id}:vod:{sid_m}",
                        "type": "movie",
                        "name": str(m.get("name") or f"Movie {sid_m}"),
                        "poster": str(m.get("stream_icon") or ""),
                        "imdbRating": str(m.get("rating") or ""),
                        "releaseInfo": cname,
                        "genres": [cname],
                        "stream_url": url_m,
                        "_sub_id": sub_id,
                    })
                with self._lock:
                    self._vod_cats[sub_id] = [{"category_id": k, "category_name": v} for k, v in cat_map.items()]
                    self._vod_items[sub_id] = out
            return self._filter_items(self._vod_items.get(sub_id, []), genre=genre, search=search)

        if kind_type == "series":
            if sub_id not in self._series_items:
                cat_map = {}
                try:
                    rc = requests.get(api, params={"username": user, "password": pwd, "action": "get_series_categories"}, headers=_HEADERS, timeout=14)
                    if rc.ok:
                        for c in (rc.json() or []):
                            cat_map[str(c.get("category_id", ""))] = str(c.get("category_name", "Series"))
                except Exception:
                    pass
                rs = requests.get(api, params={"username": user, "password": pwd, "action": "get_series"}, headers=_HEADERS, timeout=25)
                rs.raise_for_status()
                out = []
                for s in (rs.json() or []):
                    sid_s = str(s.get("series_id") or "")
                    if not sid_s:
                        continue
                    cid = str(s.get("category_id") or "")
                    cname = cat_map.get(cid, "Series")
                    out.append({
                        "id": f"iptv:{sub_id}:series:{sid_s}",
                        "type": "series",
                        "name": str(s.get("name") or f"Series {sid_s}"),
                        "poster": str(s.get("cover") or ""),
                        "description": str(s.get("plot") or ""),
                        "imdbRating": str(s.get("rating") or ""),
                        "releaseInfo": str(s.get("releaseDate") or cname),
                        "genres": [cname] + ([g.strip() for g in str(s.get("genre") or "").split(",") if g.strip()]),
                        "_sub_id": sub_id,
                    })
                with self._lock:
                    self._series_cats[sub_id] = [{"category_id": k, "category_name": v} for k, v in cat_map.items()]
                    self._series_items[sub_id] = out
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

    def get_extra_catalogs(self) -> list[dict]:
        """Expose active IPTV subscription Live TV / Movies / Series as unified MOOZATV catalogs."""
        sub = self.get_active_subscription()
        if not sub:
            return []
        sid = sub["id"]
        sname = sub.get("name") or "IPTV"
        cats = [
            {
                "id": f"iptv_sub_{sid}_live",
                "type": "tv",
                "name": f"📺 {sname} — Live TV",
                "extra": [{"name": "search", "isRequired": False}],
                "_iptv_sub_id": sid,
                "_iptv_kind": "tv",
            }
        ]
        if sub.get("kind") == "xtream":
            cats.append({
                "id": f"iptv_sub_{sid}_vod",
                "type": "movie",
                "name": f"🎬 {sname} — Movies VOD",
                "extra": [{"name": "search", "isRequired": False}],
                "_iptv_sub_id": sid,
                "_iptv_kind": "movie",
            })
            cats.append({
                "id": f"iptv_sub_{sid}_series",
                "type": "series",
                "name": f"📺 {sname} — Series",
                "extra": [{"name": "search", "isRequired": False}],
                "_iptv_sub_id": sid,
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

    def get_item_meta(self, item_type: str, item_id: str) -> dict | None:
        if not str(item_id).startswith("iptv:"):
            return None
        parts = str(item_id).split(":")
        if len(parts) < 4:
            return None
        sid, kind_tag, obj_id = parts[1], parts[2], parts[3]

        if kind_tag in ("live", "m3u", "stalker"):
            _, items = self.get_live_data(sid)
            found = next((x for x in items if x.get("id") == item_id), None)
            return dict(found, videos=[]) if found else {"id": item_id, "type": "tv", "name": obj_id, "videos": []}

        if kind_tag == "vod":
            items = self._vod_items.get(sid) or self.get_vod_catalog_items(sid, "movie")
            found = next((x for x in items if x.get("id") == item_id), None)
            if found:
                return dict(found, videos=[])
            return {"id": item_id, "type": "movie", "name": f"Movie {obj_id}", "videos": []}

        if kind_tag == "series":
            if item_id in self._series_meta_cache:
                return dict(self._series_meta_cache[item_id])
            sub = self.get_subscription(sid)
            if not sub or sub.get("kind") != "xtream":
                return None
            base, user, pwd = sub["server"], sub["username"], sub["password"]
            r = requests.get(
                f"{base}/player_api.php",
                params={"username": user, "password": pwd, "action": "get_series_info", "series_id": obj_id},
                headers=_HEADERS,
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
            cast_raw = str(info.get("cast") or "")
            cast_list = [c.strip() for c in cast_raw.split(",") if c.strip()]
            meta = {
                "id": item_id,
                "type": "series",
                "name": str(info.get("name") or f"Series {obj_id}"),
                "poster": str(info.get("cover") or ""),
                "background": (info.get("backdrop_path") or [""])[0] if isinstance(info.get("backdrop_path"), list) and info.get("backdrop_path") else str(info.get("cover") or ""),
                "description": str(info.get("plot") or ""),
                "imdbRating": str(info.get("rating") or ""),
                "releaseInfo": str(info.get("releaseDate") or ""),
                "cast": cast_list,
                "videos": videos,
            }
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

        if kind_tag == "ep":
            ext = parts[4] if len(parts) >= 5 else "mp4"
            url = f"{sub['server']}/series/{sub['username']}/{sub['password']}/{obj_id}.{ext}"
            return [{"name": f"{sub['name']} (Xtream)", "title": "Direct Stream", "url": url}]

        if kind_tag == "vod":
            items = self._vod_items.get(sid) or self.get_vod_catalog_items(sid, "movie")
            found = next((x for x in items if x.get("id") == item_id), None)
            if found and found.get("stream_url"):
                return [{"name": f"{sub['name']} (VOD)", "title": found.get("name", ""), "url": found["stream_url"]}]
            return []

        if kind_tag == "m3u":
            _, items = self.get_live_data(sid)
            found = next((x for x in items if x.get("id") == item_id), None)
            if found and found.get("stream_url"):
                return [{"name": f"{sub['name']} (M3U)", "title": found.get("name", ""), "url": found["stream_url"]}]
            return []

        if kind_tag == "live":
            _, items = self.get_live_data(sid)
            found = next((x for x in items if x.get("id") == item_id), None)
            urls = (found.get("sources") if found else None) or ([found["stream_url"]] if found and found.get("stream_url") else [])
            if not urls:
                ext = "ts" if sub.get("stream_format") == "ts" else "m3u8"
                alt = "m3u8" if ext == "ts" else "ts"
                urls = [
                    f"{sub['server']}/live/{sub['username']}/{sub['password']}/{obj_id}.{ext}",
                    f"{sub['server']}/live/{sub['username']}/{sub['password']}/{obj_id}.{alt}",
                ]
            return [
                {"name": f"{sub['name']} ({'HLS' if u.endswith('.m3u8') else 'MPEG-TS'})", "title": found.get("name", "") if found else "", "url": u}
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
