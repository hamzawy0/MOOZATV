# MOOZATV

Smart TV-inspired desktop streaming player built with **PySide6**, **libmpv (`python-mpv`)**, and an embedded headless **CNCVerse Bridge** engine for Windows.

> تجربة بث تلفزيونية ذكية لسطح المكتب بواجهة AeroGlass / Smart TV عصرية ومشغل `libmpv` احترافي.

---

## Features / المميزات

- **Smart TV AeroGlass UI**: Translucent Acrylic / Mica / Cinema Dark themes with live-switchable button styles (`Aero`, `Capsule`, `Neon`) and persistent English / Arabic (`RTL`) preferences.
- **Home & Library Shelves**: Borderless poster shelves with floating translucent `‹` / `›` navigation arrows, **Continue Watching** progress bar, and instant category browsing.
- **App Drawer & Live Matches**: Smart TV app tiles with real platform icons plus a standalone **Today's Matches** scoreboard page (ad-free live sports streams).
- **Cinematic Details & Episodes Page**: Full-bleed atmospheric backdrop banner, cast & stars strip with auto-enriched actor portraits (`TVMaze` / `Cinemeta`), season selector tabs, episode search, and resume tracking.
- **VIP Embedded `mpv` Video Player**: Always-LTR HUD, timeline hover time-preview, in-player **Episodes / Channels / Playlist** quick-switcher, audio/subtitle track modals (`.srt`/`.ass`), VLC-style video filters (`Ctrl+E`), background offline downloads, and `0–200%` volume boost.
- **Extensions & Repositories Manager**: Built-in CloudStream/CNCVerse repos, M3U/JSON/Stremio link auto-importer, enable/disable toggles with delete confirmation, automatic hot-reload, and desktop plugin manifest diagnostics & repair (`plugin_diagnostics.py`).

---

## Download Ready-to-Run Windows Build

Download the latest standalone `.exe` package (`MOOZATV-v2.2-win64.zip`) from [**GitHub Releases**](https://github.com/hamzawy0/MOOZATV/releases).

---

## Run from Source (Windows)

```bash
pip install -r requirements.txt
# Place libmpv-2.dll in the project root (or on PATH) and ensure CNCVerse Bridge runtime is installed
python moozatv.py
```

---

## Build Standalone Executable

```powershell
python -m PyInstaller MOOZATV.spec --distpath dist_release --noconfirm
```
