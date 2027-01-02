"""D20 Part 1 tail + 3.2: prefab inspect/create/session endpoints, source_kind tagging, MCP tools."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ftd_cad.api import create_app
from ftd_cad.catalog import Catalog, CatalogItem, DEFAULT_ATTACH, DEFAULT_FLAGS, MeshRecord
from ftd_cad.config import Settings
from ftd_cad.mcp_server import FtdCadMcpServer

METAL = "11111111-1111-1111-1111-111111111111"
ALLOY = "22222222-2222-2222-2222-222222222222"
MESH_METAL = "99999999-9999-4999-8999-999999999991"


def _item(guid: str, name: str, *, mesh_guid: str | None = None) -> CatalogItem:
    return CatalogItem(
        guid=guid, raw_name=name, display_name=name, category="C", category_label="C",
        material_group="Metal", category_color=[0.5] * 3, lod_color=[0.5] * 3,
        cost=5.0, weight=40.0, health=10.0, armour_class=1.0, size_neg=[0, 0, 0], size_pos=[0, 0, 0],
        local_center=[0.0, 0.0, 0.0], voxel_count=1, flags=dict(DEFAULT_FLAGS),
        attach_directions=dict(DEFAULT_ATTACH), roles=[], mesh_guid=mesh_guid, is_full_opaque_box=True,
    )


def _catalog() -> Catalog:
    return Catalog(
        {METAL: _item(METAL, "Metal", mesh_guid=MESH_METAL), ALLOY: _item(ALLOY, "Alloy")},
        meshes={
            MESH_METAL: MeshRecord(
                guid=MESH_METAL,
                name="metal_cube",
                obj_path="/virtual/metal_cube.obj",
                scale=[1.0, 1.0, 1.0],
                mod_name="Core_Structural",
            )
        },
        base_item_count=2, dup_item_count=0, mesh_count=1, resolved_mesh_count=1,
        mod_count=0, extra_mod_item_count=0, game_dir="", cache_path="", built_at="",
    )


def _construct(num: int, ids: list[int], blp: list[str], bci: list[int], *, pos: str = "0,0,0", pid: int = 0, scs: list | None = None) -> dict[str, Any]:
    return {
        "ItemNumber": num, "BlockIds": ids, "BLP": blp, "BLR": [0] * len(ids), "BCI": bci,
        "BlockData": "", "BlockState": "0", "BlockCount": len(ids), "AliveCount": len(ids),
        "TotalBlockCount": len(ids), "COL": ["0,0,0,0"], "LocalPosition": pos,
        "LocalRotation": "0,0,0,1", "PersistentSubObjectIndex": pid, "SCs": scs or [],
    }


def _raw_bytes(name: str = "Source") -> bytes:
    child = _construct(2, [2], ["0,0,0"], [0], pid=2)
    root = _construct(0, [1, 1], ["0,0,0", "2,0,0"], [7, 0], scs=[child])
    root["COL"] = ["0.5,0.5,0.5,1"] * 32
    root.update({"MinCords": "0,0,0", "MaxCords": "2,0,0"})
    return json.dumps({"Name": name, "Version": 3, "ItemDictionary": {"1": METAL, "2": ALLOY}, "Blueprint": root}).encode()


@pytest.fixture
def env(tmp_path: Path) -> dict[str, Any]:
    bp_dir = tmp_path / "bps"
    profile = bp_dir / "Player Profiles" / "Profile1"
    prefabs_dir, subobjects_dir = profile / "PrefabsVersion2", profile / "SubObjectsVersion2"
    prefabs_dir.mkdir(parents=True)
    subobjects_dir.mkdir(parents=True)
    streaming = tmp_path / "game" / "From_The_Depths_Data" / "StreamingAssets"
    default_dir = streaming / "DefaultPrefabs"
    mod_dir = streaming / "Mods" / "TestMod" / "Prefab Blocks"
    default_dir.mkdir(parents=True)
    mod_dir.mkdir(parents=True)
    extra_dir = tmp_path / "extra_mods"
    extra_blocks = extra_dir / "Prefab Blocks"
    extra_blocks.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()

    files = {
        "source": bp_dir / "source.blueprint",
        "prefab": prefabs_dir / "mine_prefab.blueprint",
        "subobject": subobjects_dir / "mine_sub.blueprint",
        "default_prefab": default_dir / "def.blueprint",
        "mod_prefab": mod_dir / "mod.blueprint",
        "extra_mod": extra_blocks / "extra.blueprint",
        "outside": outside / "secret.blueprint",
    }
    for key, path in files.items():
        path.write_bytes(_raw_bytes(key))
    bad = prefabs_dir / "bad.blueprint"
    bad.write_bytes(b"not json")
    escape_path = prefabs_dir / "escape.blueprint"
    try:
        os.symlink(files["outside"], escape_path)
    except OSError:
        if os.name == "nt":
            import _winapi

            escape_dir = prefabs_dir / "escape_dir"
            _winapi.CreateJunction(str(outside), str(escape_dir))
            escape_path = escape_dir / "secret.blueprint"
        else:
            raise

    settings = Settings(
        game_dir=tmp_path / "game", blueprint_dirs=(bp_dir,), extra_mod_dirs=(extra_dir,),
        catalog_cache_path=tmp_path / "catalog.json", frontend_dist_dir=tmp_path / "nonexistent_dist",
    )
    catalog = _catalog()
    app = create_app(settings=settings, catalog=catalog)
    return {
        "client": TestClient(app), "state": app.state.ftd_cad, "settings": settings, "catalog": catalog,
        "mcp": FtdCadMcpServer(settings=settings, catalog=catalog), "files": files, "bad": bad,
        "escape_path": escape_path,
        "profile": profile, "prefabs_dir": prefabs_dir, "subobjects_dir": subobjects_dir,
        "game_dir": tmp_path / "game", "default_dir": default_dir, "mods_dir": streaming / "Mods",
    }


def _put_entry(env: dict[str, Any], name: str = "Entry1", source_kind: str = "prefab") -> dict[str, Any]:
    return env["state"].prefab_store.put(_raw_bytes(name), summary={}, name=name, source_kind=source_kind)


def _create(env: dict[str, Any], **overrides: Any):
    payload: dict[str, Any] = {
        "path": str(env["files"]["source"]), "name": "Created", "mode": "region",
        "min_pos": [0, 0, 0], "max_pos": [2, 0, 0], "include_child_subconstructs": False,
    }
    payload.update(overrides)
    return env["client"].post("/api/prefabs/create", json=payload)


def _mcp(env: dict[str, Any], name: str, args: dict[str, Any]) -> dict[str, Any]:
    resp = env["mcp"].handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}}
    )
    assert resp is not None and "result" in resp, resp
    return resp["result"]


def _mcp_json(env: dict[str, Any], name: str, args: dict[str, Any]) -> dict[str, Any]:
    result = _mcp(env, name, args)
    assert result["isError"] is False, result
    return json.loads(result["content"][0]["text"])


def _mcp_error(env: dict[str, Any], name: str, args: dict[str, Any], code: str) -> None:
    result = _mcp(env, name, args)
    assert result["isError"] is True, result
    assert code in result["content"][0]["text"], result


# ---------------------------------------------------------------------------
# Session entry endpoints
# ---------------------------------------------------------------------------


def test_session_entry_get_download_delete(env: dict[str, Any]) -> None:
    client = env["client"]
    entry = _put_entry(env, name='Bad "Name"')
    pid = entry["id"]

    got = client.get(f"/api/prefabs/{pid}")
    assert got.status_code == 200
    assert got.json()["id"] == pid and got.json()["name"] == 'Bad "Name"'
    assert client.get("/api/prefabs/pf_missing").status_code == 404

    dl = client.get(f"/api/prefabs/{pid}/download")
    assert dl.status_code == 200
    disposition = dl.headers["content-disposition"]
    assert disposition.startswith("attachment;") and ".blueprint" in disposition
    assert disposition.count('"') == 2  # embedded quote sanitized, only delimiters remain
    assert json.loads(dl.content)["Name"] == 'Bad "Name"'
    assert client.get("/api/prefabs/pf_missing/download").status_code == 404

    deleted = client.delete(f"/api/prefabs/{pid}")
    assert deleted.status_code == 200 and deleted.json() == {"deleted": True, "prefab_id": pid}
    assert client.get(f"/api/prefabs/{pid}").status_code == 404
    assert client.delete(f"/api/prefabs/{pid}").status_code == 404


# ---------------------------------------------------------------------------
# POST /api/prefabs/inspect
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "kind", "read_only"),
    [("prefab", "prefab", False), ("subobject", "subobject", False),
     ("default_prefab", "default_prefab", True), ("mod_prefab", "mod_prefab", True),
     ("extra_mod", "mod_prefab", True)],
)
def test_inspect_path_kinds(env: dict[str, Any], key: str, kind: str, read_only: bool) -> None:
    res = env["client"].post("/api/prefabs/inspect", json={"path": str(env["files"][key])})
    assert res.status_code == 200
    body = res.json()
    assert body["source_kind"] == kind and body["read_only"] is read_only
    assert body["path"] == os.path.realpath(str(env["files"][key]))


def test_inspect_session_and_errors(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    client = env["client"]
    entry = _put_entry(env, source_kind="subobject")
    res = client.post("/api/prefabs/inspect", json={"prefab_id": entry["id"]})
    assert res.status_code == 200
    assert res.json()["source_kind"] == "subobject" and res.json()["path"] is None

    assert client.post("/api/prefabs/inspect", json={"prefab_id": "pf_missing"}).status_code == 404
    assert client.post("/api/prefabs/inspect", json={}).status_code == 400
    both = {"path": str(env["files"]["prefab"]), "prefab_id": entry["id"]}
    assert client.post("/api/prefabs/inspect", json=both).status_code == 400
    assert client.post("/api/prefabs/inspect", json={"path": str(env["bad"])}).status_code == 400
    assert client.post("/api/prefabs/inspect", json={"path": str(env["files"]["outside"])}).status_code == 403
    assert client.post("/api/prefabs/inspect", json={"path": str(env["escape_path"])}).status_code == 403
    malformed = env["prefabs_dir"] / "malformed_struct.blueprint"
    malformed.write_text(json.dumps({"ItemDictionary": [], "Blueprint": {"BlockIds": 123}}), encoding="utf-8")
    assert client.post("/api/prefabs/inspect", json={"path": str(malformed)}).status_code == 400
    missing = env["prefabs_dir"] / "nope.blueprint"
    assert client.post("/api/prefabs/inspect", json={"path": str(missing)}).status_code == 404

    monkeypatch.setattr("ftd_cad.api.MAX_BLUEPRINT_BYTES", 16)
    assert client.post("/api/prefabs/inspect", json={"path": str(env["files"]["prefab"])}).status_code == 413


# ---------------------------------------------------------------------------
# POST /api/prefabs/create
# ---------------------------------------------------------------------------


def test_create_region_sources_and_modes(env: dict[str, Any]) -> None:
    client = env["client"]
    loaded = client.post("/api/blueprints/load", json={"path": str(env["files"]["source"]), "include_instances": False})
    bp_id = loaded.json()["blueprint_id"]
    opened = client.post("/api/editor/open", json={"path": str(env["files"]["source"]), "include_instances": False})
    ws_id = opened.json()["workspace_id"]

    plain = _create(env, workspace_id=None, blueprint_id=bp_id, path=None, name="ByBlueprint")
    assert plain.status_code == 200
    assert plain.json()["metadata"]["source_kind"] == "prefab"
    assert plain.json()["metadata"]["root_block_count"] == 2

    with_child = _create(env, workspace_id=ws_id, path=None, name="WithChild", include_child_subconstructs=True)
    assert with_child.status_code == 200
    assert with_child.json()["metadata"]["source_kind"] == "subobject"
    assert with_child.json()["metadata"]["subconstruct_count"] == 1

    by_path = _create(env, name="ByPath", color_mode="reset_slot_0", boundary_mode="contained", save_target="download")
    assert by_path.status_code == 200
    assert json.loads(by_path.content)["Blueprint"]["BCI"] == [0, 0]
    assert by_path.headers["x-prefab-source-kind"] == "prefab"

    sub = _create(env, name="Sub", mode="subconstruct", construct_index=1, min_pos=None, max_pos=None)
    assert sub.status_code == 200
    assert sub.json()["metadata"]["mode"] == "subconstruct"
    assert sub.json()["metadata"]["source_kind"] == "subobject"
    assert sub.json()["metadata"]["root_block_count"] == 1


def test_create_save_targets_and_duplicate(env: dict[str, Any]) -> None:
    saved = _create(env, name="Saved1", save_target="prefabs", profile="Profile1")
    assert saved.status_code == 200
    saved_path = Path(saved.json()["saved_path"])
    assert saved_path.parent == Path(os.path.realpath(str(env["prefabs_dir"])))
    assert json.loads(saved_path.read_text(encoding="utf-8"))["Name"] == "Saved1"
    assert saved.json()["profile"] == "Profile1"
    assert _create(env, name="Saved1", save_target="prefabs", profile="Profile1").status_code == 409

    sub = _create(env, name="SavedSub", mode="subconstruct", construct_index=1, min_pos=None, max_pos=None,
                  save_target="subobjects", filename="custom_sub")
    assert sub.status_code == 200
    assert Path(sub.json()["saved_path"]).parent == Path(os.path.realpath(str(env["subobjects_dir"])))
    assert Path(sub.json()["saved_path"]).name == "custom_sub.blueprint"

    session = _create(env, name="Sess1")
    assert session.status_code == 200
    assert env["state"].prefab_store.get_entry(session.json()["prefab_id"]) is not None


@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"construct_index": True, "mode": "subconstruct", "min_pos": None, "max_pos": None}, 400),
        ({"min_pos": [True, 0, 0]}, 400),
        ({"max_pos": [0, False, 0]}, 400),
        ({"save_target": "prefabs", "profile": "../x"}, 400),
        ({"save_target": "prefabs", "profile": "D:"}, 400),
        ({"save_target": "prefabs", "profile": "Nope"}, 404),
        ({"save_target": "prefabs", "filename": "a/b"}, 400),
        ({"mode": "box"}, 400),
        ({"color_mode": "nope"}, 400),
        ({"boundary_mode": "nope"}, 400),
        ({"save_target": "game"}, 400),
        ({"path": None}, 400),
        ({"blueprint_id": "whatever"}, 400),
        ({"mode": "subconstruct", "construct_index": 0, "min_pos": None, "max_pos": None}, 400),
        ({"workspace_id": "missing_ws", "path": None}, 404),
        ({"blueprint_id": "missing_bp", "path": None}, 404),
    ],
)
def test_create_rejects_bad_inputs(env: dict[str, Any], overrides: dict[str, Any], status: int) -> None:
    res = _create(env, **overrides)
    assert res.status_code == status, res.text


# ---------------------------------------------------------------------------
# source_kind tagging on load / editor open
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "kind"),
    [("prefab", "prefab"), ("subobject", "subobject"), ("default_prefab", "default_prefab"),
     ("mod_prefab", "mod_prefab"), ("extra_mod", "mod_prefab"), ("source", "constructable")],
)
def test_load_and_open_source_kind(env: dict[str, Any], key: str, kind: str) -> None:
    client = env["client"]
    path = str(env["files"][key])
    loaded = client.post("/api/blueprints/load", json={"path": path, "include_instances": False})
    assert loaded.status_code == 200 and loaded.json()["source_kind"] == kind

    opened = client.post("/api/editor/open", json={"path": path, "include_instances": False})
    assert opened.status_code == 200 and opened.json()["source_kind"] == kind
    fetched = client.get(f"/api/editor/{opened.json()['workspace_id']}")
    assert fetched.status_code == 200 and fetched.json()["source_kind"] == kind


def test_open_blank_and_prefab_id_and_save_copy_guards(env: dict[str, Any]) -> None:
    client = env["client"]
    blank = client.post("/api/editor/open", json={"blank": True, "include_instances": False})
    assert blank.status_code == 200 and blank.json()["source_kind"] == "constructable"

    entry = _put_entry(env, source_kind="prefab")
    by_id = client.post("/api/editor/open", json={"prefab_id": entry["id"], "include_instances": False})
    assert by_id.status_code == 200 and by_id.json()["source_kind"] == "prefab"
    loaded = client.post("/api/blueprints/load", json={"prefab_id": entry["id"], "include_instances": False})
    assert loaded.status_code == 200 and loaded.json()["source_kind"] == "prefab"
    both = {"path": str(env["files"]["source"]), "prefab_id": entry["id"]}
    assert client.post("/api/editor/open", json=both).status_code == 400
    assert client.post("/api/blueprints/load", json=both).status_code == 400

    ws_id = by_id.json()["workspace_id"]
    for target in (env["game_dir"], env["default_dir"], env["mods_dir"]):
        res = client.post(f"/api/editor/{ws_id}/save-copy", json={"filename": "copy1.blueprint", "target_dir": str(target)})
        assert res.status_code == 403, (target, res.text)


# ---------------------------------------------------------------------------
# MCP tools
# ---------------------------------------------------------------------------


def _mcp_create_args(env: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    args: dict[str, Any] = {
        "path": str(env["files"]["source"]), "name": "McpMade", "mode": "region",
        "min_pos": [0, 0, 0], "max_pos": [0, 0, 0], "include_child_subconstructs": False,
    }
    args.update(overrides)
    return args


def test_mcp_list_prefabs(env: dict[str, Any]) -> None:
    payload = _mcp_json(env, "list_prefabs", {})
    assert set(payload) == {"blueprint_dirs", "game_dir", "total_found", "returned_count", "truncated", "files", "session"}
    assert {"prefab", "subobject", "default_prefab", "mod_prefab"} <= {f["kind"] for f in payload["files"]}
    assert payload["returned_count"] == len(payload["files"]) + len(payload["session"])

    limited = _mcp_json(env, "list_prefabs", {"kind": "prefab", "limit": 1})
    assert limited["returned_count"] == 1 and limited["truncated"] is True
    assert all(f["kind"] == "prefab" for f in limited["files"])

    queried = _mcp_json(env, "list_prefabs", {"query": "MINE_PREFAB"})
    assert [f["name"] for f in queried["files"]] == ["mine_prefab"]

    _mcp_error(env, "list_prefabs", {"kind": "bogus"}, "400")
    _mcp_error(env, "list_prefabs", {"limit": 0}, "must be >=")


def test_mcp_create_prefab_targets_and_errors(env: dict[str, Any]) -> None:
    session = _mcp_json(env, "create_prefab", _mcp_create_args(env))
    assert session["save_target"] == "session" and session["entry"]["source_kind"] == "prefab"
    # The MCP server owns its AppState; the session entry must be loadable through MCP.
    loaded = _mcp_json(env, "load_blueprint", {"prefab_id": session["prefab_id"]})
    assert loaded["source_kind"] == "prefab"
    opened = _mcp_json(env, "open_workspace", {"prefab_id": session["prefab_id"]})
    assert opened["source_kind"] == "prefab"
    edited = _mcp_json(env, "apply_cad_ops", {"workspace_id": opened["workspace_id"], "op": {"type": "rename", "name": "RenamedPrefab"}})
    assert edited["source_kind"] == "prefab"
    undone = _mcp_json(env, "undo_redo_workspace", {"workspace_id": opened["workspace_id"], "action": "undo"})
    assert undone["source_kind"] == "prefab"

    session_list = _mcp_json(env, "list_prefabs", {"kind": "session"})
    assert [e["id"] for e in session_list["session"]] == [session["prefab_id"]]

    saved = _mcp_json(env, "create_prefab", _mcp_create_args(
        env, name="McpSaved", save_target="prefabs", profile="Profile1"))
    assert Path(saved["saved_path"]).parent == Path(os.path.realpath(str(env["prefabs_dir"])))
    _mcp_error(env, "create_prefab", _mcp_create_args(
        env, name="McpSaved", save_target="prefabs", profile="Profile1"), "409")

    sub = _mcp_json(env, "create_prefab", _mcp_create_args(
        env, name="McpSub", mode="subconstruct", construct_index=1, min_pos=None, max_pos=None,
        save_target="subobjects", profile="Profile1"))
    assert Path(sub["saved_path"]).parent == Path(os.path.realpath(str(env["subobjects_dir"])))

    _mcp_error(env, "create_prefab", _mcp_create_args(env, save_target="download"), "400")
    _mcp_error(env, "create_prefab", _mcp_create_args(env, save_target="prefabs", profile="../x"), "400")
    _mcp_error(env, "create_prefab", _mcp_create_args(env, mode="box"), "400")


def test_mcp_load_and_open_reject_mixed_selectors(env: dict[str, Any]) -> None:
    src = str(env["files"]["source"])
    _mcp_error(env, "load_blueprint", {"path": src, "prefab_id": "pf_x"}, "400")
    _mcp_error(env, "load_blueprint", {}, "400")
    _mcp_error(env, "open_workspace", {"path": src, "prefab_id": "pf_x"}, "exactly one")
    loaded_default = _mcp_json(env, "load_blueprint", {"path": str(env["files"]["default_prefab"])})
    assert loaded_default["source_kind"] == "default_prefab"


# ---------------------------------------------------------------------------
# D20 Part 2: inspect preview, upload, REST place-prefab, MCP place_prefab
# ---------------------------------------------------------------------------


def test_inspect_include_preview_and_truncation(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    client = env["client"]

    # Default include_preview=False omits "preview"
    no_prev = client.post("/api/prefabs/inspect", json={"path": str(env["files"]["prefab"])})
    assert no_prev.status_code == 200
    assert "preview" not in no_prev.json()

    # include_preview=True returns blocks, subconstructs, bounds, mesh_guids, truncated=False
    with_prev = client.post(
        "/api/prefabs/inspect",
        json={"path": str(env["files"]["prefab"]), "include_preview": True},
    )
    assert with_prev.status_code == 200
    body = with_prev.json()
    preview = body["preview"]
    assert preview["name"] == body["name"]
    assert len(preview["bounds_min"]) == 3
    assert len(preview["bounds_max"]) == 3
    assert preview["truncated"] is False
    assert preview["root_local_rotation"] == [0.0, 0.0, 0.0, 1.0]
    assert len(preview["blocks"]) == 2
    assert preview["blocks"][0] == {
        "guid": METAL,
        "mesh_guid": MESH_METAL,
        "position": [0, 0, 0],
        "rotation_index": 0,
        "size_info": [1, 1, 1],
        "local_center": [0.0, 0.0, 0.0],
    }
    assert preview["mesh_guids"] == [MESH_METAL]
    assert len(preview["subconstructs"]) == 1
    sc0 = preview["subconstructs"][0]
    assert sc0["local_position"] == [0.0, 0.0, 0.0]
    assert sc0["local_rotation"] == [0.0, 0.0, 0.0, 1.0]
    assert len(sc0["blocks"]) == 1
    assert sc0["blocks"][0]["guid"] == ALLOY
    assert sc0["blocks"][0]["mesh_guid"] is None
    assert sc0["subconstructs"] == []

    # Capping MAX_PREFAB_PREVIEW_BLOCKS triggers truncated=True (2 root + 1 child SC = 3 > 2)
    monkeypatch.setattr("ftd_cad.api.MAX_PREFAB_PREVIEW_BLOCKS", 2)
    capped = client.post(
        "/api/prefabs/inspect",
        json={"path": str(env["files"]["prefab"]), "include_preview": True},
    )
    assert capped.status_code == 200
    assert capped.json()["preview"]["truncated"] is True

    # Capping inside root blocks also truncates cleanly
    monkeypatch.setattr("ftd_cad.api.MAX_PREFAB_PREVIEW_BLOCKS", 1)
    capped1 = client.post(
        "/api/prefabs/inspect",
        json={"path": str(env["files"]["prefab"]), "include_preview": True},
    )
    assert capped1.status_code == 200
    assert capped1.json()["preview"]["truncated"] is True
    assert len(capped1.json()["preview"]["blocks"]) == 1


def test_upload_prefab_happy_oversize_and_malformed(
    env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    client = env["client"]

    # Valid upload -> 200 + stored in session store
    res = client.post(
        "/api/prefabs/upload",
        files={"file": ("uploaded_turret.blueprint", _raw_bytes("Uploaded Turret"), "application/json")},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["prefab_id"].startswith("pf_")
    assert body["summary"]["name"] == "Uploaded Turret"
    assert body["summary"]["source_kind"] == "session"
    assert body["size_bytes"] > 0
    assert env["state"].prefab_store.get_entry(body["prefab_id"]) is not None

    # Malformed JSON -> 400
    bad_json = client.post(
        "/api/prefabs/upload",
        files={"file": ("bad.blueprint", b"{not json", "application/json")},
    )
    assert bad_json.status_code == 400

    # Empty file -> 400
    empty_res = client.post(
        "/api/prefabs/upload",
        files={"file": ("empty.blueprint", b"", "application/json")},
    )
    assert empty_res.status_code == 400

    # Oversize upload -> 413
    monkeypatch.setattr("ftd_cad.api.MAX_BLUEPRINT_BYTES", 32)
    big_res = client.post(
        "/api/prefabs/upload",
        files={"file": ("big.blueprint", _raw_bytes("Too Big"), "application/json")},
    )
    assert big_res.status_code == 413


def test_rest_place_prefab_modes_collisions_security_and_undo_redo(env: dict[str, Any]) -> None:
    client = env["client"]

    # Open blank workspace
    ws_open = client.post("/api/editor/open", json={"blank": True, "name": "Host", "include_instances": False})
    assert ws_open.status_code == 200
    ws_id = ws_open.json()["workspace_id"]

    # 1. Stamp a plain root-only prefab (extracted via /api/prefabs/create into session)
    created = _create(env, name="RootOnly", include_child_subconstructs=False)
    assert created.status_code == 200
    prefab_id = created.json()["prefab_id"]

    stamped = client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={
            "prefab_id": prefab_id,
            "construct_index": 0,
            "position": [1, 0, 0],
            "yaw": 0,
            "mode": "stamp_blocks",
            "collision_mode": "error",
            "response_mode": "delta",
        },
    )
    assert stamped.status_code == 200
    s_body = stamped.json()
    assert s_body["response_mode"] == "delta"
    assert s_body["summary"]["total_blocks"] == 2
    assert s_body["last_op"]["type"] == "place_prefab"
    assert s_body["last_op"]["mode"] == "stamp_blocks"
    assert s_body["last_op"]["prefab_name"] == "RootOnly"
    assert s_body["last_op"]["stamped_blocks"] == 2
    assert s_body["last_op"]["attached_subconstructs"] == 0
    assert s_body["last_op"]["block_data_preserved"] == 0

    # 2. Collision modes at overlapping position [1, 0, 0]:
    # collision_mode="error" -> 400
    col_err = client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": prefab_id, "position": [1, 0, 0], "mode": "stamp_blocks", "collision_mode": "error"},
    )
    assert col_err.status_code == 400

    # collision_mode="skip" -> skips colliding blocks (placed=0, skipped=2)
    col_skip = client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": prefab_id, "position": [1, 0, 0], "mode": "stamp_blocks", "collision_mode": "skip"},
    )
    assert col_skip.status_code == 200
    assert col_skip.json()["last_op"]["skipped"] == 2
    assert col_skip.json()["last_op"]["stamped_blocks"] == 0

    # collision_mode="overwrite" -> replaces colliding blocks (deleted=2, stamped_blocks=2)
    col_over = client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": prefab_id, "position": [1, 0, 0], "mode": "stamp_blocks", "collision_mode": "overwrite"},
    )
    assert col_over.status_code == 200
    assert col_over.json()["last_op"]["deleted"] == 2
    assert col_over.json()["last_op"]["stamped_blocks"] == 2
    assert col_over.json()["summary"]["total_blocks"] == 2

    # 3. Attach subconstruct mode (from disk path in SubObjectsVersion2)
    attached = client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={
            "path": str(env["files"]["subobject"]),
            "position": [0, 2, 0],
            "yaw": 1,
            "mode": "attach_subconstruct",
            "include_instances": False,
            "response_mode": "delta",
        },
    )
    assert attached.status_code == 200
    a_body = attached.json()
    # Adding SCs automatically falls back to response_mode="full"
    assert a_body["response_mode"] == "full"
    assert a_body["last_op"]["mode"] == "attach_subconstruct"
    assert a_body["last_op"]["prefab_name"] == "subobject"
    assert a_body["last_op"]["attached_subconstructs"] == 2  # root + child SC from _raw_bytes
    assert a_body["last_op"]["attached_subconstruct_blocks"] == 3
    assert len(a_body["last_op"]["attached_construct_indices"]) == 2
    assert len(a_body["scene"]["constructs"]) == 3  # Main Hull + 2 attached SCs
    assert a_body["scene"]["summary"]["total_blocks"] == 5

    # Single UNDO detaches the attached subconstructs cleanly
    undone = client.post(f"/api/editor/{ws_id}/undo", json={"include_instances": False})
    assert undone.status_code == 200
    assert len(undone.json()["scene"]["constructs"]) == 1
    assert undone.json()["scene"]["summary"]["total_blocks"] == 2

    # Single REDO re-attaches them cleanly
    redone = client.post(f"/api/editor/{ws_id}/redo", json={"include_instances": False})
    assert redone.status_code == 200
    assert len(redone.json()["scene"]["constructs"]) == 3
    assert redone.json()["scene"]["summary"]["total_blocks"] == 5

    # 4. Security & validation errors
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"path": str(env["files"]["outside"])},
    ).status_code == 403
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"path": str(env["escape_path"])},
    ).status_code == 403
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": "pf_missing"},
    ).status_code == 404
    assert client.post(
        "/api/editor/ws_missing/place-prefab",
        json={"prefab_id": prefab_id},
    ).status_code == 404
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={},
    ).status_code == 400
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": prefab_id, "path": str(env["files"]["prefab"])},
    ).status_code == 400
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": prefab_id, "construct_index": True},
    ).status_code == 400
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": prefab_id, "yaw": True},
    ).status_code == 400
    assert client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"prefab_id": prefab_id, "mode": "bogus"},
    ).status_code == 400


def test_mcp_place_prefab_happy_security_and_unknown_arg(env: dict[str, Any]) -> None:
    ws = _mcp_json(env, "open_workspace", {"blank": True, "name": "McpHost"})
    ws_id = ws["workspace_id"]

    # Create session prefab inside MCP server state, then stamp it with place_prefab
    created = _mcp_json(env, "create_prefab", _mcp_create_args(env, name="McpStamp"))
    prefab_id = created["prefab_id"]

    placed = _mcp_json(
        env,
        "place_prefab",
        {
            "workspace_id": ws_id,
            "prefab_id": prefab_id,
            "position": [2, 0, 0],
            "yaw": 1,
            "mode": "stamp_blocks",
        },
    )
    assert placed["summary"]["total_blocks"] == 1
    assert placed["scene"]["instances"]["count"] == 0
    assert placed["source_kind"] == "constructable"
    assert placed["last_op"]["type"] == "place_prefab"
    assert placed["last_op"]["stamped_blocks"] == 1

    # Single undo removes stamped blocks
    undone = _mcp_json(env, "undo_redo_workspace", {"workspace_id": ws_id, "action": "undo"})
    assert undone["summary"]["total_blocks"] == 0

    # Place from read-only default_prefab path works
    from_path = _mcp_json(
        env,
        "place_prefab",
        {"workspace_id": ws_id, "path": str(env["files"]["default_prefab"]), "mode": "attach_subconstruct"},
    )
    assert from_path["last_op"]["attached_subconstructs"] == 2
    assert from_path["summary"]["total_blocks"] == 3

    # 403 allowlist rejection for outside path
    _mcp_error(
        env,
        "place_prefab",
        {"workspace_id": ws_id, "path": str(env["files"]["outside"])},
        "403",
    )

    # Unknown argument rejected
    _mcp_error(
        env,
        "place_prefab",
        {"workspace_id": ws_id, "prefab_id": prefab_id, "unknown_param": 1},
        "Unknown argument",
    )


def test_rest_prefab_deep_recursion_non_finite_and_bad_block_ids_return_400(env: dict[str, Any]) -> None:
    client = env["client"]
    ws_id = client.post("/api/editor/open", json={"blank": True, "name": "SecHost", "include_instances": False}).json()[
        "workspace_id"
    ]

    # 1. Deep SC recursion (>64 levels) returns 400 (never 500) on inspect(include_preview=True) and place-prefab
    node = _construct(0, [], [], [], pid=70)
    for lvl in range(69, -1, -1):
        node = _construct(0, [], [], [], pid=lvl, scs=[node])
    deep_path = env["prefabs_dir"] / "deep_sc.blueprint"
    deep_path.write_bytes(json.dumps({"Name": "DeepSC", "Version": 3, "ItemDictionary": {}, "Blueprint": node}).encode())

    insp_deep = client.post("/api/prefabs/inspect", json={"path": str(deep_path), "include_preview": True})
    assert insp_deep.status_code == 400

    place_deep = client.post(
        f"/api/editor/{ws_id}/place-prefab",
        json={"path": str(deep_path), "mode": "attach_subconstruct"},
    )
    assert place_deep.status_code == 400

    # 2. Non-finite Infinity / NaN JSON constant returns 400 (never 500)
    inf_path = env["prefabs_dir"] / "inf_prefab.blueprint"
    inf_path.write_bytes(
        b'{"Name":"Inf","Version":3,"ItemDictionary":{"1":"'
        + METAL.encode()
        + b'"},"Blueprint":{"BlockIds":[1],"BLP":[[Infinity,0,0]],"BLR":[0],"BCI":[0],"SCs":[]}}'
    )
    place_inf = client.post(f"/api/editor/{ws_id}/place-prefab", json={"path": str(inf_path)})
    assert place_inf.status_code == 400

    # 3. Bad BlockIds (float / bool / overflow) returns 400 (never 500)
    for tag, raw_bid in (("float", 1.5), ("bool", True), ("overflow", 10**25)):
        bad_path = env["prefabs_dir"] / f"bad_bid_{tag}.blueprint"
        bad_bp = _construct(0, [raw_bid], ["0,0,0"], [0], pid=-1)  # type: ignore[list-item]
        bad_path.write_bytes(
            json.dumps({"Name": f"Bad_{tag}", "Version": 3, "ItemDictionary": {"1": METAL}, "Blueprint": bad_bp}).encode()
        )
        res = client.post(f"/api/editor/{ws_id}/place-prefab", json={"path": str(bad_path), "mode": "stamp_blocks"})
        assert res.status_code == 400, f"Expected 400 for {tag}, got {res.status_code}: {res.text}"
