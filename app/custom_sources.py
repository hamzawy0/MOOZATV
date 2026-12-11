"""
MOOZATV — Custom Sources, beIN Sports Live Pack, M3U Playlists, Stremio Addons & Catalog Ordering.
Persists settings in %LOCALAPPDATA%/MOOZATV/custom_sources.json and catalog_order.json.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import requests
import urllib3

from app.history import get_app_data_dir

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

BEIN_UA = "BuzCup/2.0 (+https://buzcup.net; Flutter; Dart) AppleCoreMedia/1.0"
BEIN_LOGO = "https://raw.githubusercontent.com/Adam-ZS/bein-sports-streaming/main/logo-site.png"

BEIN_CHANNELS = [
    ("beee1", "beIN Sports 1"),
    ("beee2", "beIN Sports 2"),
    ("beee3", "beIN Sports 3"),
    ("beee4", "beIN Sports 4"),
    ("beee5", "beIN Sports 5"),
    ("beee6", "beIN Sports 6"),
    ("beemax1", "beIN Sports MAX 1"),
    ("beemax2", "beIN Sports MAX 2"),
    ("beemax3", "beIN Sports MAX 3"),
    ("beemax4", "beIN Sports MAX 4"),
    ("beemax5", "beIN Sports MAX 5"),
    ("beemax6", "beIN Sports MAX 6"),
]

# Open public Free-to-Air IPTV-org packs
IPTV_ORG_PACKS = [
    ("m3u_iptvorg_ara", "قنوات عربية (Arabic + MBC)", "https://iptv-org.github.io/iptv/languages/ara.m3u"),
    ("m3u_iptvorg_spt", "قنوات رياضية (Sports)", "https://iptv-org.github.io/iptv/categories/sports.m3u"),
    ("m3u_iptvorg_kid", "قنوات أطفال (Kids)", "https://iptv-org.github.io/iptv/categories/kids.m3u"),
    ("m3u_iptvorg_tur", "قنوات تركية (Turkish)", "https://iptv-org.github.io/iptv/countries/tr.m3u"),
    ("m3u_iptvorg_fra", "قنوات فرنسية (France)", "https://iptv-org.github.io/iptv/countries/fr.m3u"),
]


_REQ_HEADERS = {"User-Agent": "MOOZATV/1.0 (Mozilla/5.0)"}

_TITLE_KEYS = ("title", "name", "channel_name", "channel", "label")
_URL_KEYS = ("sources", "url", "stream_url", "stream", "link", "src", "file", "hls", "m3u8")
_LOGO_KEYS = ("thumb", "poster", "logo", "tvg-logo", "tvg_logo", "icon", "image", "img")
_GROUP_KEYS = ("group", "category", "group-title", "group_title", "subtitle", "country")
_STREAM_EXT_RE = re.compile(
    r"^(?:rtmps?|rtsp|udp|mms)://|\.(?:m3u8|m3u|mpd|mp4|mkv|ts|flv|mov|webm)(?:$|[?#&])",
    re.I,
)
_INLINE_STREAM_RE = re.compile(
    r"(https?://[^\s\"'<>`\\)\]]+\.(?:m3u8|m3u|mpd|ts|mp4|flv)(?:\?[^\s\"'<>`\\)\]]*)?|(?:rtmps?|rtsp)://[^\s\"'<>`\\)\]]+)",
    re.I,
)
_MD_LINK_RE = re.compile(
    r"\[([^\]]{1,120})\]\(((?:https?|rtmps?|rtsp)://[^\s)]+)\)",
    re.I,
)
_HTML_LINK_RE = re.compile(
    r"<a\b[^>]*href=[\"']((?:https?|rtmps?|rtsp)://[^\"']+)[\"'][^>]*>(.*?)</a>",
    re.I | re.S,
)
_SKIP_JSON_NAMES = {
    "package.json", "package-lock.json", "tsconfig.json", "tsconfig.node.json",
    "vercel.json", "composer.json", "cargo.json", "bower.json", "renovate.json",
    "robots.json", "eslint.json", "babel.config.json",
}
_BAD_HOST_HINTS = ("example.com", "youtube.com", "youtu.be", "github.com", "githubusercontent.com")


def _first_str(obj: dict, keys: tuple[str, ...]) -> str:
    for k in keys:
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _extract_urls_field(obj: dict) -> list[str]:
    for k in _URL_KEYS:
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return [v.strip()]
        if isinstance(v, list):
            urls = [str(x).strip() for x in v if isinstance(x, str) and str(x).strip()]
            if urls:
                return urls
    return []


def _is_valid_stream_candidate(u: str) -> bool:
    u = u.strip()
    if not u or "${" in u or "{{" in u:
        return False
    low = u.lower()
    if any(b in low for b in _BAD_HOST_HINTS) and not _STREAM_EXT_RE.search(low):
        return False
    return low.startswith(("http://", "https://", "rtmp://", "rtmps://", "rtsp://", "udp://"))


def _make_channel_entry(
    list_id: str,
    idx: int,
    name: str,
    urls: list[str],
    poster: str = "",
    group: str = "",
    description: str = "",
) -> dict:
    clean_urls = [u for u in urls if _is_valid_stream_candidate(u)]
    if not clean_urls:
        return {}
    entry = {
        "id": f"{list_id}:{idx}",
        "type": "tv",
        "name": (name or f"Channel {idx}").strip(),
        "poster": poster.strip(),
        "releaseInfo": (group or "LIVE").strip(),
        "stream_url": clean_urls[0],
    }
    if len(clean_urls) > 1:
        entry["sources"] = clean_urls
    if description:
        entry["description"] = description.strip()
    return entry


class CustomSourcesManager:
    """Manages beIN Sports pack, M3U playlists, remote Stremio addons, direct links & catalog order."""

    def __init__(self):
        self._dir = get_app_data_dir()
        self._playlists_dir = self._dir / "custom_playlists"
        self._sources_file = self._dir / "custom_sources.json"
        self._order_file = self._dir / "catalog_order.json"
        self._lock = threading.Lock()
        self._state: dict = {
            "bein_enabled": True,
            "yalla_enabled": True,
            "iptvorg_enabled": True,
            "m3u_lists": [],        # [{"id", "name", "url"}]
            "addons": [],           # [{"id", "name", "base_url"}]
            "direct_links": [],     # [{"id", "name", "url", "poster"}]
            "disabled_sources": [], # [source_id, ...]
            "unread_catalogs": [],  # [cat_id, ...]
            "unread_items": [],     # [item_id, ...]
        }
        self._order: list[str] = []  # ["type::id", ...]
        self.last_added_cat_id: str = ""
        self._m3u_cache: dict[str, list[dict]] = {}
        self._addon_cache: dict[str, dict] = {}
        self._load()

    def _load(self):
        if self._sources_file.exists():
            try:
                raw = json.loads(self._sources_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._state.update(raw)
            except Exception:
                pass
        if self._order_file.exists():
            try:
                raw_o = json.loads(self._order_file.read_text(encoding="utf-8"))
                if isinstance(raw_o, list):
                    self._order = [str(x) for x in raw_o]
            except Exception:
                pass

    def _save_sources(self):
        try:
            self._sources_file.write_text(
                json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    def _save_order(self):
        try:
            self._order_file.write_text(
                json.dumps(self._order, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    # ── Catalog ordering & Unread/New tracking ───────────────────────────
    @staticmethod
    def cat_key(cat: dict) -> str:
        return f"{cat.get('type', '')}::{cat.get('id', '')}"

    @staticmethod
    def is_user_added_catalog(cat_id: str) -> bool:
        """True for user-added link/playlist/addon catalogs (kept at the end by default)."""
        return (
            cat_id == "moozatv_direct"
            or (cat_id.startswith("m3u_") and not cat_id.startswith("m3u_iptvorg_"))
            or cat_id.startswith("addon_")
        )

    def _custom_seq_map(self) -> dict[str, int]:
        seq: dict[str, int] = {}
        idx = 0
        if self._state.get("direct_links"):
            seq["moozatv_direct"] = idx
            idx += 1
        for m in self._state.get("m3u_lists", []):
            seq[m["id"]] = idx
            idx += 1
        for a in self._state.get("addons", []):
            seq[a["id"]] = idx
            idx += 1
        return seq

    def _mark_catalog_new(self, cat_id: str, cat_type: str = "tv"):
        unread = self._state.setdefault("unread_catalogs", [])
        if cat_id not in unread:
            unread.append(cat_id)
        self.last_added_cat_id = cat_id
        # If user already saved custom order, append new source at the very end
        key = f"{cat_type}::{cat_id}"
        if self._order:
            self._order = [k for k in self._order if k != key]
            self._order.append(key)
            self._save_order()

    def is_unread_catalog(self, cat_id: str) -> bool:
        with self._lock:
            return cat_id in self._state.get("unread_catalogs", [])

    def is_unread_item(self, item_id: str) -> bool:
        with self._lock:
            if item_id in self._state.get("unread_items", []):
                return True
            if ":" in item_id:
                parent = item_id.split(":", 1)[0]
                if parent in self._state.get("unread_catalogs", []):
                    return True
            return False

    def mark_catalog_read(self, cat_id: str) -> bool:
        changed = False
        with self._lock:
            unread = self._state.get("unread_catalogs", [])
            if cat_id in unread:
                self._state["unread_catalogs"] = [c for c in unread if c != cat_id]
                changed = True
            if changed:
                self._save_sources()
        return changed

    def mark_item_read(self, item_id: str) -> bool:
        changed = False
        with self._lock:
            uitems = self._state.get("unread_items", [])
            if item_id in uitems:
                self._state["unread_items"] = [i for i in uitems if i != item_id]
                changed = True
            if item_id.startswith("direct_") and not any(
                i.startswith("direct_") for i in self._state.get("unread_items", [])
            ):
                unread = self._state.get("unread_catalogs", [])
                if "moozatv_direct" in unread:
                    self._state["unread_catalogs"] = [c for c in unread if c != "moozatv_direct"]
                    changed = True
            if changed:
                self._save_sources()
        return changed

    def set_order(self, keys: list[str]):
        with self._lock:
            self._order = list(keys)
            self._save_order()

    def sort_catalogs(self, catalogs: list[dict]) -> list[dict]:
        with self._lock:
            order_map = {k: i for i, k in enumerate(self._order)}
            seq_map = self._custom_seq_map()

        def sort_key(c: dict) -> tuple[int, int]:
            cid = str(c.get("id", ""))
            k = self.cat_key(c)
            if k in order_map:
                return (0, order_map[k])
            if self.is_user_added_catalog(cid):
                base_id = cid.split("::", 1)[0] if "::" in cid else cid
                return (2, seq_map.get(cid, seq_map.get(base_id, 10_000)))
            return (1, 0)

        return sorted(catalogs, key=sort_key)

    # ── beIN Sports Pack (Adam-ZS/bein-sports-streaming) ──────────────────
    @property
    def bein_enabled(self) -> bool:
        return bool(self._state.get("bein_enabled", True))

    def set_bein_enabled(self, enabled: bool):
        with self._lock:
            self._state["bein_enabled"] = bool(enabled)
            self._save_sources()

    @property
    def yalla_enabled(self) -> bool:
        return bool(self._state.get("yalla_enabled", True))

    def set_yalla_enabled(self, enabled: bool):
        with self._lock:
            self._state["yalla_enabled"] = bool(enabled)
            self._save_sources()

    @property
    def iptvorg_enabled(self) -> bool:
        return bool(self._state.get("iptvorg_enabled", True))

    def set_iptvorg_enabled(self, enabled: bool):
        with self._lock:
            self._state["iptvorg_enabled"] = bool(enabled)
            self._save_sources()

    # ── Yalla Shoot Today's Matches (https://yalla5.space/) ───────────────
    @staticmethod
    def get_yalla_matches(search: str | None = None) -> list[dict]:
        """Fetch today's match schedule from yalla5.space (zero ads) and map to channels."""
        try:
            html = requests.get(
                "https://yalla5.space/",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                timeout=12,
            ).text
        except Exception:
            return []

        blocks = re.split(r'(?=<div[^>]+class="[^"]*AY_Match)', html)
        q = (search or "").strip().lower()
        metas: list[dict] = []

        for idx, blk in enumerate(blocks):
            if "AY_Match" not in blk:
                continue
            teams = re.findall(r'<div[^>]+class="TM_Name"[^>]*>(.*?)</div>', blk, re.S)
            if len(teams) < 2:
                continue
            t1 = re.sub(r"<[^>]+>", "", teams[0]).strip()
            t2 = re.sub(r"<[^>]+>", "", teams[1]).strip()

            logos = re.findall(r'(?:data-src|src)=["\']([^"\']+)["\']', blk)
            logos = [lg for lg in logos if not lg.startswith("data:")]
            logo1 = logos[0] if len(logos) >= 1 else BEIN_LOGO
            logo2 = logos[1] if len(logos) >= 2 else logo1
            poster = logo1

            m_time = re.search(r"class=['\"]MT_Time['\"][^>]*>(.*?)</span>", blk, re.S)
            mtime = m_time.group(1).strip() if m_time else ""

            m_stat = re.search(r"class=['\"]MT_Stat['\"][^>]*>(.*?)</div>", blk, re.S)
            mstat = re.sub(r"<[^>]+>", "", m_stat.group(1)).strip() if m_stat else ""

            goals = re.findall(r'class="RS-goals"[^>]*>(.*?)</span>', blk, re.S)
            score_raw = f"{goals[0].strip()} - {goals[1].strip()}" if len(goals) >= 2 else ""
            score = f" ({goals[0].strip()}-{goals[1].strip()})" if len(goals) >= 2 else ""

            infos = re.findall(r"<li><span>(.*?)</span></li>", blk, re.S)
            ch_txt = infos[0].strip() if len(infos) > 0 else ""
            commentator = infos[1].strip() if len(infos) > 1 else ""
            league = infos[2].strip() if len(infos) > 2 else ""

            m_href = re.search(r'href=["\']([^"\']+)["\']', blk)
            href = m_href.group(1) if m_href else ""

            is_live = "جارية" in mstat or "live" in blk[:60].lower()
            prefix = "🔴 " if is_live else "⚽ "
            display = f"{prefix}{t1} × {t2}{score}"
            if q and q not in display.lower() and q not in league.lower() and q not in ch_txt.lower():
                continue

            ch_key = CustomSourcesManager._map_yalla_channel(href, ch_txt)
            ch_clean = ch_txt if ch_txt and ch_txt != "غير معروف" else "beIN Sports"
            b_list = [p.strip() for p in re.split(r"[,/|&+،]+", ch_clean) if p.strip()]
            sub_info = " • ".join(p for p in [mtime, mstat, ch_clean, league] if p and p != "غير معروف")
            metas.append({
                "id": f"yalla:{idx}:{ch_key}:{t1}_vs_{t2}",
                "type": "tv",
                "name": display,
                "poster": poster,
                "releaseInfo": mtime or mstat or "MATCH",
                "description": sub_info or display,
                "_is_live": is_live,
                "_team1": t1,
                "_team2": t2,
                "_logo1": logo1,
                "_logo2": logo2,
                "_score": score_raw,
                "_time": mtime,
                "_stat": mstat,
                "_channel": ch_clean,
                "_broadcasters": b_list,
                "_commentator": commentator if commentator != "غير معروف" else "",
                "_league": league if league != "غير معروف" else "",
                "_league_key": CustomSourcesManager.classify_league_key(league),
            })

        # Enrich with global ESPN Soccer Scoreboard + popular leagues in Egypt & World
        from concurrent.futures import ThreadPoolExecutor

        league_feeds = [
            ("all", ""),
            ("egy.1", "الدوري المصري"),
            ("caf.champions", "دوري أبطال إفريقيا"),
            ("uefa.champions", "دوري أبطال أوروبا"),
            ("eng.1", "الدوري الإنجليزي"),
            ("esp.1", "الدوري الإسباني"),
            ("ksa.1", "الدوري السعودي (روشن)"),
            ("ita.1", "الدوري الإيطالي"),
            ("ger.1", "الدوري الألماني"),
            ("fra.1", "الدوري الفرنسي"),
        ]

        def _fetch_espn_feed(slug_tuple: tuple[str, str]):
            slug, ar_name = slug_tuple
            try:
                er = requests.get(
                    f"https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard",
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=5.5,
                )
                if er.ok:
                    return (slug, ar_name, (er.json() or {}).get("events") or [])
            except Exception:
                pass
            return (slug, ar_name, [])

        seen_pairs = {f"{m.get('_team1','').lower()}::{m.get('_team2','').lower()}" for m in metas}
        espn_results = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            for res in pool.map(_fetch_espn_feed, league_feeds):
                espn_results.append(res)

        for slug, ar_label, events in espn_results:
            for e_idx, ev in enumerate(events):
                comp = (ev.get("competitions") or [{}])[0]
                comps = comp.get("competitors") or []
                if len(comps) < 2:
                    continue
                home = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
                away = next((c for c in comps if c.get("homeAway") == "away"), comps[1])
                ht = str((home.get("team") or {}).get("displayName") or (home.get("team") or {}).get("shortDisplayName") or "")
                at = str((away.get("team") or {}).get("displayName") or (away.get("team") or {}).get("shortDisplayName") or "")
                if not ht or not at:
                    continue
                pair_k = f"{ht.lower()}::{at.lower()}"
                if pair_k in seen_pairs:
                    continue
                seen_pairs.add(pair_k)

                b_names: list[str] = []
                for bc in (comp.get("broadcasts") or []):
                    for nm in (bc.get("names") or []):
                        if nm and str(nm).strip() not in b_names:
                            b_names.append(str(nm).strip())
                st_type = (comp.get("status") or {}).get("type") or {}
                state = str(st_type.get("state") or "").lower()
                is_live_e = (state == "in")
                detail = str(st_type.get("shortDetail") or ev.get("date") or "")
                hs = str(home.get("score") or "")
                aws = str(away.get("score") or "")
                score_e = f"{hs} - {aws}" if state in ("in", "post") and hs and aws else ""
                league_slug = ar_label or str((ev.get("season") or {}).get("slug") or "").replace("-", " ").title()
                if len(league_slug) > 32:
                    league_slug = league_slug[:30] + "…"
                lkey = CustomSourcesManager.classify_league_key(league_slug, slug)
                if not b_names:
                    default_b = "ON Time Sports 1" if lkey == "egy" else ("SSC 1" if lkey == "spl" else "beIN Sports")
                    ch_joined = default_b
                    b_names = [default_b]
                else:
                    ch_joined = ", ".join(b_names[:3])
                blob_e = f"{ht} {at} {league_slug} {ch_joined}".lower()
                if q and q not in blob_e:
                    continue
                ch_key_e = CustomSourcesManager._map_yalla_channel("", ch_joined)
                disp = f"{'🔴 ' if is_live_e else '⚽ '}{ht} × {at}" + (f" ({score_e})" if score_e else "")
                metas.append({
                    "id": f"yalla:{slug}_{e_idx}:{ch_key_e}:{ht}_vs_{at}",
                    "type": "tv",
                    "name": disp,
                    "poster": str((home.get("team") or {}).get("logo") or BEIN_LOGO),
                    "releaseInfo": detail[:20] or "MATCH",
                    "description": f"{ht} vs {at} • {league_slug} • {ch_joined}",
                    "_is_live": is_live_e,
                    "_team1": ht,
                    "_team2": at,
                    "_logo1": str((home.get("team") or {}).get("logo") or BEIN_LOGO),
                    "_logo2": str((away.get("team") or {}).get("logo") or BEIN_LOGO),
                    "_score": score_e,
                    "_time": detail[:16] if not score_e else "",
                    "_stat": str(st_type.get("description") or ""),
                    "_channel": ch_joined,
                    "_broadcasters": b_names,
                    "_commentator": "",
                    "_league": league_slug,
                    "_league_key": lkey,
                })

        # Sort live matches first
        metas.sort(key=lambda m: (0 if m.get("_is_live") else 1))
        return metas

    @staticmethod
    def classify_league_key(league_name: str, slug: str = "") -> str:
        """Map Arabic/English competition names & ESPN slugs to canonical popular league keys."""
        s = f"{slug} {league_name}".lower()
        if "egy.1" in s or "مصري" in s or "نيل" in s or "كأس مصر" in s or "egypt" in s:
            return "egy"
        if "caf." in s or "إفريقيا" in s or "افريقيا" in s or "أفريقيا" in s or "الكونفدرالية" in s or "caf " in s:
            return "caf"
        if "uefa.champions" in s or "أبطال أوروبا" in s or "ابطال اوروبا" in s or "champions league" in s:
            return "ucl"
        if "eng.1" in s or "إنجليزي" in s or "انجليزي" in s or "premier league" in s:
            return "epl"
        if "esp.1" in s or "إسباني" in s or "اسباني" in s or "لا ليجا" in s or "laliga" in s or "la liga" in s:
            return "laliga"
        if "ksa.1" in s or "سعودي" in s or "روشن" in s or "saudi" in s:
            return "spl"
        if "ita.1" in s or "إيطالي" in s or "ايطالي" in s or "serie a" in s:
            return "seriea"
        if "ger.1" in s or "ألماني" in s or "الماني" in s or "bundesliga" in s:
            return "bundesliga"
        if "fra.1" in s or "فرنسي" in s or "ligue 1" in s:
            return "ligue1"
        return "other"

    @staticmethod
    def _map_yalla_channel(href: str, ch_txt: str) -> str:
        s = (href + " " + ch_txt).lower()
        for n in range(1, 7):
            if f"xtra-{n}" in s or f"max-{n}" in s or f"max {n}" in s or f"اكسترا {n}" in s:
                return f"beemax{n}"
        for n in range(1, 7):
            if f"bein-sport-{n}" in s or f"bein-{n}" in s or f"سبورت {n}" in s or f"beinsport{n}" in s:
                return f"beee{n}"
        if "on-time" in s or "ontime" in s or "اون تايم" in s:
            return "search_ontime"
        if "ssc" in s:
            return "search_ssc"
        if "ad-sport" in s or "abu-dhabi" in s or "ابوظبي" in s:
            return "search_adsport"
        if "alkass" in s or "الكأس" in s:
            return "search_alkass"
        return "beee1"

    def get_yalla_streams(self, item_id: str) -> list[dict]:
        parts = item_id.split(":", 3)
        ch_key = parts[2] if len(parts) >= 3 else "beee1"
        if ch_key.startswith("bee"):
            streams = self.get_bein_streams(f"bein:{ch_key}")
            if streams:
                return streams
        # Fallback: search matching FTA channel inside Arabic/Sports IPTV-org packs!
        kw_map = {
            "search_ontime": "on time",
            "search_ssc": "ssc",
            "search_adsport": "abu dhabi sport",
            "search_alkass": "alkass",
        }
        kw = kw_map.get(ch_key, "")
        if kw:
            for pid, _, _ in IPTV_ORG_PACKS[:2]:
                for item in self._ensure_m3u_loaded(pid):
                    if kw in item.get("name", "").lower():
                        return [{"name": f"FTA Live — {item['name']}", "title": item["name"], "url": item["stream_url"]}]
        # Final fallback to beIN 1
        return self.get_bein_streams("bein:beee1")

    @staticmethod
    def get_bein_catalog(search: str | None = None) -> list[dict]:
        q = (search or "").strip().lower()
        metas = []
        for ch_id, ch_name in BEIN_CHANNELS:
            if q and q not in ch_name.lower():
                continue
            metas.append({
                "id": f"bein:{ch_id}",
                "type": "tv",
                "name": ch_name,
                "poster": BEIN_LOGO,
                "releaseInfo": "LIVE HD",
                "description": f"{ch_name} — بث مباشر بجودات متعددة (360p – 1080p FHD)",
            })
        return metas

    @staticmethod
    def get_bein_streams(item_id: str) -> list[dict]:
        ch = item_id.split(":", 1)[1] if ":" in item_id else item_id
        qualities = [("1080", "1080p FHD"), ("720", "720p HD"), ("480", "480p SD"), ("360", "360p")]

        def fetch_q(q_val: str, q_label: str):
            r = requests.get(
                f"https://man1ted.com/get.php?ch={ch}&q={q_val}",
                headers={"User-Agent": BEIN_UA},
                timeout=10,
                verify=False,
            )
            r.raise_for_status()
            data = r.json()
            surl = data.get("stream_url")
            if data.get("ok") and surl:
                return {
                    "name": f"beIN {q_label}",
                    "title": f"Server 1 (man1ted) — {q_label}",
                    "url": surl,
                    "behaviorHints": {
                        "proxyHeaders": {"request": {"User-Agent": BEIN_UA}}
                    },
                }
            return None

        streams: list[dict] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(fetch_q, qv, ql) for qv, ql in qualities]
            for fut in as_completed(futs):
                try:
                    res = fut.result()
                    if res:
                        streams.append(res)
                except Exception:
                    continue

        # Order highest quality first
        rank = {"1080p FHD": 0, "720p HD": 1, "480p SD": 2, "360p": 3}
        streams.sort(key=lambda s: next((v for k, v in rank.items() if k in s["name"]), 9))
        return streams

    # ── Auto-Add Any Link (M3U / JSON / GitHub / Addon / Direct Stream) ──
    def _save_playlist_cache(self, list_id: str, entries: list[dict]):
        try:
            self._playlists_dir.mkdir(parents=True, exist_ok=True)
            (self._playlists_dir / f"{list_id}.json").write_text(
                json.dumps(entries, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:
            pass

    def _load_playlist_cache(self, list_id: str) -> list[dict] | None:
        fp = self._playlists_dir / f"{list_id}.json"
        if not fp.is_file():
            return None
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) and raw else None
        except Exception:
            return None

    def _store_playlist(self, url: str, mname: str, entries: list[dict], kind: str = "m3u") -> tuple[str, str]:
        mid = "m3u_" + hashlib.md5(url.encode()).hexdigest()[:8]
        # Re-index item IDs so every ID matches "<mid>:<n>" consistently
        clean: list[dict] = []
        for idx, it in enumerate(entries, start=1):
            c = dict(it)
            c["id"] = f"{mid}:{idx}"
            clean.append(c)
        with self._lock:
            self._state["m3u_lists"] = [m for m in self._state["m3u_lists"] if m["id"] != mid and m["url"] != url]
            self._state["m3u_lists"].append({"id": mid, "name": mname, "url": url})
            self._mark_catalog_new(mid, "tv")
            self._m3u_cache[mid] = clean
            self._save_sources()
        self._save_playlist_cache(mid, clean)
        return (kind, f"{mname} ({len(clean)})")

    @staticmethod
    def _is_stremio_manifest(obj: object) -> bool:
        return isinstance(obj, dict) and ("catalogs" in obj or "resources" in obj)

    @staticmethod
    def _normalize_url(url: str) -> str:
        url = url.strip()
        if "github.com/" in url and "/blob/" in url:
            url = url.replace("github.com/", "raw.githubusercontent.com/").replace("/blob/", "/")
        m_pb = re.match(r"^https?://pastebin\.com/([a-zA-Z0-9]+)$", url)
        if m_pb:
            url = f"https://pastebin.com/raw/{m_pb.group(1)}"
        return url

    @staticmethod
    def _safe_fetch_text(url: str, max_bytes: int = 4 * 1024 * 1024, timeout: int = 12) -> tuple[str, str]:
        """Fetch text safely up to *max_bytes*; returns (content_type, text)."""
        r = requests.get(url, timeout=timeout, headers=_REQ_HEADERS, stream=True)
        r.raise_for_status()
        ctype = (r.headers.get("Content-Type") or "").lower()
        is_text_playlist = "mpegurl" in ctype or "dash+xml" in ctype or url.lower().split("?", 1)[0].endswith((".m3u", ".m3u8", ".mpd", ".xspf", ".json", ".txt", ".md"))
        if not is_text_playlist and (any(ctype.startswith(p) for p in ("video/", "audio/", "image/")) or "octet-stream" in ctype):
            r.close()
            return (ctype, "")
        chunks: list[bytes] = []
        total = 0
        for ch in r.iter_content(chunk_size=65536):
            if not ch:
                continue
            chunks.append(ch)
            total += len(ch)
            if total >= max_bytes:
                break
        r.close()
        return (ctype, b"".join(chunks).decode("utf-8", errors="ignore"))

    @staticmethod
    def _parse_github_ref(url: str) -> tuple[str, str, str, str] | None:
        m = re.match(
            r"^https?://github\.com/([^/]+)/([^/]+?)(?:\.git|/?$|/tree/([^/]+)(?:/(.*))?$)",
            url.strip(),
        )
        if not m:
            return None
        owner, repo = m.group(1), m.group(2)
        if repo.endswith(".git"):
            repo = repo[:-4]
        return (owner, repo, m.group(3) or "", (m.group(4) or "").strip("/"))

    def _add_github_repo(self, owner: str, repo: str, branch: str, subpath: str, orig_url: str, name: str) -> tuple[str, str]:
        if owner.lower() == "adam-zs" and repo.lower() == "bein-sports-streaming":
            self.set_bein_enabled(True)
            return ("bein", "beIN Sports (12 Channels)")

        if not branch:
            try:
                info = requests.get(f"https://api.github.com/repos/{owner}/{repo}", timeout=10, headers=_REQ_HEADERS).json()
                if isinstance(info, dict) and info.get("default_branch"):
                    branch = info["default_branch"]
            except Exception:
                pass
        branch = branch or "main"

        paths: list[str] = []
        try:
            tree = requests.get(
                f"https://api.github.com/repos/{owner}/{repo}/git/trees/{branch}?recursive=1",
                timeout=12, headers=_REQ_HEADERS,
            ).json()
            if isinstance(tree, dict) and isinstance(tree.get("tree"), list):
                paths = [t["path"] for t in tree["tree"] if t.get("type") == "blob" and t.get("path")]
        except Exception:
            pass
        if not paths:
            try:
                root_url = f"https://api.github.com/repos/{owner}/{repo}/contents/{subpath}".rstrip("/")
                files = requests.get(root_url, timeout=10, headers=_REQ_HEADERS).json()
                if isinstance(files, list):
                    paths = [f["path"] for f in files if f.get("type") == "file" and f.get("path")]
            except Exception:
                pass

        if not paths:
            # Zero-API fallback (avoids GitHub 60 req/hr rate limits)
            for test_br in ([branch] if branch else ["main", "master"]):
                try:
                    probe = requests.get(
                        f"https://raw.githubusercontent.com/{owner}/{repo}/{test_br}/README.md",
                        timeout=6, headers=_REQ_HEADERS,
                    )
                    if probe.status_code == 200:
                        branch = test_br
                        break
                except Exception:
                    continue
            paths = [
                f"{subpath + '/' if subpath else ''}{fname}"
                for fname in (
                    "repo.json", "repo", "cs.json", "cnc.json",
                    "channels.m3u", "playlist.m3u", "iptv.m3u", "sports.m3u", "index.m3u",
                    "channels.json", "playlist.json", "streams.json", "README.md",
                )
            ]

        if subpath:
            paths = [p for p in paths if p == subpath or p.startswith(subpath + "/")]

        raw_base = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/"

        # 1) CloudStream / CNCVerse repository check
        for p in paths:
            if p.rsplit("/", 1)[-1].lower() in ("repo.json", "repo", "cs.json", "cnc.json"):
                dl_url = raw_base + p
                try:
                    rj = requests.get(dl_url, timeout=10, headers=_REQ_HEADERS).json()
                    if isinstance(rj, dict) and "pluginLists" in rj:
                        return ("repo", dl_url)
                except Exception:
                    pass

        # 2) Prioritize real playlist / channel data files; ignore JS/TS web app bundles
        m3u_files = [p for p in paths if p.lower().endswith((".m3u", ".m3u8")) and "/node_modules/" not in p]
        json_files = [
            p for p in paths
            if p.lower().endswith((".json", ".xspf"))
            and p.rsplit("/", 1)[-1].lower() not in _SKIP_JSON_NAMES
            and "/node_modules/" not in p
        ]
        doc_files = [
            p for p in paths
            if p.lower().endswith((".md", ".txt"))
            and p.rsplit("/", 1)[-1].lower() in ("readme.md", "channels.md", "playlist.md", "tv.md", "iptv.md", "channels.txt", "playlist.txt", "streams.txt")
        ]

        candidates = (m3u_files[:10] + json_files[:6] + doc_files[:3])[:12]
        if not candidates and not m3u_files:
            # Also allow top-level short .txt files if repo has no standard playlist extension
            candidates = [p for p in paths if "/" not in p and p.lower().endswith(".txt")][:4]

        all_entries: list[dict] = []
        seen_urls: set[str] = set()
        stremio_found: tuple[str, dict] | None = None

        def fetch_parse(rel_path: str) -> list[dict]:
            dl_url = raw_base + rel_path
            _, txt = self._safe_fetch_text(dl_url, timeout=10)
            if not txt:
                return []
            # Handle Stremio manifest inside JSON candidate if applicable
            if rel_path.lower().endswith("manifest.json"):
                try:
                    obj = json.loads(txt)
                    if self._is_stremio_manifest(obj):
                        return [{"_stremio_base": dl_url.rsplit("/manifest.json", 1)[0], "_manifest": obj}]
                except Exception:
                    return []
            return self._extract_channels_from_text(txt, "tmp", source_url=dl_url)

        if candidates:
            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = {pool.submit(fetch_parse, p): p for p in candidates}
                for fut in as_completed(futs):
                    try:
                        parsed = fut.result()
                    except Exception:
                        continue
                    for ch in parsed:
                        if "_stremio_base" in ch and not stremio_found:
                            stremio_found = (ch["_stremio_base"], ch["_manifest"])
                            continue
                        su = ch.get("stream_url", "")
                        if su and su not in seen_urls:
                            seen_urls.add(su)
                            all_entries.append(ch)
                            if len(all_entries) >= 5000:
                                break

        if all_entries:
            title = name or (f"{repo}/{subpath}" if subpath else repo)
            return self._store_playlist(orig_url, title, all_entries)
        if stremio_found:
            return self._register_stremio_addon(stremio_found[0], stremio_found[1], name)

        raise ValueError(
            "لم يتم العثور على أي قنوات أو قوائم تشغيل داخل هذا المستودع.\n"
            "(قد يكون مشروع تطبيق ويب أو كود برمجي وليس قائمة قنوات .m3u / JSON / repo.json)\n\n"
            f"{orig_url}"
        )

    def _register_stremio_addon(self, base: str, man: dict, name: str = "") -> tuple[str, str]:
        aname = name or man.get("name") or urlparse(base).netloc
        aid = "addon_" + hashlib.md5(base.encode()).hexdigest()[:8]
        with self._lock:
            self._state["addons"] = [a for a in self._state["addons"] if a["base_url"] != base]
            self._state["addons"].append({"id": aid, "name": aname, "base_url": base})
            self._addon_cache[aid] = man
            first_cid = ""
            for c in man.get("catalogs", []):
                cid = f"{aid}::{c.get('id')}"
                if not first_cid:
                    first_cid = cid
                self._mark_catalog_new(cid, c.get("type", "movie"))
            if first_cid:
                self.last_added_cat_id = first_cid
            self._save_sources()
        return ("addon", aname)

    def _store_direct(self, url: str, name: str = "", default_name: str = "Channel") -> tuple[str, str]:
        dname = name or Path(urlparse(url).path).stem or urlparse(url).netloc or default_name
        did = "direct_" + hashlib.md5(url.encode()).hexdigest()[:10]
        with self._lock:
            self._state["direct_links"] = [d for d in self._state["direct_links"] if d["url"] != url]
            self._state["direct_links"].append({"id": did, "name": dname, "url": url, "poster": ""})
            uitems = self._state.setdefault("unread_items", [])
            if did not in uitems:
                uitems.append(did)
            self._mark_catalog_new("moozatv_direct", "tv")
            self._save_sources()
        return ("direct", dname)

    def add_link(self, url: str, name: str = "") -> tuple[str, str]:
        """Auto-detect GitHub repos, JSON/M3U/XSPF/Markdown playlists, Stremio addons, or direct streams."""
        raw_input = url.strip()
        if not raw_input:
            raise ValueError("الرابط فارغ.")

        url = self._normalize_url(raw_input)

        # 1. GitHub repository / folder URL (smart recursive extractor)
        gh = self._parse_github_ref(url)
        if gh:
            return self._add_github_repo(gh[0], gh[1], gh[2], gh[3], raw_input, name)

        # 2. Local playlist or video file
        local_path = Path(url)
        if local_path.is_file():
            ext = local_path.suffix.lower()
            if ext in (".m3u", ".m3u8", ".json", ".txt", ".xspf", ".md"):
                txt = local_path.read_text(encoding="utf-8", errors="ignore")
                entries = self._extract_channels_from_text(txt, "tmp", source_url=url)
                if entries:
                    return self._store_playlist(url, name or local_path.stem, entries)
            if ext in (".mp4", ".mkv", ".ts", ".avi", ".mov", ".webm", ".flv", ".m3u8", ".mpd"):
                return self._store_direct(url, name or local_path.stem)
            raise ValueError("لم يتم العثور على قنوات أو فيديو صالح في الملف المحدد.")

        # 3. Direct non-HTTP streaming protocols (rtmp://, rtsp://, udp://)
        if url.lower().startswith(("rtmp://", "rtmps://", "rtsp://", "udp://", "mms://")):
            return self._store_direct(url, name, default_name="Stream")

        # 4. Stremio manifest.json
        if url.endswith("manifest.json") or "/manifest.json" in url:
            base = url.split("/manifest.json")[0].rstrip("/")
            r = requests.get(f"{base}/manifest.json", timeout=12, headers=_REQ_HEADERS)
            r.raise_for_status()
            man = r.json()
            if self._is_stremio_manifest(man):
                return self._register_stremio_addon(base, man, name)

        # 5. Fetch HTTP content safely & auto-detect format
        ctype, body = self._safe_fetch_text(url, timeout=15)

        # CloudStream / CNCVerse repo.json
        if body.lstrip().startswith("{"):
            try:
                rj = json.loads(body)
                if isinstance(rj, dict) and "pluginLists" in rj:
                    return ("repo", url)
                if self._is_stremio_manifest(rj) and url.endswith(".json"):
                    base = url.rsplit("/", 1)[0]
                    return self._register_stremio_addon(base, rj, name)
            except Exception:
                pass

        # Single live HLS stream (.m3u8 media/master without EXTINF channel titles) or binary video
        is_single_hls = ("#EXT-X-TARGETDURATION" in body or "#EXT-X-MEDIA-SEQUENCE" in body or "#EXT-X-STREAM-INF" in body) and "#EXTINF:-1" not in body
        is_binary_media = any(ctype.startswith(p) for p in ("video/", "audio/")) and "mpegurl" not in ctype
        if is_single_hls or (is_binary_media and not body):
            return self._store_direct(url, name)

        # Universal extractor: M3U, JSON (any schema), XSPF, Markdown, HTML links
        entries = self._extract_channels_from_text(body, "tmp", source_url=url)
        if entries:
            mname = name or Path(urlparse(url).path).stem or urlparse(url).netloc or "Playlist"
            return self._store_playlist(url, mname, entries)

        # Direct playable video extension URL even if HEAD/text inspection returned empty
        if _STREAM_EXT_RE.search(url):
            return self._store_direct(url, name)

        raise ValueError(
            "لم يتم العثور على قنوات أو روابط بث مباشر في هذا الرابط.\n"
            "يدعم البرنامج: روابط M3U/M3U8، ملفات وقوائم JSON، مستودعات GitHub/CloudStream، وإضافات Stremio."
        )

    def is_source_enabled(self, source_id: str) -> bool:
        with self._lock:
            return source_id not in (self._state.get("disabled_sources") or [])

    def set_source_enabled(self, source_id: str, enabled: bool):
        with self._lock:
            dis = list(self._state.get("disabled_sources") or [])
            if enabled:
                dis = [x for x in dis if x != source_id]
            elif source_id not in dis:
                dis.append(source_id)
            self._state["disabled_sources"] = dis
            self._save_sources()

    def toggle_source_enabled(self, source_id: str) -> bool:
        now_en = not self.is_source_enabled(source_id)
        self.set_source_enabled(source_id, now_en)
        return now_en

    def remove_source(self, source_id: str):
        with self._lock:
            self._state["m3u_lists"] = [m for m in self._state["m3u_lists"] if m["id"] != source_id]
            self._state["addons"] = [a for a in self._state["addons"] if a["id"] != source_id]
            self._state["direct_links"] = [d for d in self._state["direct_links"] if d["id"] != source_id]
            self._state["disabled_sources"] = [x for x in self._state.get("disabled_sources", []) if x != source_id]
            self._state["unread_catalogs"] = [
                c for c in self._state.get("unread_catalogs", [])
                if c != source_id and not c.startswith(f"{source_id}::")
            ]
            self._state["unread_items"] = [i for i in self._state.get("unread_items", []) if i != source_id]
            if not self._state["direct_links"]:
                self._state["unread_catalogs"] = [c for c in self._state["unread_catalogs"] if c != "moozatv_direct"]
            self._m3u_cache.pop(source_id, None)
            self._save_sources()
        try:
            fp = self._playlists_dir / f"{source_id}.json"
            if fp.is_file():
                fp.unlink()
        except Exception:
            pass

    def get_all_custom_entries(self) -> dict:
        with self._lock:
            return {
                "bein_enabled": self.bein_enabled,
                "m3u_lists": list(self._state["m3u_lists"]),
                "addons": list(self._state["addons"]),
                "direct_links": list(self._state["direct_links"]),
            }

    # ── Universal Channel Parsers (M3U / JSON / XSPF / Markdown / HTML) ──
    @staticmethod
    def _extract_channels_from_text(text: str, list_id: str, source_url: str = "") -> list[dict]:
        """Try JSON, M3U, XSPF XML, and Markdown/HTML stream extractors cleanly."""
        if not text or not text.strip():
            return []
        stripped = text.lstrip()

        # 1) JSON playlists (including JSON inside README.md like bermufine/sports)
        if stripped.startswith(("{", "[")):
            try:
                data = json.loads(stripped)
                res = CustomSourcesManager._parse_json_channels(data, list_id)
                if res:
                    return res
            except Exception:
                pass

        # 2) Standard M3U / M3U8 EXTINF playlists
        if "#EXTINF" in text or ("#EXTM3U" in text and "#EXT-X-TARGETDURATION" not in text and "#EXT-X-STREAM-INF" not in text):
            res = CustomSourcesManager._parse_m3u(text, list_id)
            if res:
                return res

        # 3) XSPF / XML playlists
        if "<track>" in text.lower() and "<location>" in text.lower():
            res = CustomSourcesManager._parse_xspf(text, list_id)
            if res:
                return res

        # 4) Markdown / HTML / Raw URL stream lists (only real media endpoints)
        return CustomSourcesManager._parse_inline_streams(text, list_id)

    @staticmethod
    def _parse_json_channels(data: object, list_id: str) -> list[dict]:
        entries: list[dict] = []
        seen: set[str] = set()

        def add_obj(obj: dict, fallback_group: str = ""):
            urls = _extract_urls_field(obj)
            if not urls or urls[0] in seen:
                return
            title = _first_str(obj, _TITLE_KEYS)
            poster = _first_str(obj, _LOGO_KEYS)
            group = _first_str(obj, _GROUP_KEYS) or fallback_group
            desc = obj.get("description", "") if isinstance(obj.get("description"), str) else ""
            item = _make_channel_entry(list_id, len(entries) + 1, title, urls, poster, group, desc)
            if item:
                seen.add(urls[0])
                entries.append(item)

        def walk_list(items: list, fallback_group: str = ""):
            for it in items:
                if isinstance(it, dict):
                    add_obj(it, fallback_group)

        if isinstance(data, list):
            walk_list(data)
            return entries

        if not isinstance(data, dict):
            return entries

        # Case A: categories[].videos[] / channels[] / items[] (e.g. bermufine/sports)
        cats = data.get("categories")
        if isinstance(cats, list):
            for cat in cats:
                if not isinstance(cat, dict):
                    continue
                cname = _first_str(cat, ("name", "title", "category"))
                for list_key in ("videos", "channels", "items", "streams", "entries"):
                    sub = cat.get(list_key)
                    if isinstance(sub, list):
                        walk_list(sub, cname)

        # Case B: top-level array field (channels, videos, items, streams, playlist...)
        for key in ("channels", "videos", "items", "streams", "playlist", "list", "data", "movies", "tv"):
            sub = data.get(key)
            if isinstance(sub, list):
                walk_list(sub)

        # Case C: flat mapping {"Channel Name": "https://...m3u8"}
        if not entries and all(isinstance(v, str) for v in data.values()):
            for k, v in data.items():
                if v not in seen and _STREAM_EXT_RE.search(v):
                    item = _make_channel_entry(list_id, len(entries) + 1, str(k), [v])
                    if item:
                        seen.add(v)
                        entries.append(item)

        return entries

    @staticmethod
    def _parse_xspf(text: str, list_id: str) -> list[dict]:
        entries: list[dict] = []
        for blk in re.findall(r"<track>(.*?)</track>", text, re.I | re.S):
            m_loc = re.search(r"<location>(.*?)</location>", blk, re.I | re.S)
            if not m_loc:
                continue
            loc = m_loc.group(1).strip()
            m_title = re.search(r"<title>(.*?)</title>", blk, re.I | re.S)
            m_img = re.search(r"<image>(.*?)</image>", blk, re.I | re.S)
            item = _make_channel_entry(
                list_id, len(entries) + 1,
                m_title.group(1).strip() if m_title else "",
                [loc],
                m_img.group(1).strip() if m_img else "",
            )
            if item:
                entries.append(item)
        return entries

    @staticmethod
    def _parse_inline_streams(text: str, list_id: str) -> list[dict]:
        entries: list[dict] = []
        seen: set[str] = set()

        def try_add(title: str, u: str):
            u = u.strip().rstrip(".,;\"'")
            if u in seen or not _STREAM_EXT_RE.search(u):
                return
            item = _make_channel_entry(list_id, len(entries) + 1, title, [u])
            if item:
                seen.add(u)
                entries.append(item)

        for label, u in _MD_LINK_RE.findall(text):
            try_add(label, u)
        for u, label in _HTML_LINK_RE.findall(text):
            clean_lbl = re.sub(r"<[^>]+>", "", label).strip()
            try_add(clean_lbl, u)
        for ln in text.splitlines():
            for m in _INLINE_STREAM_RE.findall(ln):
                u = m if isinstance(m, str) else m[0]
                if u in seen:
                    continue
                # Extract preceding label on same line if present (e.g. "beIN 1: https://...")
                prefix = ln.split(u, 1)[0].strip(" :-\t|#*>")
                title = prefix if 1 <= len(prefix) <= 60 else Path(urlparse(u).path).stem
                try_add(title, u)
        return entries

    @staticmethod
    def _parse_m3u(text: str, list_id: str) -> list[dict]:
        entries: list[dict] = []
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        cur_name = ""
        cur_logo = ""
        cur_group = ""
        idx = 0
        for ln in lines:
            if ln.startswith("#EXTINF"):
                m_logo = re.search(r'tvg-logo="([^"]*)"', ln)
                m_grp = re.search(r'group-title="([^"]*)"', ln)
                cur_logo = m_logo.group(1) if m_logo else ""
                cur_group = m_grp.group(1) if m_grp else ""
                cur_name = ln.split(",")[-1].strip() or f"Channel {idx + 1}"
            elif not ln.startswith("#"):
                idx += 1
                entries.append({
                    "id": f"{list_id}:{idx}",
                    "type": "tv",
                    "name": cur_name or f"Channel {idx}",
                    "poster": cur_logo,
                    "releaseInfo": cur_group or "LIVE",
                    "stream_url": ln,
                })
                cur_name, cur_logo, cur_group = "", "", ""
        return entries

    def _ensure_m3u_loaded(self, list_id: str) -> list[dict]:
        if list_id in self._m3u_cache:
            return self._m3u_cache[list_id]
        cached = self._load_playlist_cache(list_id)
        if cached:
            self._m3u_cache[list_id] = cached
            return cached
        with self._lock:
            item = next((m for m in self._state["m3u_lists"] if m["id"] == list_id), None)
        if not item:
            pack = next((p for p in IPTV_ORG_PACKS if p[0] == list_id), None)
            if pack:
                item = {"id": pack[0], "name": pack[1], "url": pack[2]}
        if not item:
            return []
        url = item["url"]
        try:
            if Path(url).is_file():
                text = Path(url).read_text(encoding="utf-8", errors="ignore")
                entries = self._extract_channels_from_text(text, list_id, source_url=url)
            elif self._parse_github_ref(url):
                # Re-extract GitHub repo if local snapshot is missing
                gh = self._parse_github_ref(url)
                self._add_github_repo(gh[0], gh[1], gh[2], gh[3], url, item.get("name", ""))
                return self._m3u_cache.get(list_id, [])
            else:
                _, text = self._safe_fetch_text(self._normalize_url(url), timeout=15)
                entries = self._extract_channels_from_text(text, list_id, source_url=url)
            self._m3u_cache[list_id] = entries
            if entries and not any(p[0] == list_id for p in IPTV_ORG_PACKS):
                self._save_playlist_cache(list_id, entries)
            return entries
        except Exception:
            return []

    # ── Catalogs & Streams Provider Integration ───────────────────────────
    def get_extra_catalogs(self) -> list[dict]:
        cats: list[dict] = []
        if self.yalla_enabled:
            cats.append({
                "id": "moozatv_yallashoot",
                "type": "tv",
                "name": "⚽ مباريات اليوم (Yalla Shoot)",
                "extra": [{"name": "search"}],
            })
        if self.bein_enabled:
            cats.append({
                "id": "moozatv_bein",
                "type": "tv",
                "name": "⚽ beIN Sports Live",
                "extra": [{"name": "search"}],
            })
        if self.iptvorg_enabled:
            for pid, pname, _ in IPTV_ORG_PACKS:
                cats.append({
                    "id": pid,
                    "type": "tv",
                    "name": f"📺 {pname}",
                    "extra": [{"name": "search"}],
                })
        with self._lock:
            disabled = set(self._state.get("disabled_sources") or [])
            m3us = [m for m in self._state["m3u_lists"] if m["id"] not in disabled]
            addons = [a for a in self._state["addons"] if a["id"] not in disabled]
            directs = [d for d in self._state["direct_links"] if d["id"] not in disabled]

        if directs:
            cats.append({
                "id": "moozatv_direct",
                "type": "tv",
                "name": "🔗 روابطي المباشرة",
                "extra": [{"name": "search"}],
            })
        for m in m3us:
            cats.append({
                "id": m["id"],
                "type": "tv",
                "name": f"📺 {m['name']}",
                "extra": [{"name": "search"}],
            })
        for a in addons:
            man = self._addon_cache.get(a["id"])
            if not man:
                try:
                    man = requests.get(f"{a['base_url']}/manifest.json", timeout=8).json()
                    self._addon_cache[a["id"]] = man
                except Exception:
                    man = {}
            for c in man.get("catalogs", []):
                c_copy = dict(c)
                c_copy["id"] = f"{a['id']}::{c.get('id')}"
                cats.append(c_copy)
        return cats

    def get_catalog_genres(self, cat_id: str) -> list[str]:
        """Return distinct sub-section / group names inside an M3U playlist."""
        if not cat_id.startswith("m3u_"):
            return []
        items = self._ensure_m3u_loaded(cat_id)
        seen: list[str] = []
        seen_low: set[str] = set()
        for it in items:
            grp = str(it.get("releaseInfo") or "").strip()
            low = grp.lower()
            if grp and low not in ("live", "direct") and low not in seen_low:
                seen_low.add(low)
                seen.append(grp)
                if len(seen) >= 30:
                    break
        return seen

    def get_catalog_items(
        self,
        cat_type: str,
        cat_id: str,
        search: str | None = None,
        genre: str | None = None,
    ) -> list[dict] | None:
        if cat_id == "moozatv_yallashoot":
            return self.get_yalla_matches(search)
        if cat_id == "moozatv_bein":
            return self.get_bein_catalog(search)
        if cat_id == "moozatv_direct":
            q = (search or "").strip().lower()
            with self._lock:
                disabled = set(self._state.get("disabled_sources") or [])
                links = [d for d in self._state["direct_links"] if d["id"] not in disabled]
                u_items = set(self._state.get("unread_items", []))
            return [
                {
                    "id": d["id"],
                    "type": "tv",
                    "name": d["name"],
                    "poster": d.get("poster", ""),
                    "releaseInfo": "DIRECT",
                    "_is_new": d["id"] in u_items,
                }
                for d in links
                if not q or q in d["name"].lower()
            ]
        if cat_id.startswith("m3u_"):
            items = self._ensure_m3u_loaded(cat_id)
            if genre:
                g = genre.strip().lower()
                items = [it for it in items if g == str(it.get("releaseInfo") or "").strip().lower()]
            q = (search or "").strip().lower()
            if q:
                items = [it for it in items if q in it["name"].lower()]
            is_cat_new = self.is_unread_catalog(cat_id)
            if is_cat_new:
                return [dict(it, _is_new=True) for it in items]
            return items
        if "::" in cat_id and cat_id.startswith("addon_"):
            aid, real_cid = cat_id.split("::", 1)
            with self._lock:
                a = next((x for x in self._state["addons"] if x["id"] == aid), None)
            if a:
                base = a["base_url"]
                extras: list[str] = []
                if genre:
                    extras.append(f"genre={genre}")
                if search:
                    extras.append(f"search={search}")
                suffix = f"/{'&'.join(extras)}.json" if extras else ".json"
                url = f"{base}/catalog/{cat_type}/{real_cid}{suffix}"
                return requests.get(url, timeout=15).json().get("metas", [])
        return None

    def get_streams_for_item(self, item_type: str, item_id: str) -> list[dict] | None:
        if item_id.startswith("yalla:"):
            return self.get_yalla_streams(item_id)
        if item_id.startswith("bein:"):
            return self.get_bein_streams(item_id)
        if item_id.startswith("direct_"):
            with self._lock:
                d = next((x for x in self._state["direct_links"] if x["id"] == item_id), None)
            if d:
                return [{"name": "Direct Link", "title": d["name"], "url": d["url"]}]
            return []
        if item_id.startswith("m3u_") and ":" in item_id:
            list_id = item_id.split(":", 1)[0]
            items = self._ensure_m3u_loaded(list_id)
            match = next((x for x in items if x["id"] == item_id), None)
            if match:
                urls = match.get("sources") or [match["stream_url"]]
                return [
                    {
                        "name": f"Server {i + 1}" if len(urls) > 1 else "M3U Stream",
                        "title": match["name"],
                        "url": u,
                    }
                    for i, u in enumerate(urls)
                ]
            return []
        return None

    def get_item_meta(self, item_type: str, item_id: str) -> dict | None:
        """Build clean local metadata for direct/live/M3U items so the watch screen always opens."""
        if item_id.startswith("bein:"):
            ch_id = item_id.split(":", 1)[1]
            ch_name = next((n for k, n in BEIN_CHANNELS if k == ch_id), ch_id)
            return {
                "id": item_id,
                "type": "tv",
                "name": ch_name,
                "poster": BEIN_LOGO,
                "releaseInfo": "LIVE HD",
                "description": f"{ch_name} — بث مباشر بجودات متعددة (360p – 1080p FHD)",
                "videos": [],
            }
        if item_id.startswith("yalla:"):
            parts = item_id.split(":", 3)
            label = (parts[3] if len(parts) >= 4 else item_id).replace("_vs_", " × ")
            return {
                "id": item_id,
                "type": "tv",
                "name": f"⚽ {label}",
                "poster": BEIN_LOGO,
                "releaseInfo": "MATCH LIVE",
                "description": label,
                "videos": [],
            }
        if item_id.startswith("direct_"):
            with self._lock:
                d = next((x for x in self._state["direct_links"] if x["id"] == item_id), None)
            if d:
                return {
                    "id": d["id"],
                    "type": "tv",
                    "name": d["name"],
                    "poster": d.get("poster", ""),
                    "releaseInfo": "DIRECT",
                    "description": d["url"],
                    "videos": [],
                }
        if item_id.startswith("m3u_") and ":" in item_id:
            list_id = item_id.split(":", 1)[0]
            match = next((x for x in self._ensure_m3u_loaded(list_id) if x["id"] == item_id), None)
            if match:
                return {
                    "id": match["id"],
                    "type": "tv",
                    "name": match.get("name", ""),
                    "poster": match.get("poster", ""),
                    "releaseInfo": match.get("releaseInfo", "LIVE"),
                    "description": match.get("description") or match.get("stream_url", ""),
                    "videos": [],
                }
        return None


# Global instance
custom_sources = CustomSourcesManager()
