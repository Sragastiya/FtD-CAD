"""D20 Part 1 tests: prefab/subobject discovery, metadata inspector, and bounded session store."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.catalog import Catalog, CatalogItem, DEFAULT_ATTACH, DEFAULT_FLAGS
from ftd_cad.config import Settings, discover_prefab_files
from ftd_cad.prefabs import (
    MAX_PREFAB_ENTRY_BYTES,
    PREFAB_KINDS,
    VALID_SOURCE_KINDS,
    PrefabStore,
    PrefabTooLargeError,
    PrefabValidationError,
    inspect_prefab_bytes,
)

METAL_GUID = "11111111-1111-1111-1111-111111111111"
ALLOY_GUID = "22222222-2222-2222-2222-222222222222"


def _make_item(guid: str, name: str, *, cost: float = 5.0, weight: float = 40.0) -> CatalogItem:
    return CatalogItem(
        guid=guid,
        raw_name=name,
        display_name=name,
        category="Core_Structural",
        category_label="Structural",
        material_group="Metal",
        category_color=[0.5, 0.55, 0.6],
        lod_color=[0.55, 0.58, 0.62],
        cost=cost,
        weight=weight,
        health=1680.0,
        armour_class=40.0,
        size_neg=[0, 0, 0],
        size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0],
        voxel_count=1,
        flags={**DEFAULT_FLAGS},
        attach_directions=dict(DEFAULT_ATTACH),
        roles=[],
        is_full_opaque_box=True,
    )


def _build_catalog() -> Catalog:
    items = {
        METAL_GUID: _make_item(METAL_GUID, "Metal Block"),
        ALLOY_GUID: _make_item(ALLOY_GUID, "Alloy Block", cost=8.0, weight=60.0),
    }
    return Catalog(
        items,
        meshes={},
        base_item_count=len(items),
        dup_item_count=0,
        mesh_count=0,
        resolved_mesh_count=0,
        mod_count=1,
        extra_mod_item_count=0,
        game_dir="",
        cache_path="",
        built_at="2026-12-27T00:00:00Z",
    )


def _make_prefab_bytes(
    *,
    name: str | None = "TestPrefab",
    blp: list[Any] | None = None,
    block_ids: list[int] | None = None,
    bci: list[int] | None = None,
    block_data: str | None = None,
    col: list[str] | None = None,
    scs: Any = "omit",
    local_position: Any = None,
    local_rotation: Any = None,
    persistent_index: Any = None,
) -> bytes:
    """Build a minimal synthetic prefab JSON payload; `scs="omit"` skips the SCs key entirely."""
    n = len(blp or [])
    bp: dict[str, Any] = {
        "BLP": list(blp) if blp is not None else [],
        "BlockIds": list(block_ids) if block_ids is not None else [1] * n,
        "BLR": [0] * n,
        "BCI": list(bci) if bci is not None else [0] * n,
    }
    if block_data is not None:
        bp["BlockData"] = block_data
    if col is not None:
        bp["COL"] = col
    if scs != "omit":
        bp["SCs"] = scs
    if local_position is not None:
        bp["LocalPosition"] = local_position
    if local_rotation is not None:
        bp["LocalRotation"] = local_rotation
    if persistent_index is not None:
        bp["PersistentSubObjectIndex"] = persistent_index
    data: dict[str, Any] = {"ItemDictionary": {"1": METAL_GUID, "2": ALLOY_GUID}}
    if name is not None:
        data["Name"] = name
    data["Blueprint"] = bp
    return json.dumps(data).encode("utf-8")


def _setup_prefab_tree(tmp_path: Path) -> tuple[Path, Path, Path, Path, Path]:
    """Create a synthetic blueprint-dir + game-dir tree covering all four prefab kinds."""
    bp_dir = tmp_path / "bps"
    profile_dir = bp_dir / "Player Profiles" / "Profile1"
    prefabs_dir = profile_dir / "PrefabsVersion2"
    subobjects_dir = profile_dir / "SubObjectsVersion2"
    prefabs_dir.mkdir(parents=True)
    subobjects_dir.mkdir(parents=True)

    game_dir = tmp_path / "game"
    streaming = game_dir / "From_The_Depths_Data" / "StreamingAssets"
    default_prefabs_dir = streaming / "DefaultPrefabs"
    mod_dir = streaming / "Mods" / "TestMod" / "Prefab Blocks"
    default_prefabs_dir.mkdir(parents=True)
    mod_dir.mkdir(parents=True)

    user_prefab = prefabs_dir / "user_prefab.blueprint"
    user_subobject = subobjects_dir / "user_subobject.blueprint"
    game_default = default_prefabs_dir / "game_default.blueprint"
    game_mod = mod_dir / "mod_prefab.blueprint"
    user_prefab.write_bytes(_make_prefab_bytes(name="UserPrefab"))
    user_subobject.write_bytes(_make_prefab_bytes(name="UserSub"))
    game_default.write_bytes(_make_prefab_bytes(name="GameDefault"))
    game_mod.write_bytes(_make_prefab_bytes(name="GameMod"))
    return bp_dir, game_dir, user_prefab, user_subobject, game_default


# ---------------------------------------------------------------------------
# Discovery: discover_prefab_files
# ---------------------------------------------------------------------------


def test_discover_prefab_files_all_kinds_and_flags(tmp_path: Path) -> None:
    bp_dir, game_dir, _, _, _ = _setup_prefab_tree(tmp_path)
    files = discover_prefab_files((bp_dir,), game_dir)
    by_kind: dict[str, dict[str, Any]] = {f["kind"]: f for f in files}
    assert set(by_kind) == set(PREFAB_KINDS)

    assert by_kind["prefab"]["read_only"] is False
    assert by_kind["prefab"]["profile"] == "Profile1"
    assert by_kind["prefab"]["mod"] is None

    assert by_kind["subobject"]["read_only"] is False
    assert by_kind["subobject"]["profile"] == "Profile1"
    assert by_kind["subobject"]["mod"] is None

    assert by_kind["default_prefab"]["read_only"] is True
    assert by_kind["default_prefab"]["profile"] is None
    assert by_kind["default_prefab"]["mod"] is None

    assert by_kind["mod_prefab"]["read_only"] is True
    assert by_kind["mod_prefab"]["profile"] is None
    assert by_kind["mod_prefab"]["mod"] == "TestMod"

    for entry in files:
        assert set(entry) == {
            "id", "name", "path", "folder", "kind", "read_only", "profile", "mod", "size_bytes", "modified_at",
        }
        assert entry["size_bytes"] > 0
        assert entry["modified_at"].endswith("Z")


def test_discover_prefab_files_case_insensitive_and_skips_empty(tmp_path: Path) -> None:
    bp_dir = tmp_path / "bps"
    prefabs_dir = bp_dir / "Player Profiles" / "P1" / "PrefabsVersion2"
    prefabs_dir.mkdir(parents=True)
    mixed = prefabs_dir / "Mixed.BlUEpRiNt"
    mixed.write_bytes(_make_prefab_bytes(name="Mixed"))
    empty = prefabs_dir / "empty.blueprint"
    empty.write_bytes(b"")
    ignored = prefabs_dir / "notes.txt"
    ignored.write_text("not a blueprint", encoding="utf-8")

    files = discover_prefab_files((bp_dir,), tmp_path / "missing_game")
    assert [f["name"] for f in files] == ["Mixed"]
    assert files[0]["size_bytes"] == mixed.stat().st_size


def _link_dir(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            raise


def test_discover_prefab_files_symlink_loop_terminates(tmp_path: Path) -> None:
    bp_dir = tmp_path / "bps"
    prefabs_dir = bp_dir / "Player Profiles" / "P1" / "PrefabsVersion2"
    nested = prefabs_dir / "section"
    nested.mkdir(parents=True)
    real_file = prefabs_dir / "real.blueprint"
    real_file.write_bytes(_make_prefab_bytes(name="Real"))
    # Symlink (or NTFS junction on Windows) pointing back at an ancestor -> naive os.walk(followlinks=True) loops forever.
    loop_link = prefabs_dir / "loop"
    _link_dir(loop_link, prefabs_dir)
    nested_link = nested / "self"
    _link_dir(nested_link, nested)

    files = discover_prefab_files((bp_dir,), tmp_path / "missing_game")
    assert [f["name"] for f in files] == ["real"]


def test_discover_prefab_files_excludes_out_of_bounds_symlink(tmp_path: Path) -> None:
    bp_dir = tmp_path / "bps"
    prefabs_dir = bp_dir / "Player Profiles" / "P1" / "PrefabsVersion2"
    prefabs_dir.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.blueprint"
    secret.write_bytes(_make_prefab_bytes(name="Secret"))
    (prefabs_dir / "legit.blueprint").write_bytes(_make_prefab_bytes(name="Legit"))
    _link_dir(prefabs_dir / "escape_dir", outside)

    files = discover_prefab_files((bp_dir,), tmp_path / "missing_game")
    assert [f["name"] for f in files] == ["legit"]


def test_discover_prefab_files_dedup_prefers_writable(tmp_path: Path) -> None:
    bp_dir = tmp_path / "bps"
    prefabs_dir = bp_dir / "Player Profiles" / "P1" / "PrefabsVersion2"
    prefabs_dir.mkdir(parents=True)
    game_dir = tmp_path / "game"
    default_prefabs_dir = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "DefaultPrefabs"
    default_prefabs_dir.mkdir(parents=True)
    shared = default_prefabs_dir / "shared.blueprint"
    shared.write_bytes(_make_prefab_bytes(name="Shared"))
    # Symlink into the read-only default-prefabs tree (or directory junction on Windows): same realpath, two kinds.
    link = prefabs_dir / "shared_link.blueprint"
    try:
        os.symlink(str(shared), str(link))
    except OSError:
        if os.name == "nt":
            _link_dir(prefabs_dir / "shared_dir_link", default_prefabs_dir)
        else:
            raise

    files = discover_prefab_files((bp_dir,), game_dir)
    assert len(files) == 1
    entry = files[0]
    assert entry["kind"] == "prefab"
    assert entry["read_only"] is False
    assert entry["path"] == os.path.realpath(str(shared))
    assert entry["name"] == "shared"


def test_discover_prefab_files_extra_mod_dirs_direct_and_parent(tmp_path: Path) -> None:
    bp_dir = tmp_path / "bps"
    bp_dir.mkdir()
    game_dir = tmp_path / "game"

    # Direct form: extra_dir itself contains "Prefab Blocks".
    direct_mods = tmp_path / "my_mods"
    direct_blocks = direct_mods / "Prefab Blocks"
    direct_blocks.mkdir(parents=True)
    (direct_blocks / "direct.blueprint").write_bytes(_make_prefab_bytes(name="Direct"))

    # Parent form: child dirs each containing "Prefab Blocks".
    parent_mods = tmp_path / "mods_root"
    child_blocks = parent_mods / "CoolMod" / "Prefab Blocks"
    child_blocks.mkdir(parents=True)
    (child_blocks / "child.blueprint").write_bytes(_make_prefab_bytes(name="Child"))
    (parent_mods / "no_prefabs_here").mkdir()

    files = discover_prefab_files(
        (bp_dir,),
        game_dir,
        extra_mod_dirs=(direct_mods, parent_mods, tmp_path / "does_not_exist"),
    )
    by_name = {f["name"]: f for f in files}
    assert set(by_name) == {"direct", "child"}
    assert by_name["direct"]["kind"] == "mod_prefab"
    assert by_name["direct"]["mod"] == "my_mods"
    assert by_name["direct"]["read_only"] is True
    assert by_name["direct"]["profile"] is None
    assert by_name["child"]["mod"] == "CoolMod"


def test_discover_prefab_files_deterministic_order(tmp_path: Path) -> None:
    bp_dir = tmp_path / "bps"
    prefabs_dir = bp_dir / "Player Profiles" / "P1" / "PrefabsVersion2"
    prefabs_dir.mkdir(parents=True)
    game_dir = tmp_path / "game"
    default_prefabs_dir = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "DefaultPrefabs"
    mod_blocks_dir = game_dir / "From_The_Depths_Data" / "StreamingAssets" / "Mods" / "M" / "Prefab Blocks"
    default_prefabs_dir.mkdir(parents=True)
    mod_blocks_dir.mkdir(parents=True)

    older = prefabs_dir / "older.blueprint"
    newer = prefabs_dir / "newer.blueprint"
    zeta = prefabs_dir / "Zeta.blueprint"
    alpha = prefabs_dir / "alpha.blueprint"
    default_same = default_prefabs_dir / "default_same.blueprint"
    mod_same = mod_blocks_dir / "mod_same.blueprint"
    for path in (older, newer, zeta, alpha, default_same, mod_same):
        path.write_bytes(_make_prefab_bytes(name=path.stem))

    os.utime(older, (1000.0, 1000.0))
    # Same mtime across kinds and names: exercises kind_rank then name.lower() tie-breaks.
    for path in (newer, zeta, alpha, default_same, mod_same):
        os.utime(path, (3000.0, 3000.0))

    files = discover_prefab_files((bp_dir,), game_dir)
    names = [f["name"] for f in files]
    # Newest first; within the 3000.0 tie: rank order (prefab=0 < default=2 < mod=3), then name.lower().
    assert names == ["alpha", "newer", "Zeta", "default_same", "mod_same", "older"]
    # Second call is stable.
    assert [f["name"] for f in discover_prefab_files((bp_dir,), game_dir)] == names


# ---------------------------------------------------------------------------
# Inspection: inspect_prefab_bytes
# ---------------------------------------------------------------------------


def test_inspect_single_construct_prefab_stamps_blocks() -> None:
    blp = ["0,0,0", "1,0,0", "0,1,0"]
    info = inspect_prefab_bytes(_make_prefab_bytes(blp=blp, block_ids=[1, 1, 1], name="Deck"))
    assert info["name"] == "Deck"
    assert info["source_kind"] == "prefab"
    assert info["read_only"] is False
    assert info["recommended_place_mode"] == "stamp_blocks"
    assert info["root_block_count"] == 3
    assert info["total_block_count"] == 3
    assert info["subconstruct_count"] == 0
    assert info["is_multi_construct"] is False
    assert info["has_block_data"] is False
    assert info["has_non_zero_bci"] is False
    assert info["col_is_null"] is True
    assert info["local_position"] == [0.0, 0.0, 0.0]
    assert info["local_rotation"] == [0.0, 0.0, 0.0, 0.0]
    assert info["persistent_sub_object_index"] == -1
    # No catalog -> integer bounds from root BLP, no cost/weight/unmapped data.
    assert info["bounds_min"] == [0, 0, 0]
    assert info["bounds_max"] == [1, 1, 0]
    assert info["dimensions"] == [2, 2, 1]
    assert info["calculated_block_cost"] is None
    assert info["total_weight"] is None
    assert info["unmapped_guid_count"] is None
    assert info["size_bytes"] > 0
    assert info["path"] is None


def test_inspect_multi_construct_subobject_attaches() -> None:
    nested_sc = {
        "BLP": ["0,0,0"],
        "BlockIds": [2],
        "BLR": [0],
        "BCI": [0],
        "SCs": [{"BLP": ["5,5,5"], "BlockIds": [1], "BLR": [0], "BCI": [0]}],
    }
    raw = _make_prefab_bytes(
        blp=["0,0,0", "1,0,0"],
        block_ids=[1, 1],
        scs=[nested_sc],
        local_rotation=[0.0, 0.0, 0.0, 1.0],
    )
    info = inspect_prefab_bytes(raw, source_kind="subobject")
    assert info["recommended_place_mode"] == "attach_subconstruct"
    assert info["root_block_count"] == 2
    assert info["total_block_count"] == 4  # root 2 + SC 1 + nested SC 1
    assert info["subconstruct_count"] == 2
    assert info["is_multi_construct"] is True

    # Non-subobject kind with persistent index > 0 and a unit quaternion also attaches.
    info2 = inspect_prefab_bytes(
        _make_prefab_bytes(blp=["0,0,0"], block_ids=[1], persistent_index=7, local_rotation=[0.0, 0.0, 0.0, 1.0]),
        source_kind="prefab",
    )
    assert info2["recommended_place_mode"] == "attach_subconstruct"
    assert info2["persistent_sub_object_index"] == 7

    # Persistent index > 0 but non-unit quaternion stays stamp_blocks.
    info3 = inspect_prefab_bytes(
        _make_prefab_bytes(blp=["0,0,0"], block_ids=[1], persistent_index=7, local_rotation=[0.5, 0.0, 0.0, 0.0]),
        source_kind="prefab",
    )
    assert info3["recommended_place_mode"] == "stamp_blocks"

    # Explicit SCs: None is ignored (missing/None SCs), not an error.
    info4 = inspect_prefab_bytes(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1], scs=None))
    assert info4["subconstruct_count"] == 0
    assert info4["recommended_place_mode"] == "stamp_blocks"


def test_inspect_block_data_bci_and_col_flags() -> None:
    # Whitespace-only BlockData does not count; nested SC BlockData does.
    nested_sc = {"BLP": ["0,0,0"], "BlockIds": [1], "BlockData": "   ", "SCs": []}
    info = inspect_prefab_bytes(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1], block_data="  ", scs=[nested_sc]))
    assert info["has_block_data"] is False

    info2 = inspect_prefab_bytes(
        _make_prefab_bytes(
            blp=["0,0,0"],
            block_ids=[1],
            scs=[{"BLP": ["1,1,1"], "BlockIds": [1], "BlockData": "payload"}],
        )
    )
    assert info2["has_block_data"] is True

    # BCI: zero-only is False; non-zero at root or nested is True.
    assert inspect_prefab_bytes(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1], bci=[0, 0]))["has_non_zero_bci"] is False
    assert inspect_prefab_bytes(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1], bci=[0, 3]))["has_non_zero_bci"] is True
    assert inspect_prefab_bytes(
        _make_prefab_bytes(blp=["0,0,0"], block_ids=[1], scs=[{"BLP": ["1,0,0"], "BlockIds": [1], "BCI": [2]}])
    )["has_non_zero_bci"] is True

    # COL presence flips col_is_null.
    assert inspect_prefab_bytes(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1]))["col_is_null"] is True
    assert inspect_prefab_bytes(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1], col=["1,1,1,1"]))["col_is_null"] is False


def test_inspect_source_kind_normalization_and_validation() -> None:
    raw = _make_prefab_bytes(blp=["0,0,0"], block_ids=[1])
    assert inspect_prefab_bytes(raw, source_kind=" SubObject ")["source_kind"] == "subobject"
    assert inspect_prefab_bytes(raw, source_kind="MOD_PREFAB")["source_kind"] == "mod_prefab"
    assert inspect_prefab_bytes(raw, source_kind="session")["source_kind"] == "session"
    assert inspect_prefab_bytes(raw, source_kind="upload")["source_kind"] == "upload"
    assert set(VALID_SOURCE_KINDS) == set(PREFAB_KINDS) | {"session", "upload"}

    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(raw, source_kind="bogus")
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(raw, source_kind=123)  # type: ignore[arg-type]
    with pytest.raises(PrefabValidationError):
        PrefabStore().put(raw, summary={}, source_kind=None)  # type: ignore[arg-type]


def test_inspect_malformed_nonfinite_and_bool_index_raise() -> None:
    # Non-JSON, non-object JSON, missing Blueprint object.
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(b"not json at all")
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps([1, 2, 3]).encode())
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Name": "x"}).encode())

    # Wrong vector lengths and malformed strings.
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"LocalPosition": [1.0, 2.0]}}).encode())
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"LocalRotation": "1,2,3"}}).encode())
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"LocalPosition": "a,b,c"}}).encode())

    # Non-finite values (json emits NaN/Infinity literals which Python's json accepts).
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"LocalPosition": [float("nan"), 0.0, 0.0]}}).encode())
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"LocalRotation": [0.0, 0.0, 0.0, float("inf")]}}).encode())

    # Boolean and float PersistentSubObjectIndex are rejected.
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"PersistentSubObjectIndex": True}}).encode())
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"PersistentSubObjectIndex": 1.9}}).encode())
    # Boolean values inside dict vector/quaternion fields are rejected.
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(
            json.dumps({"Blueprint": {"LocalRotation": {"x": False, "y": False, "z": False, "w": True}}}).encode()
        )

    # Invalid SCs structures.
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"SCs": {"a": 1}}}).encode())
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(json.dumps({"Blueprint": {"SCs": [1, 2]}}).encode())
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(
            json.dumps({"Blueprint": {"SCs": [{"BLP": ["0,0,0"], "SCs": "not-a-list"}]}}).encode()
        )


def test_inspect_size_and_type_guards() -> None:
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes(b"")
    with pytest.raises(PrefabValidationError):
        inspect_prefab_bytes("text not bytes")  # type: ignore[arg-type]
    with pytest.raises(PrefabTooLargeError):
        inspect_prefab_bytes(b"x" * 64, max_bytes=32)
    # Boundary: exactly max_bytes is allowed.
    info = inspect_prefab_bytes(json.dumps({"Blueprint": {}}).encode(), max_bytes=len(json.dumps({"Blueprint": {}}).encode()))
    assert info["size_bytes"] > 0
    # bytearray / memoryview are accepted and normalized.
    raw = bytearray(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1]))
    assert inspect_prefab_bytes(raw)["size_bytes"] == len(raw)
    assert inspect_prefab_bytes(memoryview(raw))["size_bytes"] == len(raw)
    # Default cap constant is exported.
    assert MAX_PREFAB_ENTRY_BYTES == 64 * 1024 * 1024


def test_inspect_with_catalog_uses_summary_fields() -> None:
    blp = [f"{x},0,{z}" for x in (-1, 0, 1) for z in (-1, 0, 1)]
    raw = _make_prefab_bytes(blp=blp, block_ids=[1] * 9, name="Deck9")
    info = inspect_prefab_bytes(raw, catalog=_build_catalog())
    summary = info
    assert summary["calculated_block_cost"] == pytest.approx(45.0)  # 9 metal blocks * 5.0
    assert summary["total_weight"] == pytest.approx(360.0)  # 9 * 40.0
    assert summary["unmapped_guid_count"] == 0
    assert summary["bounds_min"] == [-1.5, -0.5, -1.5]
    assert summary["bounds_max"] == [1.5, 0.5, 1.5]
    assert summary["dimensions"] == [3.0, 1.0, 3.0]
    assert summary["name"] == "Deck9"
    assert summary["source_kind"] == "prefab"


def test_inspect_name_resolution_precedence() -> None:
    raw = _make_prefab_bytes(name="DataName", blp=["0,0,0"], block_ids=[1])
    # Explicit name wins (stripped).
    assert inspect_prefab_bytes(raw, name="  Explicit  ")["name"] == "Explicit"
    # Explicit name that strips to empty falls through to data["Name"].
    assert inspect_prefab_bytes(raw, name="   ")["name"] == "DataName"
    # No name and no data Name -> path stem.
    assert inspect_prefab_bytes(json.dumps({"Blueprint": {}}).encode(), path="/tmp/prefabs/widget.blueprint")["name"] == "widget"
    # Nothing at all -> fallback constant.
    assert inspect_prefab_bytes(json.dumps({"Blueprint": {}}).encode())["name"] == "Untitled Prefab"


# ---------------------------------------------------------------------------
# Session store: PrefabStore
# ---------------------------------------------------------------------------


def test_store_lru_eviction_by_count() -> None:
    store = PrefabStore(max_entries=2, max_total_bytes=1024, max_entry_bytes=512)
    e1 = store.put(b"a" * 10, summary={"n": 1})
    e2 = store.put(b"b" * 10, summary={"n": 2})
    e3 = store.put(b"c" * 10, summary={"n": 3})
    assert store.entry_count == 2
    assert store.get_bytes(e1["id"]) is None  # oldest evicted
    assert store.get_bytes(e2["id"]) is not None
    assert store.get_bytes(e3["id"]) is not None
    assert store.total_bytes == 20


def test_store_lru_eviction_by_bytes_and_touch() -> None:
    store = PrefabStore(max_entries=10, max_total_bytes=100, max_entry_bytes=60)
    e1 = store.put(b"1" * 60, summary={"n": 1})
    e2 = store.put(b"2" * 60, summary={"n": 2})
    assert store.entry_count == 1  # 120 > 100 -> oldest evicted
    assert store.get_bytes(e1["id"]) is None
    assert store.get_bytes(e2["id"]) is not None
    # Touching e2 does not resurrect e1; a fresh put evicts e2 (now LRU).
    store.get_bytes(e2["id"])
    e3 = store.put(b"3" * 60, summary={"n": 3})
    assert store.get_bytes(e2["id"]) is None
    assert store.get_bytes(e3["id"]) is not None


def test_store_overwrite_accounting_and_oversize_guard() -> None:
    store = PrefabStore(max_entries=4, max_total_bytes=100, max_entry_bytes=90)
    store.put(b"x" * 50, summary={"n": 1}, prefab_id="same")
    store.put(b"x" * 60, summary={"n": 2}, prefab_id="same")
    assert store.entry_count == 1
    assert store.total_bytes == 60  # replaced, not appended
    assert store.get_bytes("same") == b"x" * 60

    # Oversized entries raise before evicting anything: existing entries stay intact.
    with pytest.raises(PrefabTooLargeError):
        store.put(b"y" * 101, summary={"n": 3}, prefab_id="big")  # > max_entry_bytes and > max_total_bytes
    assert store.entry_count == 1
    assert store.get_bytes("same") == b"x" * 60

    # Entry cap smaller than total cap also rejects oversized single entries.
    small_store = PrefabStore(max_entries=4, max_total_bytes=100, max_entry_bytes=10)
    small_store.put(b"z" * 10, summary={"n": 1})
    with pytest.raises(PrefabTooLargeError):
        small_store.put(b"z" * 11, summary={"n": 2})
    assert small_store.entry_count == 1


def test_store_defensive_copy_isolation() -> None:
    store = PrefabStore()
    summary = {"nested": {"list": [1, 2], "tag": "orig"}}
    returned = store.put(b"payload", summary=summary, name="iso")
    entry_id = returned["id"]

    # Mutating the returned view does not leak into the store.
    returned["summary"]["nested"]["list"].append(3)
    returned["name"] = "mutated"
    # Mutating the caller's original dict does not leak into the store.
    summary["nested"]["tag"] = "changed"

    stored = store.get_entry(entry_id)
    assert stored["summary"]["nested"]["list"] == [1, 2]
    assert stored["summary"]["nested"]["tag"] == "orig"
    assert stored["name"] == "iso"

    # Stored bytes are an immutable snapshot of a mutable input.
    raw = bytearray(b"mutable")
    stored_entry = store.put(raw, summary={"n": 1}, prefab_id="mv")
    raw[0] = ord("X")
    assert store.get_bytes("mv") == b"mutable"
    assert stored_entry["size_bytes"] == 7


def test_store_list_entries_mru_order_without_mutation() -> None:
    store = PrefabStore(max_entries=5, max_total_bytes=1024, max_entry_bytes=512)
    ids = [store.put(f"id-{i}".encode(), summary={"i": i}, prefab_id=f"pf{i}")["id"] for i in range(3)]
    assert [e["id"] for e in store.list_entries()] == ["pf2", "pf1", "pf0"]
    # list_entries must not disturb LRU order.
    assert [e["id"] for e in store.list_entries()] == ["pf2", "pf1", "pf0"]
    # get_entry touches: pf0 becomes MRU.
    store.get_entry("pf0")
    assert [e["id"] for e in store.list_entries()] == ["pf0", "pf2", "pf1"]
    # Entries returned are defensive copies (no raw bytes exposed).
    listed = store.list_entries()
    assert all("_bytes" not in e and "bytes" not in e for e in listed)


def test_store_delete_clear_and_validation() -> None:
    store = PrefabStore(max_entries=4, max_total_bytes=1024, max_entry_bytes=512)
    store.put(b"aaaa", summary={"n": 1}, prefab_id="d1")
    store.put(b"bb", summary={"n": 2}, prefab_id="d2")
    assert store.total_bytes == 6
    assert store.delete("d1") is True
    assert store.delete("d1") is False
    assert store.total_bytes == 2
    assert store.entry_count == 1
    store.clear()
    assert store.entry_count == 0
    assert store.total_bytes == 0
    assert store.get_bytes("d2") is None

    # Constructor validation: positive ints only, bools rejected.
    for bad in (0, -1, True, 2.5, "10"):
        with pytest.raises(ValueError):
            PrefabStore(max_entries=bad)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        PrefabStore(max_total_bytes=0)
    with pytest.raises(ValueError):
        PrefabStore(max_entry_bytes=False)  # type: ignore[arg-type]

    # put() validation.
    store2 = PrefabStore()
    with pytest.raises(PrefabValidationError):
        store2.put(b"", summary={})
    with pytest.raises(PrefabValidationError):
        store2.put(b"x", summary={}, source_kind="nope")
    with pytest.raises(PrefabValidationError):
        store2.put(b"x", summary=["not", "a", "dict"])
    with pytest.raises(PrefabValidationError):
        store2.put(b"x", summary={}, prefab_id="")
    with pytest.raises(PrefabValidationError):
        store2.put(b"x", summary={}, prefab_id="has\x00nul")
    generated = store2.put(b"x", summary={})
    assert generated["id"].startswith("pf_")
    assert len(generated["id"]) == 15
    assert generated["source_kind"] == "session"
    assert generated["name"] is None
    assert "created_at" in generated and generated["created_at"].endswith("Z")


def test_store_multithreaded_smoke() -> None:
    store = PrefabStore(max_entries=64, max_total_bytes=1024 * 1024, max_entry_bytes=256)
    errors: list[BaseException] = []

    def worker(thread_index: int) -> None:
        try:
            for i in range(25):
                entry_id = f"pf_t{thread_index}_{i}"
                store.put(f"payload-{thread_index}-{i}".encode(), summary={"t": thread_index, "i": i}, prefab_id=entry_id)
                store.get_entry(entry_id)
                store.list_entries()
                if i % 5 == 0:
                    store.delete(entry_id)
        except BaseException as exc:  # pragma: no cover - surfaced via errors list
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert store.entry_count <= 64
    assert store.total_bytes <= 1024 * 1024
    # Every surviving entry returns exactly its stored bytes.
    for entry in store.list_entries():
        raw = store.get_bytes(entry["id"])
        assert raw is not None
        assert entry["size_bytes"] == len(raw)


# ---------------------------------------------------------------------------
# API: GET /api/prefabs
# ---------------------------------------------------------------------------


def _setup_prefab_client(tmp_path: Path) -> tuple[TestClient, Any]:
    bp_dir, game_dir, _, _, _ = _setup_prefab_tree(tmp_path)
    settings = Settings(
        game_dir=game_dir,
        blueprint_dirs=(bp_dir,),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=settings, catalog=_build_catalog())
    return TestClient(app), app.state.ftd_cad


def test_api_prefabs_endpoint_unfiltered_and_filtered(tmp_path: Path) -> None:
    client, state = _setup_prefab_client(tmp_path)

    res = client.get("/api/prefabs")
    assert res.status_code == 200
    payload = res.json()
    assert payload["blueprint_dirs"] == [os.path.realpath(str(tmp_path / "bps"))]
    assert payload["game_dir"] == os.path.realpath(str(tmp_path / "game"))
    assert payload["session"] == []
    by_kind = {f["kind"]: f for f in payload["files"]}
    assert set(by_kind) == set(PREFAB_KINDS)
    assert by_kind["prefab"]["read_only"] is False
    assert by_kind["subobject"]["read_only"] is False
    assert by_kind["default_prefab"]["read_only"] is True
    assert by_kind["mod_prefab"]["read_only"] is True
    assert by_kind["mod_prefab"]["mod"] == "TestMod"
    assert by_kind["prefab"]["profile"] == "Profile1"

    # Disk-kind filter: only matching files, no session entries.
    res_prefab = client.get("/api/prefabs", params={"kind": "prefab"})
    assert res_prefab.status_code == 200
    assert [f["kind"] for f in res_prefab.json()["files"]] == ["prefab"]
    assert res_prefab.json()["session"] == []

    # Case-normalized + whitespace-stripped kind.
    res_sub = client.get("/api/prefabs", params={"kind": " SUBOBJECT "})
    assert res_sub.status_code == 200
    assert [f["kind"] for f in res_sub.json()["files"]] == ["subobject"]

    # Session kind: files empty, session lists store entries.
    state.prefab_store.put(_make_prefab_bytes(blp=["0,0,0"], block_ids=[1]), summary={"blocks": 1}, name="SessOne")
    res_session = client.get("/api/prefabs", params={"kind": "session"})
    assert res_session.status_code == 200
    assert res_session.json()["files"] == []
    session_ids = [e["id"] for e in res_session.json()["session"]]
    assert len(session_ids) == 1
    assert res_session.json()["session"][0]["name"] == "SessOne"

    # Unfiltered now shows both disk files and the session entry.
    res_all = client.get("/api/prefabs")
    assert len(res_all.json()["files"]) == 4
    assert len(res_all.json()["session"]) == 1

    # Invalid kind -> 400 (not 500).
    bad = client.get("/api/prefabs", params={"kind": "vehicle"})
    assert bad.status_code == 400
    assert "Invalid prefab kind" in bad.json()["detail"]


def test_api_prefabs_missing_dirs_and_store_survives_rebuild(tmp_path: Path) -> None:
    # Missing game dir and empty blueprint dirs must not crash discovery.
    settings = Settings(
        game_dir=tmp_path / "absent_game",
        blueprint_dirs=(tmp_path / "absent_bps",),
        catalog_cache_path=tmp_path / "catalog.json",
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    app = create_app(settings=settings)
    client = TestClient(app)
    res = client.get("/api/prefabs")
    assert res.status_code == 200
    assert res.json()["files"] == []
    assert res.json()["session"] == []

    # With a rebuildable (empty) game tree, catalog rebuild keeps prefab session entries.
    (tmp_path / "game2" / "From_The_Depths_Data" / "StreamingAssets" / "Mods").mkdir(parents=True)
    settings2 = Settings(
        game_dir=tmp_path / "game2",
        blueprint_dirs=(tmp_path / "bps2",),
        catalog_cache_path=tmp_path / "catalog2.json",
        frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    app2 = create_app(settings=settings2)
    client2 = TestClient(app2)
    state2 = app2.state.ftd_cad
    state2.prefab_store.put(b"{}", summary={"n": 1}, prefab_id="pf_keep")
    state2.rebuild_catalog()
    assert state2.prefab_store.entry_count == 1
    res2 = client2.get("/api/prefabs", params={"kind": "session"})
    assert res2.status_code == 200
    assert [e["id"] for e in res2.json()["session"]] == ["pf_keep"]
