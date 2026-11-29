"""Game data (data/baseq2), HTTP download publishing and demos.

The HTTP publisher is ported from quake2-server scripts/q2_downloads.py and writes
the same layout (/var/lib/q2-downloads/current/public), so an existing nginx site
keeps working. R1Q2 notes: nginx must serve with gzip off, and an empty .filelist
must never be written (R1Q2 crashes on a 0-byte one, a 404 is fine).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from . import runtime

DOWNLOADS = Path(os.environ.get("Q2_DOWNLOADS", "/var/lib/q2-downloads"))
NGINX_SITE = Path("/etc/nginx/conf.d/q2-downloads.conf")
STOCK_NGINX_SITE = Path("/etc/nginx/sites-enabled/default")
ROOTS = {"maps", "textures", "env", "pics", "models", "sprites", "sound", "players", "locs"}
EXTENSIONS = {".bsp", ".wal", ".pcx", ".tga", ".png", ".jpg", ".jpeg", ".md2", ".md3", ".sp2", ".wav", ".ogg", ".loc"}
PACKS = {".pkz", ".pk3", ".zip", ".pak"}
ASSET_PATH = re.compile(r"^(?!.*\.\.)([A-Za-z0-9_\-.]+|(maps|textures|env|pics|models|sprites|sound|players|locs)/[A-Za-z0-9_\-./]+)$")
STOCK_PACK = re.compile(r"^pak\d", re.I)  # the game's own paks: clients already have them, never published
MAX_UPLOAD = 1024 * 1024 * 1024


def data_root() -> Path:
    return runtime.ROOT / "data" / "baseq2"


# ---------- pack reading ----------

def pack_members(path: Path, suffix: str | None = None) -> list[str]:
    """Lowercased file names inside a zip-style pack (.pkz/.pk3/.zip) or an id .pak.

    `suffix` overrides the file's own extension (uploads arrive in a temp file)."""
    if (suffix or path.suffix).lower() == ".pak":
        with path.open("rb") as handle:
            magic, offset, length = struct.unpack("<4sii", handle.read(12))
            if magic != b"PACK" or length % 64:
                raise ValueError(f"{path.name}: not a Quake 2 pak")
            handle.seek(offset)
            directory = handle.read(length)
        return [directory[i:i + 56].split(b"\0", 1)[0].decode("latin-1").lower() for i in range(0, length, 64)]
    with ZipFile(path) as archive:
        return [i.filename.lower() for i in archive.infolist() if not i.is_dir()]


def check_pack(path: Path, suffix: str | None = None) -> None:
    """Reject archives with unsafe members before they are accepted."""
    if (suffix or path.suffix).lower() == ".pak":
        try:
            pack_members(path, ".pak")
        except struct.error as error:
            raise ValueError("not a valid Quake 2 pak") from error
        return
    try:
        with ZipFile(path) as archive:
            for item in archive.infolist():
                member = PurePosixPath(item.filename)
                if member.is_absolute() or ".." in member.parts or "\\" in item.filename or stat.S_ISLNK(item.external_attr >> 16):
                    raise ValueError(f"unsafe archive member: {item.filename}")
    except BadZipFile as error:
        raise ValueError(f"{path.name}: not a valid zip archive") from error


# ---------- assets ----------

def list_assets() -> list[dict]:
    root = data_root()
    result = []
    if not root.is_dir():
        return result
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix()
        kind = "stock" if STOCK_PACK.match(path.name) and path.suffix.lower() in PACKS else (
            "pack" if path.suffix.lower() in PACKS else "file")
        info = path.stat()
        result.append({"path": relative, "size": info.st_size, "mtime": info.st_mtime, "kind": kind})
    return result


def validate_asset_path(relative: str) -> Path:
    if not ASSET_PATH.fullmatch(relative) or relative.lower().endswith(".cfg"):
        raise ValueError("invalid path: a pack in baseq2/ (e.g. q2dl-maps-foo.pkz) or a file under maps/, textures/, ...")
    if "/" not in relative and Path(relative).suffix.lower() not in PACKS:
        raise ValueError("top-level files must be packs (.pkz, .pk3, .zip, .pak)")
    if "/" in relative and Path(relative).suffix.lower() not in EXTENSIONS:
        raise ValueError(f"unsupported file type: {Path(relative).suffix}")
    return data_root() / relative


def finish_upload(tmp: Path, relative: str) -> dict:
    target = validate_asset_path(relative)
    if target.suffix.lower() in PACKS:
        check_pack(tmp, target.suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp.chmod(0o644)
    os.replace(tmp, target)
    return {"path": relative, "size": target.stat().st_size, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}


def delete_asset(relative: str) -> None:
    target = validate_asset_path(relative)
    if STOCK_PACK.match(target.name):
        raise ValueError("the game's own paks can't be deleted from the panel")
    target.unlink()


# ---------- maps ----------

def game_maps() -> dict[str, str]:
    """Map name -> where the server finds it (pack name or 'maps/')."""
    root = data_root()
    result: dict[str, str] = {}
    if not root.is_dir():
        return result
    for path in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if path.is_file() and path.suffix.lower() in PACKS:
            try:
                for name in pack_members(path):
                    if name.startswith("maps/") and name.endswith(".bsp"):
                        result[name[5:-4]] = path.name
            except (ValueError, BadZipFile, struct.error, OSError):
                continue
    for path in (root / "maps").glob("*.bsp") if (root / "maps").is_dir() else []:
        result[path.stem.lower()] = "maps/"
    return result


def http_maps() -> list[str]:
    public = DOWNLOADS / "current" / "public" / "maps"
    return sorted(p.stem.lower() for p in public.glob("*.bsp")) if public.is_dir() else []


def stock_maps() -> list[str]:
    return sorted(name for name, source in game_maps().items() if STOCK_PACK.match(source))


# ---------- publishing ----------

def publish(base: Path | None = None) -> dict:
    base = base or DOWNLOADS
    root = data_root()
    sources = [p for p in sorted(root.iterdir(), key=lambda p: p.name.lower())
               if p.is_file() and p.suffix.lower() in {".pkz", ".pk3", ".zip"} and not STOCK_PACK.match(p.name)]
    loose = [p for p in sorted(root.rglob("*")) if p.is_file() and p.parent != root and p.suffix.lower() in EXTENSIONS]
    if not sources and not loose:
        raise ValueError("nothing to publish: no custom packs or files in data/baseq2")
    base.mkdir(parents=True, exist_ok=True)
    base.chmod(0o755)
    release = Path(tempfile.mkdtemp(prefix="release-", dir=base))
    release.chmod(0o755)
    public = release / "public"
    public.mkdir()
    manifest, companions, maps = {}, {}, {}

    def accept(name: str) -> Path | None:
        path = PurePosixPath(name)
        if not path.parts or path.parts[0] not in ROOTS or path.suffix not in EXTENSIONS:
            return None
        if any(part.startswith(".") for part in path.parts) or not re.fullmatch(r"[a-z0-9_./-]+", name) or len(name) >= 64:
            return None  # can't be represented in a Quake 2 filelist
        target = public / name
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    try:
        for pack in sources:
            check_pack(pack)
            assets, mapnames, seen = [], [], set()
            with ZipFile(pack) as archive:
                for item in archive.infolist():
                    if item.is_dir():
                        continue
                    name = item.filename.lower()
                    if name in seen:
                        raise ValueError(f"{pack.name}: ambiguous duplicate member {name}")
                    seen.add(name)
                    target = accept(name)
                    if not target:
                        continue
                    with archive.open(item) as source, target.open("wb") as out:
                        shutil.copyfileobj(source, out)
                    manifest[name] = {"pack": pack.name}
                    (mapnames if name.endswith(".bsp") else assets).append(name)
            companions[pack.name] = assets
            for name in mapnames:
                maps[name] = pack.name
        for path in loose:
            name = path.relative_to(root).as_posix().lower()
            target = accept(name)
            if target:
                shutil.copyfile(path, target)
                manifest[name] = {"pack": "loose"}
        for name, pack in maps.items():
            if companions.get(pack):
                (public / PurePosixPath(name).with_suffix(".filelist")).write_text("".join(a + "\n" for a in sorted(companions[pack])))
        for path in public.rglob("*"):
            path.chmod(0o755 if path.is_dir() else 0o644)
        public.chmod(0o755)
        (release / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
        current = base / "current"
        previous = current.resolve() if current.is_symlink() else None
        link = base / ".current-new"
        link.unlink(missing_ok=True)
        link.symlink_to(release.name)
        os.replace(link, current)
        for old in base.glob("release-*"):
            if old not in (release, previous):
                shutil.rmtree(old)
        return {"files": len(manifest), "maps": sorted(PurePosixPath(m).stem for m in maps) + sorted(
            PurePosixPath(n).stem for n, v in manifest.items() if v["pack"] == "loose" and n.endswith(".bsp")), "release": release.name}
    except BaseException:
        if not (base / "current").is_symlink() or (base / "current").resolve() != release:
            shutil.rmtree(release, ignore_errors=True)
        raise


def downloads_status() -> dict:
    current = DOWNLOADS / "current"
    manifest = current / "manifest.json"
    return {
        "nginx_site": NGINX_SITE.exists(),
        "release": current.resolve().name if current.is_symlink() else None,
        "published_at": manifest.stat().st_mtime if manifest.exists() else None,
        "files": len(json.loads(manifest.read_text())) if manifest.exists() else 0,
    }


NGINX_CONFIG = """# Managed by q2 downloads
server {
    listen 80 default_server;
    server_name _;
    root /var/lib/q2-downloads/current/public;
    autoindex off;
    # R1Q2's old libcurl fails to write gzip+chunked bodies to disk, so serve files as-is.
    gzip off;
    location ~ ^/q2/(baseq2|opentdm|openffa)/(.*)$ {
        rewrite ^/q2/[^/]+/(.*)$ /$1 break;
        try_files $uri =404;
        limit_except GET HEAD { deny all; }
    }
    location / { return 404; }
}
"""


def setup_nginx(job: runtime.Job) -> dict:
    """Install nginx with the download site, or bring an existing managed site up to date."""
    installed = False
    if NGINX_SITE.exists():
        if not NGINX_SITE.read_text().startswith("# Managed by q2 downloads"):
            raise ValueError(f"{NGINX_SITE} exists and is not managed by q2; inspect nginx manually")
    else:
        for command in (["apt-get", "update", "-q"], ["apt-get", "install", "-y", "-q", "nginx"]):
            job.say("$ " + " ".join(command))
            subprocess.run(command, check=True, capture_output=True, env={**os.environ, "DEBIAN_FRONTEND": "noninteractive"})
        installed = True
    # Debian's stock site also claims port 80 as the default server and would answer every request.
    if STOCK_NGINX_SITE.is_symlink() and STOCK_NGINX_SITE.resolve() == STOCK_NGINX_SITE.parent.parent / "sites-available" / "default":
        STOCK_NGINX_SITE.unlink()
        job.say("disabled nginx's stock default site")
    previous = NGINX_SITE.read_text() if NGINX_SITE.exists() else None
    if previous == NGINX_CONFIG and not installed:
        job.say("nginx download site already up to date")
    NGINX_SITE.write_text(NGINX_CONFIG)
    try:
        subprocess.run(["nginx", "-t"], check=True, capture_output=True)
    except subprocess.CalledProcessError as error:
        if previous is None:
            NGINX_SITE.unlink()
        else:
            NGINX_SITE.write_text(previous)
        raise ValueError("nginx -t failed: " + error.stderr.decode(errors="replace")) from error
    if installed and shutil.which("ufw"):
        subprocess.run(["ufw", "allow", "80/tcp", "comment", "Q2 HTTP downloads"], check=False, capture_output=True)
    subprocess.run(["systemctl", "enable", "--now", "nginx"], check=True, capture_output=True)
    subprocess.run(["systemctl", "reload", "nginx"], check=True, capture_output=True)
    if installed:
        job.say("nginx installed; open TCP 80 in your provider's firewall if it has one")
    elif previous != NGINX_CONFIG:
        job.say("nginx download site updated")
    return {"installed": installed}


# ---------- demos ----------

DEMO_NAME = re.compile(r"^[A-Za-z0-9_\-.+#]+$")  # "#" from hostnames like "OpenTDM #3"
SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def list_demos() -> list[dict]:
    result = []
    state = runtime.ROOT / "state"
    for directory in sorted(state.glob("*/demos")) if state.is_dir() else []:
        for path in directory.iterdir():
            if path.is_file():
                info = path.stat()
                result.append({"server": directory.parent.name, "name": path.name, "size": info.st_size, "mtime": info.st_mtime})
    return sorted(result, key=lambda d: d["mtime"], reverse=True)


def demo_path(server: str, name: str) -> Path:
    if not SERVER_NAME.fullmatch(server) or not DEMO_NAME.fullmatch(name) or name.startswith("."):
        raise ValueError("invalid demo name")
    path = runtime.ROOT / "state" / server / "demos" / name
    if not path.is_file():
        raise FileNotFoundError(name)
    return path


def prune_demos(days: int) -> int:
    """Delete demos older than `days` (skipping files touched in the last 10 minutes)."""
    if days <= 0:
        return 0
    cutoff = time.time() - days * 86400
    removed = 0
    for demo in list_demos():
        if demo["mtime"] < cutoff and demo["mtime"] < time.time() - 600:
            (runtime.ROOT / "state" / demo["server"] / "demos" / demo["name"]).unlink(missing_ok=True)
            removed += 1
    return removed
