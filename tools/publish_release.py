"""
MOOZATV — 1-Click Build, Zip, Git Push & GitHub Release Publisher.

Usage example:
    python tools/publish_release.py --version 2.4 --notes "Bug fixes and new sources"
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
import requests
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "app" / "version.py"
DEFAULT_BRIDGE_SRC = Path(r"C:\Program Files\CNCVerse Bridge")


def run_cmd(cmd: list[str], cwd: Path = ROOT, check: bool = True) -> subprocess.CompletedProcess:
    print(f"$ {' '.join(cmd)}")
    return subprocess.run(cmd, cwd=str(cwd), check=check)


def get_github_token() -> str:
    """Retrieve stored GitHub OAuth credentials cleanly from Git Credential Manager."""
    proc = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        text=True,
        capture_output=True,
        check=True,
    )
    for line in proc.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("No GitHub credential found in git credential manager.")


def read_current_version() -> tuple[str, str]:
    text = VERSION_FILE.read_text(encoding="utf-8")
    ver_m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
    repo_m = re.search(r'GITHUB_REPO\s*=\s*"([^"]+)"', text)
    if not ver_m or not repo_m:
        raise RuntimeError("Could not parse APP_VERSION / GITHUB_REPO from app/version.py")
    return ver_m.group(1), repo_m.group(1)


def set_app_version(new_version: str) -> None:
    text = VERSION_FILE.read_text(encoding="utf-8")
    updated = re.sub(
        r'(APP_VERSION\s*=\s*)"[^"]+"',
        rf'\1"{new_version}"',
        text,
        count=1,
    )
    VERSION_FILE.write_text(updated, encoding="utf-8")


def build_dist(dist_root: Path) -> Path:
    run_cmd([sys.executable, "-m", "PyInstaller", "MOOZATV.spec", "--distpath", str(dist_root), "--noconfirm"])
    app_dir = dist_root / "MOOZATV"
    bridge_dst = app_dir / "bridge_runtime"
    for sub in ("runtime", "app"):
        src = DEFAULT_BRIDGE_SRC / sub
        dst = bridge_dst / sub
        if src.exists():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)
            print(f"Copied bridge/{sub} -> {dst}")
        else:
            print(f"WARNING: {src} not found — skipping bridge copy.")
    return app_dir


def zip_dist(app_dir: Path, zip_path: Path) -> Path:
    if zip_path.exists():
        zip_path.unlink()
    parent_dir = app_dir.parent
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in sorted(app_dir.rglob("*")):
            if file_path.is_file():
                arcname = file_path.relative_to(parent_dir)
                zf.write(file_path, arcname.as_posix())
    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"Created {zip_path.name} ({size_mb:.1f} MB)")
    return zip_path


def gh_request(url: str, token: str, method: str = "GET", body: bytes | None = None, content_type: str = "application/json") -> dict:
    resp = requests.request(
        method,
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "MOOZATV-ReleasePublisher/1.0",
            "Content-Type": content_type,
        },
        timeout=(30, 600),
    )
    if resp.status_code == 404:
        raise urllib.error.HTTPError(url, 404, "Not Found", resp.headers, None)
    resp.raise_for_status()
    return resp.json() if resp.text.strip() else {}


def create_or_update_release(repo: str, version: str, notes: str, zip_path: Path) -> str:
    token = get_github_token()
    tag = f"v{version}"
    api_base = f"https://api.github.com/repos/{repo}/releases"
    payload = {
        "tag_name": tag,
        "target_commitish": "main",
        "name": f"MOOZATV {tag}",
        "body": notes or f"MOOZATV {tag} release.",
        "draft": False,
        "prerelease": False,
    }
    try:
        rel = gh_request(f"{api_base}/tags/{tag}", token, method="GET")
        rel_id = rel["id"]
        rel = gh_request(
            f"{api_base}/{rel_id}",
            token,
            method="PATCH",
            body=json.dumps(payload).encode("utf-8"),
        )
        print(f"Updated existing release {tag}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        rel = gh_request(
            api_base,
            token,
            method="POST",
            body=json.dumps(payload).encode("utf-8"),
        )
        print(f"Created new release {tag}")

    # Remove old asset with the same filename if replacing
    for asset in rel.get("assets", []):
        if asset.get("name") == zip_path.name:
            gh_request(f"{api_base}/assets/{asset['id']}", token, method="DELETE")

    upload_tmpl = rel["upload_url"].split("{", 1)[0]
    upload_url = f"{upload_tmpl}?name={zip_path.name}"
    size = zip_path.stat().st_size
    print(f"Uploading {zip_path.name} ({size:,} bytes)...", flush=True)

    class _ProgressReader:
        def __init__(self, fh, total: int):
            self.fh = fh
            self.total = total
            self.sent = 0
            self.last_print = 0.0
            import time as _t
            self._time = _t
            self.start = _t.monotonic()

        def __len__(self) -> int:
            return self.total

        def read(self, n: int = -1) -> bytes:
            chunk = self.fh.read(n if n and n > 0 else 1048576)
            if chunk:
                self.sent += len(chunk)
                now = self._time.monotonic()
                if now - self.last_print >= 3.0 or self.sent >= self.total:
                    elapsed = max(0.1, now - self.start)
                    kbps = (self.sent / 1024) / elapsed
                    pct = (self.sent * 100) / self.total
                    print(f"  Upload progress: {self.sent / (1024*1024):.1f} / {self.total / (1024*1024):.1f} MB ({pct:.1f}%) @ {kbps:.0f} KB/s", flush=True)
                    self.last_print = now
            return chunk

    with zip_path.open("rb") as f:
        reader = _ProgressReader(f, size)
        up_resp = requests.post(
            upload_url,
            data=reader,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "MOOZATV-ReleasePublisher/1.0",
                "Content-Type": "application/zip",
                "Content-Length": str(size),
            },
            timeout=(30, 1200),
        )
        up_resp.raise_for_status()
        asset_res = up_resp.json()
    print(f"Uploaded asset: {asset_res.get('browser_download_url')}", flush=True)
    return rel["html_url"]


def main():
    parser = argparse.ArgumentParser(description="Build, push, and publish a MOOZATV GitHub Release")
    parser.add_argument("--version", help="Release version string (e.g. 2.4). Defaults to current APP_VERSION.")
    parser.add_argument("--notes", default="", help="Markdown release notes shown in the app updater.")
    parser.add_argument("--dist-dir", default="dist_v12", help="PyInstaller output root directory.")
    parser.add_argument("--skip-build", action="store_true", help="Skip PyInstaller & reuse existing zip.")
    args = parser.parse_args()

    cur_ver, repo = read_current_version()
    version = args.version.lstrip("v") if args.version else cur_ver
    if version != cur_ver:
        set_app_version(version)
        print(f"Updated APP_VERSION: {cur_ver} -> {version}")

    dist_root = ROOT / args.dist_dir
    zip_path = ROOT / f"MOOZATV-v{version}-win64.zip"

    if not args.skip_build:
        app_dir = build_dist(dist_root)
        zip_dist(app_dir, zip_path)
    elif not zip_path.exists():
        raise FileNotFoundError(f"--skip-build used but {zip_path} does not exist")

    # Commit & push source to main
    status = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT), text=True, capture_output=True, check=True)
    if status.stdout.strip():
        run_cmd(["git", "add", "-A"])
        run_cmd(["git", "commit", "-m", f"Release v{version}"])
    run_cmd(["git", "push", "origin", "main"])

    html_url = create_or_update_release(repo, version, args.notes, zip_path)
    print(f"\nDONE! Published: {html_url}")


if __name__ == "__main__":
    main()
