"""Configuration and local blueprint discovery for FtD CAD."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_STEAM_VDF_PATH_RE = re.compile(r'"path"\s+"([^"]+)"')


def _candidate_steam_library_roots() -> list[Path]:
    home = Path.home()
    roots: list[Path] = [
        home / ".local" / "share" / "Steam",
        home / ".steam" / "steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        home / "Library" / "Application Support" / "Steam",
        Path("C:/Program Files (x86)/Steam"),
        Path("C:/Program Files/Steam"),
    ]
    vdf_candidates = [root / "steamapps" / "libraryfolders.vdf" for root in list(roots)]
    for vdf_path in vdf_candidates:
        try:
            if not vdf_path.is_file():
                continue
            text = vdf_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in _STEAM_VDF_PATH_RE.finditer(text):
            raw = match.group(1).replace("\\\\", "/")
            if raw:
                roots.append(Path(raw))
    return roots


def discover_default_game_dir() -> Path:
    """Locate a local Steam *From The Depths* installation via Steam library folders."""
    for lib_root in _candidate_steam_library_roots():
        candidate = lib_root / "steamapps" / "common" / "From The Depths"
        if (candidate / "From_The_Depths_Data" / "StreamingAssets" / "Mods").is_dir():
            return candidate
    return Path.home() / ".local" / "share" / "Steam" / "steamapps" / "common" / "From The Depths"


DEFAULT_GAME_DIR = discover_default_game_dir()
DEFAULT_BLUEPRINT_DIRS: tuple[Path, ...] = (
    Path.home() / "AppData" / "LocalLow" / "Brilliant Skies" / "From_The_Depths",
    Path.home() / "From The Depths",
)
DEFAULT_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CATALOG_CACHE = DEFAULT_REPO_ROOT / "data" / "catalog.json"
DEFAULT_FRONTEND_DIST = DEFAULT_REPO_ROOT / "frontend" / "dist"


def _parse_path_list(env_value: str | None) -> tuple[Path, ...]:
    if env_value is None:
        return ()
    raw_parts = [part.strip() for part in env_value.split(os.pathsep) if part.strip()]
    return tuple(Path(part) for part in raw_parts)


def _dedupe_existing_dirs(paths: list[Path] | tuple[Path, ...]) -> tuple[Path, ...]:
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        if not path:
            continue
        try:
            if not path.exists() or not path.is_dir():
                continue
            real_str = os.path.realpath(str(path))
        except OSError:
            continue
        if real_str in seen:
            continue
        seen.add(real_str)
        result.append(Path(real_str))
    return tuple(result)


def _discover_extra_mod_dirs(
    explicit_dirs: tuple[Path, ...] | list[Path],
    blueprint_dirs: tuple[Path, ...] | list[Path],
) -> tuple[Path, ...]:
    candidates: list[Path] = list(explicit_dirs)
    for bp_dir in blueprint_dirs:
        if bp_dir:
            candidates.append(bp_dir / "Mods")
    return _dedupe_existing_dirs(candidates)


def _parse_blueprint_dirs(env_value: str | None) -> tuple[Path, ...]:
    if env_value is not None:
        return _parse_path_list(env_value)
    return tuple(path for path in DEFAULT_BLUEPRINT_DIRS if path.exists())


@dataclass(slots=True)
class Settings:
    """Runtime settings for catalog indexing, blueprint discovery, and HTTP serving."""

    game_dir: Path = DEFAULT_GAME_DIR
    blueprint_dirs: tuple[Path, ...] = field(default_factory=lambda: _parse_blueprint_dirs(None))
    catalog_cache_path: Path = DEFAULT_CATALOG_CACHE
    frontend_dist_dir: Path = DEFAULT_FRONTEND_DIST
    mods_dir: Path | None = None
    extra_mod_dirs: tuple[Path, ...] = field(default_factory=tuple)

    def resolved_mods_dir(self) -> Path:
        if self.mods_dir is not None:
            return self.mods_dir
        return self.game_dir / "From_The_Depths_Data" / "StreamingAssets" / "Mods"

    def resolved_extra_mod_dirs(self) -> tuple[Path, ...]:
        return _discover_extra_mod_dirs(self.extra_mod_dirs, self.blueprint_dirs)

    @classmethod
    def from_env(cls) -> Settings:
        game_dir_env = os.environ.get("FTD_GAME_DIR")
        bp_dirs_env = os.environ.get("FTD_BLUEPRINT_DIRS")
        extra_mods_env = os.environ.get("FTD_EXTRA_MOD_DIRS")
        cache_env = os.environ.get("FTD_CATALOG_CACHE")
        dist_env = os.environ.get("FTD_FRONTEND_DIST")
        bp_dirs = _parse_blueprint_dirs(bp_dirs_env)
        extra_mod_dirs = _discover_extra_mod_dirs(_parse_path_list(extra_mods_env), bp_dirs)
        return cls(
            game_dir=Path(game_dir_env) if game_dir_env else DEFAULT_GAME_DIR,
            blueprint_dirs=bp_dirs,
            catalog_cache_path=Path(cache_env) if cache_env else DEFAULT_CATALOG_CACHE,
            frontend_dist_dir=Path(dist_env) if dist_env else DEFAULT_FRONTEND_DIST,
            extra_mod_dirs=extra_mod_dirs,
        )


def stable_file_id(path: Path | str) -> str:
    """Return a stable short SHA-1 identifier for a resolved file path."""
    resolved = os.path.realpath(str(path))
    return hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:12]


def _format_utc_iso(timestamp: float) -> str:
    return (
        datetime.fromtimestamp(timestamp, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def discover_blueprint_files(blueprint_dirs: tuple[Path, ...] | list[Path]) -> list[dict[str, Any]]:
    """Recursively discover non-empty `.blueprint` files across configured directories.

    Deduplicates symlinked paths (for example, `Player Profiles` pointing to Windows Docs),
    skips unreadable or empty files gracefully, and sorts by `modified_at` descending.
    """
    seen_realpaths: set[str] = set()
    entries: list[tuple[float, dict[str, Any]]] = []

    for base_dir in blueprint_dirs:
        if not base_dir or not base_dir.exists() or not base_dir.is_dir():
            continue
        visited_dirs: set[tuple[int, int]] = set()
        try:
            for dirpath, dirnames, filenames in os.walk(str(base_dir), followlinks=True):
                try:
                    dir_stat = os.stat(dirpath)
                    dir_key = (dir_stat.st_dev, dir_stat.st_ino)
                except OSError:
                    dirnames[:] = []
                    continue
                if dir_key in visited_dirs:
                    dirnames[:] = []
                    continue
                visited_dirs.add(dir_key)

                for filename in filenames:
                    if not filename.lower().endswith(".blueprint"):
                        continue
                    candidate_str = os.path.join(dirpath, filename)
                    try:
                        real_str = os.path.realpath(candidate_str)
                        if real_str in seen_realpaths:
                            continue
                        stat = os.stat(real_str)
                        if not os.path.isfile(real_str) or stat.st_size <= 0:
                            continue
                        seen_realpaths.add(real_str)
                        real_path = Path(real_str)
                        entries.append(
                            (
                                stat.st_mtime,
                                {
                                    "id": stable_file_id(real_str),
                                    "name": real_path.stem,
                                    "path": real_str,
                                    "folder": real_path.parent.name,
                                    "size_bytes": int(stat.st_size),
                                    "modified_at": _format_utc_iso(stat.st_mtime),
                                },
                            )
                        )
                    except OSError:
                        continue
        except OSError:
            continue

    entries.sort(key=lambda item: (-item[0], item[1]["name"].lower(), item[1]["path"]))
    return [item[1] for item in entries]


_PREFAB_KIND_RANKS: dict[str, int] = {"prefab": 0, "subobject": 1, "default_prefab": 2, "mod_prefab": 3}


def _iter_prefab_roots(
    blueprint_dirs: tuple[Path, ...] | list[Path],
    game_dir: Path,
    extra_mod_dirs: tuple[Path, ...] | list[Path],
) -> list[tuple[Path, str, bool, str | None, str | None]]:
    """Return (root_dir, kind, read_only, profile, mod) roots for prefab/subobject scanning."""
    roots: list[tuple[Path, str, bool, str | None, str | None]] = []

    def _safe_children(directory: Path) -> list[Path]:
        try:
            return sorted(directory.iterdir())
        except OSError:
            return []

    for base_dir in blueprint_dirs:
        if not base_dir or not base_dir.exists() or not base_dir.is_dir():
            continue
        profiles_root = base_dir / "Player Profiles"
        if not profiles_root.is_dir():
            continue
        for profile_dir in _safe_children(profiles_root):
            if not profile_dir.is_dir():
                continue
            prefabs_root = profile_dir / "PrefabsVersion2"
            if prefabs_root.is_dir():
                roots.append((prefabs_root, "prefab", False, profile_dir.name, None))
            subobjects_root = profile_dir / "SubObjectsVersion2"
            if subobjects_root.is_dir():
                roots.append((subobjects_root, "subobject", False, profile_dir.name, None))

    streaming = game_dir / "From_The_Depths_Data" / "StreamingAssets"
    default_prefabs = streaming / "DefaultPrefabs"
    if default_prefabs.is_dir():
        roots.append((default_prefabs, "default_prefab", True, None, None))
    game_mods = streaming / "Mods"
    if game_mods.is_dir():
        for mod_dir in _safe_children(game_mods):
            prefab_blocks = mod_dir / "Prefab Blocks"
            if prefab_blocks.is_dir():
                roots.append((prefab_blocks, "mod_prefab", True, None, mod_dir.name))

    for extra_dir in extra_mod_dirs:
        if not extra_dir or not extra_dir.exists() or not extra_dir.is_dir():
            continue
        direct_prefab_blocks = extra_dir / "Prefab Blocks"
        if direct_prefab_blocks.is_dir():
            roots.append((direct_prefab_blocks, "mod_prefab", True, None, extra_dir.name))
            continue
        for mod_dir in _safe_children(extra_dir):
            if not mod_dir.is_dir():
                continue
            mod_prefab_blocks = mod_dir / "Prefab Blocks"
            if mod_prefab_blocks.is_dir():
                roots.append((mod_prefab_blocks, "mod_prefab", True, None, mod_dir.name))

    return roots


def discover_prefab_files(
    blueprint_dirs: tuple[Path, ...] | list[Path],
    game_dir: Path,
    *,
    extra_mod_dirs: tuple[Path, ...] | list[Path] = (),
) -> list[dict[str, Any]]:
    """Discover user prefab/subobject blueprints plus game default and mod prefab blueprints.

    Deduplicates by resolved realpath with writable precedence (`prefab` > `subobject` >
    `default_prefab` > `mod_prefab`), skips empty/unreadable files, guards against symlink
    cycles with a per-root visited `(st_dev, st_ino)` set, and sorts deterministically by
    `(-modified_at, kind_rank, name.lower(), path)`.
    """
    best_by_realpath: dict[str, tuple[int, float, dict[str, Any]]] = {}
    prefab_roots = _iter_prefab_roots(blueprint_dirs, game_dir, extra_mod_dirs)
    allowed_real_roots: list[str] = []
    seen_allowed: set[str] = set()
    for candidate_root in [root for root, *_ in prefab_roots] + [
        base_dir for base_dir in blueprint_dirs if base_dir and base_dir.exists()
    ]:
        try:
            real_root = os.path.realpath(str(candidate_root))
        except OSError:
            continue
        norm_key = os.path.normcase(real_root)
        if norm_key not in seen_allowed:
            seen_allowed.add(norm_key)
            allowed_real_roots.append(real_root)

    def _is_contained_in_allowed_roots(real_target: str) -> bool:
        for real_base in allowed_real_roots:
            try:
                if os.path.commonpath([real_base, real_target]) == real_base:
                    return True
            except ValueError:
                continue
        return False

    for root, kind, read_only, profile, mod in prefab_roots:
        rank = _PREFAB_KIND_RANKS[kind]
        visited_dirs: set[tuple[Any, ...]] = set()
        try:
            for dirpath, dirnames, filenames in os.walk(str(root), followlinks=True):
                try:
                    dir_stat = os.stat(dirpath)
                    if dir_stat.st_ino:
                        dir_key: tuple[Any, ...] = ("ino", dir_stat.st_dev, dir_stat.st_ino)
                    else:
                        dir_key = ("realpath", os.path.normcase(os.path.realpath(dirpath)))
                except OSError:
                    dirnames[:] = []
                    continue
                if dir_key in visited_dirs:
                    dirnames[:] = []
                    continue
                visited_dirs.add(dir_key)

                for filename in filenames:
                    if not filename.lower().endswith(".blueprint"):
                        continue
                    candidate_str = os.path.join(dirpath, filename)
                    try:
                        real_str = os.path.realpath(candidate_str)
                        if not _is_contained_in_allowed_roots(real_str):
                            continue
                        stat = os.stat(real_str)
                        if not os.path.isfile(real_str) or stat.st_size <= 0:
                            continue
                        prev = best_by_realpath.get(real_str)
                        if prev is not None and prev[0] <= rank:
                            continue
                        real_path = Path(real_str)
                        entry = {
                            "id": stable_file_id(real_str),
                            "name": real_path.stem,
                            "path": real_str,
                            "folder": real_path.parent.name,
                            "kind": kind,
                            "read_only": read_only,
                            "profile": profile,
                            "mod": mod,
                            "size_bytes": int(stat.st_size),
                            "modified_at": _format_utc_iso(stat.st_mtime),
                        }
                        best_by_realpath[real_str] = (rank, stat.st_mtime, entry)
                    except OSError:
                        continue
        except OSError:
            continue

    ranked = sorted(best_by_realpath.values(), key=lambda item: (-item[1], item[0], item[2]["name"].lower(), item[2]["path"]))
    return [item[2] for item in ranked]
