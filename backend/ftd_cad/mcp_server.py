"""Local MCP (Model Context Protocol) JSON-RPC 2.0 stdio server for FtD CAD Tier 5.

Exposes all 22 typed Tier 5/5.5 inspection, geometry solver, spatial query, headless PNG rendering,
prefab placement, beam consolidation, symmetry audit/sync, and structural CAD editing tools
directly over newline-delimited stdio against an in-process :class:`ftd_cad.api.AppState`.

All diagnostic output goes strictly to ``sys.stderr``; ``sys.stdout`` emits
only newline-delimited JSON-RPC 2.0 frames.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import sys
from typing import Any, Callable, TextIO

from fastapi import HTTPException

from . import __version__
from .api import (
    MAX_BLUEPRINT_BYTES,
    AppState,
    _extract_prefab_core,
    _load_blueprint_from_path,
    _load_prefab_from_session,
    _load_prefab_raw_for_placement,
    _resolve_diff_blueprint,
    _write_save_copy,
    strip_diff_instances,
    strip_lint_instances,
)
from .beam_optimizer import BeamOptimizeError, plan_beam_consolidation
from .blueprint import LoadedBlueprint
from .catalog import Catalog
from .config import Settings, discover_blueprint_files, discover_prefab_files
from .diff import LoadedDiff, diff_blueprints
from .editor import (
    MAX_OPS_BLOCKS_PER_CALL,
    BlueprintWorkspace,
    WorkspaceRevisionConflictError,
    strip_scene_instances,
)
from .linter import LintOptions, LoadedLint, lint_blueprint
from .geometry import analyze_item_geometry, project_geometry_at_blr, solve_block_rotation
from .prefab_stamp import PrefabStampError
from .prefabs import PREFAB_KINDS
from .serializer import parse_block_data_tlv
from .symmetry import SymmetryError, audit_construct_symmetry, plan_mirror_sync

logger = logging.getLogger("ftd_cad.mcp")

SUPPORTED_PROTOCOL_VERSIONS: tuple[str, ...] = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

JSONRPC_PARSE_ERROR = -32700
JSONRPC_INVALID_REQUEST = -32600
JSONRPC_METHOD_NOT_FOUND = -32601
JSONRPC_INVALID_PARAMS = -32602
JSONRPC_INTERNAL_ERROR = -32603
MCP_RESOURCE_NOT_FOUND = -32002

AGENT_GUIDE_URI = "ftd-cad://guide/agent"
AGENT_GUIDE_NAME = "FtD CAD Agent Guide"
AGENT_GUIDE_DESCRIPTION = (
    "Complete on-demand reference for FtD CAD coordinates, workflow, all 10 apply_cad_ops "
    "JSON schemas, verified BLR 0..23 rotations, BlockData/TLV inspection, and safety invariants."
)

MCP_SERVER_INSTRUCTIONS = (
    "FtD CAD local MCP server (From The Depths blueprints, read-only game data).\n"
    "\n"
    "Coordinates (Unity left-handed): +X Starboard (Right), +Y Up, +Z Bow (Forward). "
    "construct_index=0 is the main hull; >=1 are sub-constructs (turrets/spinblocks/pistons) "
    "in local coordinates. query_slice(axis='z') puts +X right; render_views_png Front looks "
    "from +Z toward -Z (-X Port right, +X Stbd left).\n"
    "\n"
    "Workflow:\n"
    "1. list_blueprints / list_prefabs -> load_blueprint(path|prefab_id) (check "
    "constructs[].subsystems first instead of guessing by block count).\n"
    "2. Before placing slopes/corners/transitions, call find_block_rotation or "
    "inspect_block_geometry. Verify with render_views_png(render_mode='mesh', views='iso_all', "
    "min_pos=[...], max_pos=[...]), render_slice_png, and query tools.\n"
    "3. open_workspace(path|blueprint_id|prefab_id|blank) -> apply_cad_ops (op/ops, max 50), "
    "place_prefab (stamp/attach prefabs), optimize_beams (merge 1m runs to 2m-4m beams), "
    "audit_symmetry, or mirror_sync (atomic X-plane sync).\n"
    "4. Check export_blueprint(mode='diff'|'lint') and re-render.\n"
    "5. Persist with export_blueprint(mode='save_copy') or extract via create_prefab.\n"
    "\n"
    "Critical rules:\n"
    "- Use move_region (NEVER copy_paste_region + delete_region) to relocate blocks; "
    "preserves BlockData, BlockStringData, BP1/BP2, states.\n"
    "- Heed moved_with_block_data / copied_with_block_data / BlockData warnings: binary data "
    "is verbatim or omitted on mirror_sync, so local references may need in-game relinking.\n"
    "- inspect_block(include_block_data_tlv=true) returns lossless ftd_tlv_v1 framing or "
    "raw_hex_fallback.\n"
    "- save_copy and create_prefab(save_target='prefabs'|'subobjects') never overwrite "
    "(409) and stay inside blueprint_dirs (403; 64 MB / 413).\n"
    "\n"
    "Read MCP resource ftd-cad://guide/agent (resources/list, resources/read) for exact "
    "JSON examples of all 10 CAD ops, prefab/beam/symmetry tools, and verified BLR 0..23 indices."
)

MCP_AGENT_GUIDE_MARKDOWN = """# FtD CAD Agent Guide (`ftd-cad://guide/agent`)

On-demand technical reference for the FtD CAD local MCP server. All game data under the configured *From The Depths* installation is strictly read-only.

## 1. Coordinate System & Constructs

Native From The Depths (Unity left-handed) axes:
- `+X` = Right (Starboard), `-X` = Left (Port)
- `+Y` = Up, `-Y` = Down
- `+Z` = Forward (Bow), `-Z` = Backward (Stern)

Construct hierarchy:
- `construct_index = 0` is the main hull (`Main Hull`).
- `construct_index >= 1` are sub-constructs (turrets, spinblocks, pistons, etc.) ordered by pre-order DFS.
- Block `local_position` values and CAD edits (`apply_cad_ops`) always operate in the target construct's local coordinate space.
- `query_region` defaults to `space="world"`; pass `space="local"` with an explicit `construct_index` to query sub-construct coordinates directly.

2D slice (`query_slice` / `render_slice_png`) `u/v` orientation (rows ordered `max_v` down to `min_v`):
- `axis = "y"` (Top-Down deck plan at `Y = coord`): `u = X` (`-X` Port left -> `+X` Stbd right), `v = Z` (`+Z` Bow top -> `-Z` Stern bottom).
- `axis = "x"` (Side elevation at `X = coord`): `u = Z` (`-Z` Stern left -> `+Z` Bow right), `v = Y` (`+Y` Up top -> `-Y` Down bottom).
- `axis = "z"` (Bow cross-section at `Z = coord`): `u = X` (`-X` Port left -> `+X` Stbd right), `v = Y` (`+Y` Up top -> `-Y` Down bottom).

`render_views_png` orientation & modes note:
- `top` / `bottom`: looks from `+Y` down (`+X Stbd` right, `+Z Bow` up) or `-Y` up.
- `side` / `left`: looks from `+X Stbd` toward `-X Port` (`+Z Bow` right, `+Y Up` up) or `-X Port` toward `+X Stbd`.
- `front` / `back`: `front` looks from `+Z Bow` toward `-Z Stern` (`-X Port` right, `+X Stbd` left, `+Y Up` up; horizontally mirrored compared to `query_slice(axis="z")`). `back` looks from `-Z Stern` toward `+Z Bow`. Always check the canvas axis labels.
- `iso` / `iso_all`: 3/4 vantage via `iso_corner` (`bow_stbd`, `bow_port`, `stern_stbd`, `stern_port`), or all 4 corners in a 2x2 grid (`iso_all`).
- `render_mode`: `"auto"` (defaults to `"mesh"` when `.obj` meshes resolve on disk, falling back to `"voxel"`), `"mesh"`, or `"voxel"`. Pass `min_pos` and `max_pos` together to crop close-ups on `render_views_png` or `render_slice_png`.

## 2. Recommended End-to-End Workflow

1. **Discover & load:** `list_blueprints(query=..., limit=...)` or `list_prefabs(kind=..., query=..., limit=...)` -> `load_blueprint(path=... | prefab_id=...)`.
   - Read `constructs[].subsystems` first to identify turrets, APS/CRAM/missile/laser weapons, AI, engines, and propulsion instead of guessing by block count.
   - `load_blueprint` and `open_workspace` accept read-only game/mod prefab paths (`DefaultPrefabs`, `Prefab Blocks`) or an in-session `prefab_id`, and return `source_kind` (`constructable`, `prefab`, `subobject`, `default_prefab`, `mod_prefab`).
2. **Visual & spatial verification:**
   - Render overview sheets via `render_views_png(blueprint_id=..., views="4view", overlay="paint"|"armour"|"category")`.
   - Inspect interiors via `render_slice_png` and `query_slice` (ASCII grid + legend), and query exact block indices/GUIDs/positions via `query_region`.
   - Inspect single-block metadata, strings, and optional binary framing via `inspect_block`.
   - Run baseline `diff_blueprints` / `lint_blueprint` as needed; pass returned `diff_id` / `lint_id` into `query_slice`, `render_slice_png`, or `render_views_png`.
3. **Edit in workspace:** `open_workspace(path=... | blueprint_id=... | prefab_id=... | blank=true)` -> `apply_cad_ops(workspace_id=..., op={...})` or `ops=[...]`.
   - Use `search_catalog_palette` to look up valid block GUIDs, materials, extents, and refit targets.
4. **Verify edits:** Query/render directly against `workspace_id`, and run `export_blueprint(workspace_id=..., mode="diff")` and `export_blueprint(workspace_id=..., mode="lint")`.
5. **Persist safely:** `export_blueprint(workspace_id=..., mode="save_copy", filename="...", target_dir=...)`, or extract a region/sub-construct via `create_prefab(...)`.

## 2.6 Prefabs & Subobjects (`list_prefabs`, `create_prefab`, `prefab_id`)

- **`list_prefabs(kind=..., query=..., limit=...)`:** Lists discovered `.blueprint` files across `PrefabsVersion2` (`kind="prefab"`), `SubObjectsVersion2` (`kind="subobject"`), read-only Steam `DefaultPrefabs` (`kind="default_prefab"`), read-only game/mod `Prefab Blocks` (`kind="mod_prefab"`), and in-memory session entries (`kind="session"`).
- **`create_prefab(...)`:** Extracts a 3D region (`mode="region"`, `min_pos`, `max_pos`, `boundary_mode="anchor"|"contained"`, `include_child_subconstructs=true|false`) or an existing sub-construct (`mode="subconstruct"`, `construct_index >= 1`) from exactly one source (`workspace_id`, `blueprint_id`, or `path`).
  - `color_mode`: `"preserve_bci"` (default, keeps `BCI` paint slot indices with `COL: null`) or `"reset_slot_0"`.
  - `save_target`: `"session"` (default; stores in-memory and returns `prefab_id` usable with `load_blueprint` and `open_workspace`), `"prefabs"` (writes to `Player Profiles/<profile>/PrefabsVersion2`), or `"subobjects"` (writes to `Player Profiles/<profile>/SubObjectsVersion2`). Disk targets use `O_EXCL` atomic non-overwriting writes (`409` on collision) and reject paths outside configured `blueprint_dirs` (`403`).
- **`prefab_id` selector:** Pass `prefab_id` (exclusively, without `path`/`blueprint_id`/`blank`) to `load_blueprint` or `open_workspace` to inspect or edit an in-session prefab. Workspace responses (`open_workspace`, `apply_cad_ops`, `place_prefab`, `undo_redo_workspace`) include `source_kind`.
- **`place_prefab(...)`:** Atomically stamps root blocks (`mode="stamp_blocks"`) or attaches a sub-construct subtree (`mode="attach_subconstruct"`, or `mode="auto"` to follow `recommended_place_mode`) into `workspace_id` from an exclusive `prefab_id` or read-allowed `path` (`403` outside blueprint/prefab roots, `413` above 64 MB). Supports `construct_index`, `position` `[x,y,z]`, `yaw` (`0..3`) or `rotation_index` (`0..23`), `mirror_x`, `collision_mode` (`"error"|"skip"|"overwrite"`), and `preserve_block_data` (`true` by default) in one undoable step.

## 2.7 Beam Consolidation & Symmetry Tools (`optimize_beams`, `audit_symmetry`, `mirror_sync`)

- **`optimize_beams(...)`:** Plans greedy longest-run-first consolidation of 1m structural blocks into 2m/3m/4m beams on an exclusive `blueprint_id` or `workspace_id` (optional `construct_index`, `region` `{min_pos, max_pos}`, `preserve_paint=true`). Passing `apply=true` (valid only with `workspace_id`) applies deletions and beam placements atomically in a single undoable step while skipping blocks carrying `BlockData` or sub-construct mounts.
- **`audit_symmetry(...)`:** Audits bilateral X-plane symmetry across `plane_x` (integer or `.5` half-integer) on an exclusive `blueprint_id` or `workspace_id`, reporting `symmetry_pct`, `counts_by_status`, and capped findings (plus optional `generate_sync_plan=true` summary with `source_side="positive"|"negative"` and `include_color`).
- **`mirror_sync(...)`:** Applies a deterministic collision-free X-plane mirror sync from `source_side` (`"positive"|"negative"`) onto the opposite side of `workspace_id` in one atomic undoable step (no-op when already symmetric; surfaces `BlockData` warnings when affected blocks carry binary `BlockData`).

## 2.5 Geometry Orientation & Mesh Rendering Checks

Inspect a shape with `inspect_block_geometry(guid="<block-guid>", rotation_index=0)` to see face coverage and slope normals.
Then use `find_block_rotation(guid="<block-guid>", full_faces=["-Y","-Z"], slope_facing="+Y+Z")` before placing slope,
corner, or transition blocks (automatically suggests a chiral mirror twin GUID when needed). After placement, verify with
`render_views_png(views="iso_all", render_mode="mesh", min_pos=[0,0,0], max_pos=[2,2,2])`; use `render_slice_png` with
`render_mode="mesh"` for a cross-section cutaway. `SLOPE_REVERSED_EXTERIOR` flags exterior slopes pointing into full
neighboring armor and includes `suggested_blr` (and `suggested_guid` when a chiral twin is needed).

## 3. All 10 `apply_cad_ops` Operations (Exact Schemas)

Call `apply_cad_ops` with `workspace_id` and exactly one of `op` (object) or `ops` (array, 1..`50` ops per call).
Shared limits & types (`backend/ftd_cad/editor.py`):
- `MAX_OPS_BLOCKS_PER_CALL = 20000` (per-op placement/copy/move/mirror cap).
- `MAX_BATCH_OPS = 50` (max operations in `ops`).
- `MAX_NAME_LENGTH = 128` (workspace name, no control chars).
- `construct_index`: integer `>= 0` (default `0`; ignored by `rename`).
- `position`, `min_pos`, `max_pos`, `offset`: 3-element integer array `[x, y, z]`. `min_pos`/`max_pos` are normalized component-wise and inclusive.
- `rotation_index`: integer `0..23` (default `0`).
- `color_index`: integer `0..31` (default `0`).
- `mirror`: optional object or `null`: `{"enabled": false, "axis": "x", "plane": 0.0}`. `axis` is `"x"|"y"|"z"`; `plane` must be an integer or `.5` half-integer.
- Every op returns `type`, `label`, `placed`, `deleted`, `changed`, `skipped` (plus `copied_with_block_data` / `moved_with_block_data` and optional `warning` on copy/move).

### `place_blocks`
Place one or more explicit blocks. Optional `overwrite` (default `false`), `mirror` (default disabled).
```json
{
  "type": "place_blocks",
  "construct_index": 0,
  "overwrite": false,
  "mirror": {"enabled": false, "axis": "x", "plane": 0.0},
  "blocks": [
    {"guid": "<block-guid>", "position": [0, 1, 1], "rotation_index": 0, "color_index": 0}
  ]
}
```

### `delete_blocks`
Delete specific blocks by slot index. Optional `mirror` (deletes mirror counterpart if found).
```json
{
  "type": "delete_blocks",
  "construct_index": 0,
  "block_indices": [0],
  "mirror": {"enabled": false, "axis": "x", "plane": 0.0}
}
```

### `delete_region`
Delete all blocks intersecting `[min_pos, max_pos]`. Optional `mirror` (also deletes mirrored box).
```json
{
  "type": "delete_region",
  "construct_index": 0,
  "min_pos": [-1, 0, -1],
  "max_pos": [1, 1, 1],
  "mirror": {"enabled": false, "axis": "x", "plane": 0.0}
}
```

### `fill_box`
Tile a single block GUID across `[min_pos, max_pos]` (auto-stepping by rotated multi-voxel extents).
Optional `rotation_index` (`0`), `color_index` (`0`), `overwrite` (`false`), `hollow` (`false`), `mirror` (disabled).
```json
{
  "type": "fill_box",
  "construct_index": 0,
  "min_pos": [-1, 0, -1],
  "max_pos": [1, 1, 1],
  "guid": "<block-guid>",
  "rotation_index": 0,
  "color_index": 0,
  "overwrite": false,
  "hollow": false,
  "mirror": {"enabled": false, "axis": "x", "plane": 0.0}
}
```

### `refit_material`
Convert blocks matching `from_material` to equivalent shapes in `to_material` (via catalog refit table).
Optional `min_pos` and `max_pos` (provide both or neither; omit to refit whole construct).
```json
{
  "type": "refit_material",
  "construct_index": 0,
  "from_material": "Metal",
  "to_material": "Heavy Armour",
  "min_pos": [-2, 0, -2],
  "max_pos": [2, 2, 2]
}
```

### `paint_region`
Set `color_index` (`0..31`, default `0`) on blocks selected by `block_indices` and/or `min_pos`+`max_pos` (at least one selector required). Optional `mirror` (disabled).
```json
{
  "type": "paint_region",
  "construct_index": 0,
  "color_index": 1,
  "min_pos": [-1, 0, -1],
  "max_pos": [1, 0, 1],
  "mirror": {"enabled": false, "axis": "x", "plane": 0.0}
}
```

### `copy_paste_region`
Duplicate all blocks intersecting `[min_pos, max_pos]` translated by `offset`.
Optional `overwrite` (`false`). Returns `copied_with_block_data` and a `warning` when `> 0`.
Do NOT use `copy_paste_region` + `delete_region` to relocate blocks; use `move_region`.
```json
{
  "type": "copy_paste_region",
  "construct_index": 0,
  "min_pos": [0, 0, 0],
  "max_pos": [1, 0, 1],
  "offset": [3, 0, 0],
  "overwrite": false
}
```

### `move_region`
Atomically relocate all blocks intersecting `[min_pos, max_pos]` by `offset` (supports overlapping source/destination regions).
Preserves `orig_index`, binary `BlockData`, `BlockStringData`, `BP1`/`BP2`, and block states in-place.
Optional `overwrite` (`false`), `include_decorations` (`true`).
With `overwrite=false`, any collision with non-moving external blocks aborts atomically before mutation.
Returns `moved_with_block_data` and a `warning` when `> 0`.
```json
{
  "type": "move_region",
  "construct_index": 0,
  "min_pos": [0, 0, 0],
  "max_pos": [1, 0, 1],
  "offset": [1, 0, 0],
  "overwrite": false,
  "include_decorations": true
}
```

### `mirror_region`
Mirror blocks intersecting `[min_pos, max_pos]` across `axis` (`"x"|"y"|"z"`, default `"x"`) at `plane` (integer or `.5`, default `0.0`).
Applies catalog chiral replacement GUIDs and exact `BLR` reflection math. Optional `overwrite` (`false`).
```json
{
  "type": "mirror_region",
  "construct_index": 0,
  "min_pos": [1, 0, 0],
  "max_pos": [2, 1, 2],
  "axis": "x",
  "plane": 0.0,
  "overwrite": false
}
```

### `rename`
Rename the workspace blueprint (does not take `construct_index`).
```json
{
  "type": "rename",
  "name": "Refitted Hull"
}
```

## 4. Verified `BLR` Rotation Indices (`0..23`)

Exact rotated local basis vectors `(R @ +X, R @ +Y, R @ +Z)` verified against `backend/ftd_cad/rotations.py` (`BLR_MATRICES`). Every matrix is proper orthogonal (`det = +1`).

| BLR | Right (`+X`) | Up (`+Y`) | Forward (`+Z`) | Group |
| ---: | --- | --- | --- | --- |
| 0 | `(1, 0, 0)` | `(0, 1, 0)` | `(0, 0, 1)` | Upright, Fwd `+Z` (Bow) |
| 1 | `(0, 0, -1)` | `(0, 1, 0)` | `(1, 0, 0)` | Upright, Fwd `+X` (Stbd) |
| 2 | `(-1, 0, 0)` | `(0, 1, 0)` | `(0, 0, -1)` | Upright, Fwd `-Z` (Stern) |
| 3 | `(0, 0, 1)` | `(0, 1, 0)` | `(-1, 0, 0)` | Upright, Fwd `-X` (Port) |
| 4 | `(1, 0, 0)` | `(0, 0, 1)` | `(0, -1, 0)` | Fwd `-Y` (Down), Up `+Z` |
| 5 | `(0, 0, -1)` | `(1, 0, 0)` | `(0, -1, 0)` | Fwd `-Y` (Down), Up `+X` |
| 6 | `(-1, 0, 0)` | `(0, 0, -1)` | `(0, -1, 0)` | Fwd `-Y` (Down), Up `-Z` |
| 7 | `(0, 0, 1)` | `(-1, 0, 0)` | `(0, -1, 0)` | Fwd `-Y` (Down), Up `-X` |
| 8 | `(-1, 0, 0)` | `(0, 0, 1)` | `(0, 1, 0)` | Fwd `+Y` (Up), Up `+Z` |
| 9 | `(0, 0, 1)` | `(1, 0, 0)` | `(0, 1, 0)` | Fwd `+Y` (Up), Up `+X` |
| 10 | `(1, 0, 0)` | `(0, 0, -1)` | `(0, 1, 0)` | Fwd `+Y` (Up), Up `-Z` |
| 11 | `(0, 0, -1)` | `(-1, 0, 0)` | `(0, 1, 0)` | Fwd `+Y` (Up), Up `-X` |
| 12 | `(-1, 0, 0)` | `(0, -1, 0)` | `(0, 0, 1)` | Inverted (`-Y`), Fwd `+Z` |
| 13 | `(0, 0, 1)` | `(0, -1, 0)` | `(1, 0, 0)` | Inverted (`-Y`), Fwd `+X` |
| 14 | `(1, 0, 0)` | `(0, -1, 0)` | `(0, 0, -1)` | Inverted (`-Y`), Fwd `-Z` |
| 15 | `(0, 0, -1)` | `(0, -1, 0)` | `(-1, 0, 0)` | Inverted (`-Y`), Fwd `-X` |
| 16 | `(0, -1, 0)` | `(1, 0, 0)` | `(0, 0, 1)` | Rolled Up `+X`, Fwd `+Z` |
| 17 | `(0, 1, 0)` | `(1, 0, 0)` | `(0, 0, -1)` | Rolled Up `+X`, Fwd `-Z` |
| 18 | `(0, 1, 0)` | `(-1, 0, 0)` | `(0, 0, 1)` | Rolled Up `-X`, Fwd `+Z` |
| 19 | `(0, -1, 0)` | `(-1, 0, 0)` | `(0, 0, -1)` | Rolled Up `-X`, Fwd `-Z` |
| 20 | `(0, 1, 0)` | `(0, 0, 1)` | `(1, 0, 0)` | Rolled Up `+Z`, Fwd `+X` |
| 21 | `(0, -1, 0)` | `(0, 0, 1)` | `(-1, 0, 0)` | Rolled Up `+Z`, Fwd `-X` |
| 22 | `(0, -1, 0)` | `(0, 0, -1)` | `(1, 0, 0)` | Rolled Up `-Z`, Fwd `+X` |
| 23 | `(0, 1, 0)` | `(0, 0, -1)` | `(-1, 0, 0)` | Rolled Up `-Z`, Fwd `-X` |

## 5. `BlockData`, `inspect_block`, & Subsystems Guide

### Construct Subsystems
`load_blueprint` populates `constructs[i].subsystems` with:
- `counts`: catalog-derived bucket counts (non-zero keys only), including `aps_autoloaders`, `aps_clips`, `aps_ammo_intakes`, `aps_barrels`, `aps_coolers_recoil`, `ammo_controllers`, `cram_parts`, `missile_parts`, `plasma_parts`, `particle_cannon_parts`, `laser_parts`, `turrets`, `spinblocks_pistons`, `ai_mainframes`, `ai_cards_connectors`, `sensors_detection`, `shields_defenses`, `engines_generators`, `propulsion`.
- `top_components`: up to 12 most frequent non-structural, non-decoration components (`display_name`, `class_name`, `count`).

### Detecting & Inspecting `BlockData`
- `query_region` returns `has_block_data` (bool) for every returned block.
- `inspect_block` accepts `construct_index`, `block_index`, and either `blueprint_id` or `workspace_id`. It returns catalog metadata, `string_data`, `has_block_data`, `block_data_bytes`, and `block_data_tlv`.
- When `include_block_data_tlv=true` and binary `BlockData` is present:
  - Valid framing returns `format: "ftd_tlv_v1"` with `total_bytes`, `len_a`, `len_b`, `section_count`, `truncated`, and `sections[]` (`tag_id`, `reserved`, `fields[]` containing `field_id`, `length`, `hex`, optional `int32_le`/`float32_le`, `int64_le`/`float64_le`, `vec3_i32`/`vec3_f32` for finite values, and optional `ascii_preview` up to 120 chars). Default output caps: `max_sections=64`, `max_fields_per_section=128`, `max_total_payload_bytes=8192`.
  - Unknown or malformed framing never raises; it returns `format: "raw_hex_fallback"` with `total_bytes`, `raw_hex` (up to 1024 bytes), `truncated`, and `note`.
  - No unverified semantic field names are guessed.

### Local Coordinate Caveat on Move/Copy
`move_region` and `copy_paste_region` preserve binary `BlockData` bytes verbatim. Some blocks (e.g. `AdvCannonAmmoIntake` linking to `AdvAmmoController`) may embed construct-local coordinates inside binary `BlockData`; those references are **not** rewritten automatically and may require re-linking in-game. Always inspect `moved_with_block_data` / `copied_with_block_data` and the returned `warning` string.

## 6. Safety, Limits, & Error Recovery

- **Undo / Redo:** `undo_redo_workspace(workspace_id=..., action="undo"|"redo", steps=1..20)`. Workspace undo stack depth is `MAX_UNDO_DEPTH = 50`.
- **Atomic collision checks:** `move_region` validates all destination voxels before mutating any slot. With `overwrite=false`, collisions abort cleanly with no partial edit.
- **Batch failure note:** `apply_cad_ops` validates op count (`<= 50`) and JSON shapes upfront, then executes `ops` sequentially. If op `i > 0` fails mid-batch, the error reports `i` applied op(s); undo `i` steps with `undo_redo_workspace` to roll back.
- **Security invariants (HTTP/MCP parity):**
  - `403`: any read/export path outside configured `blueprint_dirs`.
  - `409`: `export_blueprint(mode="save_copy")` refuses to overwrite an existing file (atomic non-overwriting write).
  - `413`: blueprint read/export exceeds `64 MB` (`MAX_BLUEPRINT_BYTES`).
  - `400`: path traversal (`..`, separators), invalid/control-char filenames, or invalid op/spatial parameters.
  - `404`: unknown `blueprint_id`, `workspace_id`, `diff_id`, `lint_id`, or `block_index`.
  - `-32002`: MCP `resources/read` requested an unknown resource URI.
- **Spatial & render bounds:**
  - `query_region`: `MAX_REGION_SPAN = 200` per axis, `MAX_REGION_VOLUME = 125000`, `limit` `1..2000` (default `500`).
  - `query_slice`: `MAX_SLICE_GRID_DIM = 256` (pass `min_u..max_u`, `min_v..max_v` crop window for megaships).
  - `render_slice_png` / `render_views_png`: `width`/`height` in `128..2048`.
- **Protocol framing:** JSON-RPC 2.0 newline-delimited stdio (`MAX_MCP_MESSAGE_BYTES = 16 MB`). Finite numbers only (`NaN`/`Infinity` rejected).
"""

MAX_MCP_MESSAGE_BYTES = 16 * 1024 * 1024  # 16 MB per JSON-RPC frame
MAX_LIST_BLUEPRINTS_LIMIT = 500
MAX_PALETTE_LIMIT = 500
MAX_BATCH_OPS = 50
MAX_UNDO_REDO_STEPS = 20
MIN_IMAGE_DIM = 128
MAX_IMAGE_DIM = 2048


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Non-standard JSON constant not allowed: {token}")


def _json_dumps_compact(data: Any) -> str:
    return json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean.")
    return value


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer, not boolean.")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        parsed = int(value)
    else:
        raise ValueError(f"{name} must be an integer.")
    if min_value is not None and parsed < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {parsed}).")
    if max_value is not None and parsed > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {parsed}).")
    return parsed


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number, not boolean.")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite number.") from exc
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be finite.")
    return parsed


def _require_str(value: Any, name: str, *, non_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string.")
    if non_empty and not value.strip():
        raise ValueError(f"{name} must not be empty.")
    return value


def _require_optional_str(args: dict[str, Any], name: str, *, non_empty: bool = False) -> str | None:
    value = args.get(name)
    if value is None:
        return None
    return _require_str(value, name, non_empty=non_empty)


def _require_optional_int(
    args: dict[str, Any],
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int | None:
    value = args.get(name)
    if value is None:
        return None
    return _require_int(value, name, min_value=min_value, max_value=max_value)


def _require_int_vec3(value: Any, name: str) -> tuple[int, int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must be a 3-element integer array [x, y, z].")
    return (
        _require_int(value[0], f"{name}[0]"),
        _require_int(value[1], f"{name}[1]"),
        _require_int(value[2], f"{name}[2]"),
    )


def _parse_lint_options(args: dict[str, Any]) -> LintOptions:
    include_surrounding_armor = _require_bool(
        args.get("include_surrounding_armor", True),
        "include_surrounding_armor",
    )
    raw_targets = args.get("armor_targets", ["heart", "volatile"])
    if not isinstance(raw_targets, list) or not all(isinstance(t, str) for t in raw_targets):
        raise ValueError("armor_targets must be an array of strings.")
    enable_armor_rules = _require_bool(args.get("enable_armor_rules", True), "enable_armor_rules")
    enable_volatility_rules = _require_bool(
        args.get("enable_volatility_rules", True),
        "enable_volatility_rules",
    )
    enable_structural_rules = _require_bool(
        args.get("enable_structural_rules", True),
        "enable_structural_rules",
    )
    min_armor_m = _require_int(args.get("min_armor_m", 2), "min_armor_m")
    min_armor_ac = _require_finite_float(args.get("min_armor_ac", 30.0), "min_armor_ac")
    min_chokepoint_blocks = _require_int(
        args.get("min_chokepoint_blocks", 25),
        "min_chokepoint_blocks",
    )
    min_chokepoint_pct = _require_finite_float(
        args.get("min_chokepoint_pct", 5.0),
        "min_chokepoint_pct",
    )
    return LintOptions(
        include_surrounding_armor=include_surrounding_armor,
        armor_targets=tuple(raw_targets),
        enable_armor_rules=enable_armor_rules,
        enable_volatility_rules=enable_volatility_rules,
        enable_structural_rules=enable_structural_rules,
        enable_geometry_rules=_require_bool(args.get("enable_geometry_rules", True), "enable_geometry_rules"),
        min_armor_m=min_armor_m,
        min_armor_ac=min_armor_ac,
        min_chokepoint_blocks=min_chokepoint_blocks,
        min_chokepoint_pct=min_chokepoint_pct,
    )


def _lint_options_schema_props() -> dict[str, Any]:
    return {
        "include_surrounding_armor": {
            "type": "boolean",
            "default": True,
            "description": "Include surrounding hull/sub-construct armor when casting armor rays.",
        },
        "armor_targets": {
            "type": "array",
            "items": {"type": "string", "enum": ["heart", "volatile", "weapons", "engines"]},
            "default": ["heart", "volatile"],
            "description": "Component role groups audited for armor thickness and AC.",
        },
        "enable_armor_rules": {"type": "boolean", "default": True},
        "enable_volatility_rules": {"type": "boolean", "default": True},
        "enable_structural_rules": {"type": "boolean", "default": True},
        "enable_geometry_rules": {"type": "boolean", "default": True},
        "min_armor_m": {"type": "integer", "default": 2, "minimum": 1, "maximum": 10},
        "min_armor_ac": {"type": "number", "default": 30.0, "minimum": 1.0, "maximum": 100.0},
        "min_chokepoint_blocks": {"type": "integer", "default": 25, "minimum": 2, "maximum": 10000},
        "min_chokepoint_pct": {"type": "number", "default": 5.0, "minimum": 0.1, "maximum": 50.0},
    }


def _compact_workspace_payload(
    resp: dict[str, Any],
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ensure compact workspace response exposes top-level summary/blueprint_id without instance arrays."""
    out = dict(resp)
    scene = out.get("scene")
    if isinstance(scene, dict):
        out["blueprint_id"] = scene.get("blueprint_id")
        if out.get("summary") is None and "summary" in scene:
            out["summary"] = scene["summary"]
    if extra:
        out.update(extra)
    return out


def _parse_optional_region(raw: Any) -> dict[str, list[int]] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("region must be an object with min_pos and max_pos.")
    unknown = sorted(k for k in raw if k not in ("min_pos", "max_pos"))
    if unknown:
        raise ValueError(f"Unknown key(s) in region: {', '.join(unknown)}")
    if "min_pos" not in raw or "max_pos" not in raw:
        raise ValueError("region requires both min_pos and max_pos.")
    min_pos = _require_int_vec3(raw.get("min_pos"), "region.min_pos")
    max_pos = _require_int_vec3(raw.get("max_pos"), "region.max_pos")
    return {"min_pos": list(min_pos), "max_pos": list(max_pos)}


def _compact_beam_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        k: v
        for k, v in plan.items()
        if k not in ("ops", "placements", "delete_slot_indices")
    }


def _compact_sync_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in plan.items() if k != "ops"}


def _region_schema_prop() -> dict[str, Any]:
    return {
        "type": ["object", "null"],
        "default": None,
        "properties": {
            "min_pos": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 3,
                "maxItems": 3,
            },
            "max_pos": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 3,
                "maxItems": 3,
            },
        },
        "required": ["min_pos", "max_pos"],
        "additionalProperties": False,
        "description": "Optional construct-local inclusive bounding box {min_pos: [x,y,z], max_pos: [x,y,z]}.",
    }


def _tool_definitions() -> list[dict[str, Any]]:
    """Return full MCP JSON Schema definitions for all 22 Tier 5 tools."""
    lint_props = _lint_options_schema_props()
    return [
        {
            "name": "list_blueprints",
            "description": (
                "List discovered .blueprint files inside configured blueprint_dirs, "
                "optionally filtered by a case-insensitive substring query."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "default": "",
                        "description": "Optional case-insensitive substring filter on name, folder, or path.",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 50,
                        "minimum": 1,
                        "maximum": MAX_LIST_BLUEPRINTS_LIMIT,
                        "description": "Maximum number of blueprint entries to return (default 50, max 500).",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "load_blueprint",
            "description": (
                "Load and cache a .blueprint/.json file or an in-session prefab inside configured blueprint "
                "or read-only prefab directories, returning compact summary, bounds, constructs, "
                "blueprint_id, and source_kind without instance arrays."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute path to a .blueprint or .json file (exclusive with prefab_id).",
                    },
                    "prefab_id": {
                        "type": "string",
                        "description": "In-session prefab ID returned by create_prefab (exclusive with path).",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "search_catalog_palette",
            "description": (
                "Search the From The Depths item catalog for block GUIDs, materials, "
                "armour classes, extents, and supported refit materials."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "q": {"type": "string", "default": "", "description": "Case-insensitive search text."},
                    "category": {"type": "string", "default": "", "description": "Exact catalog category key filter."},
                    "material": {"type": "string", "default": "", "description": "Case-insensitive material group filter."},
                    "limit": {
                        "type": "integer",
                        "default": 50,
                        "minimum": 1,
                        "maximum": MAX_PALETTE_LIMIT,
                        "description": "Maximum palette items to return (default 50, max 500).",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "query_region",
            "description": (
                "Query blocks inside a bounded 3D axis-aligned voxel box on a loaded blueprint or active workspace."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "blueprint_id": {"type": "string", "description": "Loaded blueprint ID (exclusive with workspace_id)."},
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID (exclusive with blueprint_id)."},
                    "min_pos": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "Minimum corner [x, y, z] in integer voxel coordinates.",
                    },
                    "max_pos": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "Maximum corner [x, y, z] in integer voxel coordinates.",
                    },
                    "construct_index": {
                        "type": ["integer", "null"],
                        "minimum": 0,
                        "default": None,
                        "description": "Optional construct index filter (required when space='local').",
                    },
                    "space": {
                        "type": "string",
                        "enum": ["world", "local"],
                        "default": "world",
                    },
                    "category": {"type": "string", "default": ""},
                    "material": {"type": "string", "default": ""},
                    "role": {"type": "string", "default": ""},
                    "include_decorations": {"type": "boolean", "default": True},
                    "limit": {"type": "integer", "default": 500, "minimum": 1, "maximum": 2000},
                },
                "required": ["min_pos", "max_pos"],
                "additionalProperties": False,
            },
        },
        {
            "name": "query_slice",
            "description": (
                "Extract a compact 2D cross-section ASCII grid and legend at a constant X, Y, or Z plane "
                "on a loaded blueprint or active workspace, with optional cached diff or lint overlays."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "blueprint_id": {"type": "string", "description": "Loaded blueprint ID (exclusive with workspace_id)."},
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID (exclusive with blueprint_id)."},
                    "axis": {"type": "string", "enum": ["x", "y", "z"], "default": "y"},
                    "coord": {"type": "integer", "default": 0},
                    "construct_index": {"type": ["integer", "null"], "default": None},
                    "min_u": {"type": ["integer", "null"], "default": None},
                    "max_u": {"type": ["integer", "null"], "default": None},
                    "min_v": {"type": ["integer", "null"], "default": None},
                    "max_v": {"type": ["integer", "null"], "default": None},
                    "legend_mode": {
                        "type": "string",
                        "enum": ["material", "armour", "category", "role", "diff", "lint"],
                        "default": "material",
                    },
                    "diff_id": {"type": ["string", "null"], "default": None},
                    "lint_id": {"type": ["string", "null"], "default": None},
                    "include_decorations": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "diff_blueprints",
            "description": (
                "Compute and cache a Tier 2 structural diff between two blueprints (by path or loaded blueprint_id), "
                "returning a compact summary and diff_id without per-instance float arrays."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "base_path": {"type": "string", "description": "Base blueprint path (exclusive with base_blueprint_id)."},
                    "base_blueprint_id": {"type": "string", "description": "Loaded base blueprint ID (exclusive with base_path)."},
                    "target_path": {"type": "string", "description": "Target blueprint path (exclusive with target_blueprint_id)."},
                    "target_blueprint_id": {"type": "string", "description": "Loaded target blueprint ID (exclusive with target_path)."},
                    "align_origin": {"type": "boolean", "default": True},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "lint_blueprint",
            "description": (
                "Run and cache the Tier 3 vulnerability linter on a blueprint (by path or loaded blueprint_id), "
                "returning compact summary, findings, and lint_id without per-instance float arrays."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Blueprint path (exclusive with blueprint_id)."},
                    "blueprint_id": {"type": "string", "description": "Loaded blueprint ID (exclusive with path)."},
                    **lint_props,
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "inspect_block_geometry",
            "description": "Inspect mesh-derived face coverage and slope normals for a catalog block.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "guid": {"type": "string", "minLength": 1},
                    "rotation_index": {"type": "integer", "minimum": 0, "maximum": 23, "default": 0},
                },
                "required": ["guid"],
                "additionalProperties": False,
            },
        },
        {
            "name": "find_block_rotation",
            "description": "Find a BLR and optional mirror twin matching face and slope constraints.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "guid": {"type": "string", "minLength": 1},
                    "full_faces": {"type": "array", "items": {"type": "string", "enum": ["+X", "-X", "+Y", "-Y", "+Z", "-Z"]}},
                    "open_faces": {"type": "array", "items": {"type": "string", "enum": ["+X", "-X", "+Y", "-Y", "+Z", "-Z"]}},
                    "partial_faces": {"type": "array", "items": {"type": "string", "enum": ["+X", "-X", "+Y", "-Y", "+Z", "-Z"]}},
                    "slope_facing": {"type": ["string", "array"]},
                    "long_axis": {"type": "string", "enum": ["x", "y", "z"]},
                    "attach_faces": {"type": "array", "items": {"type": "string", "enum": ["+X", "-X", "+Y", "-Y", "+Z", "-Z"]}},
                    "check_mirror_twin": {"type": "boolean", "default": True},
                },
                "required": ["guid"],
                "additionalProperties": False,
            },
        },
        {
            "name": "render_slice_png",
            "description": (
                "Render a headless labeled 2D cross-section PNG image of a loaded blueprint or active workspace, "
                "returning a native MCP image/png content block plus compact JSON metadata."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "blueprint_id": {"type": "string", "description": "Loaded blueprint ID (exclusive with workspace_id)."},
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID (exclusive with blueprint_id)."},
                    "axis": {"type": "string", "enum": ["x", "y", "z"], "default": "y"},
                    "coord": {"type": "integer", "default": 0},
                    "overlay": {
                        "type": "string",
                        "enum": ["paint", "armour", "category", "diff", "lint"],
                        "default": "paint",
                    },
                    "diff_id": {"type": ["string", "null"], "default": None},
                    "lint_id": {"type": ["string", "null"], "default": None},
                    "construct_index": {"type": ["integer", "null"], "default": None},
                    "width": {"type": "integer", "default": 960, "minimum": MIN_IMAGE_DIM, "maximum": MAX_IMAGE_DIM},
                    "height": {"type": "integer", "default": 720, "minimum": MIN_IMAGE_DIM, "maximum": MAX_IMAGE_DIM},
                    "show_grid": {"type": "boolean", "default": True},
                    "show_legend": {"type": "boolean", "default": True},
                    "include_decorations": {"type": "boolean", "default": True},
                    "render_mode": {"type": "string", "enum": ["auto", "mesh", "voxel"], "default": "auto"},
                    "min_pos": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "max_pos": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "render_views_png",
            "description": (
                "Render a headless 4-view engineering sheet or single orthographic/isometric PNG image "
                "of a loaded blueprint or active workspace, returning MCP image/png plus compact JSON metadata."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "blueprint_id": {"type": "string", "description": "Loaded blueprint ID (exclusive with workspace_id)."},
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID (exclusive with blueprint_id)."},
                    "views": {
                        "type": "string",
                        "enum": ["4view", "top", "bottom", "side", "left", "front", "back", "iso", "iso_all"],
                        "default": "4view",
                    },
                    "overlay": {
                        "type": "string",
                        "enum": ["paint", "armour", "category", "diff", "lint"],
                        "default": "paint",
                    },
                    "diff_id": {"type": ["string", "null"], "default": None},
                    "lint_id": {"type": ["string", "null"], "default": None},
                    "construct_index": {"type": ["integer", "null"], "default": None},
                    "width": {"type": "integer", "default": 1280, "minimum": MIN_IMAGE_DIM, "maximum": MAX_IMAGE_DIM},
                    "height": {"type": "integer", "default": 960, "minimum": MIN_IMAGE_DIM, "maximum": MAX_IMAGE_DIM},
                    "show_legend": {"type": "boolean", "default": True},
                    "include_decorations": {"type": "boolean", "default": True},
                    "render_mode": {"type": "string", "enum": ["auto", "mesh", "voxel"], "default": "auto"},
                    "iso_corner": {"type": "string", "enum": ["bow_stbd", "bow_port", "stern_stbd", "stern_port"], "default": "bow_stbd"},
                    "min_pos": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "max_pos": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "open_workspace",
            "description": (
                "Open an editable Tier 4 CAD workspace from a blueprint path, loaded blueprint_id, "
                "in-session prefab_id, or blank=true, returning a compact workspace summary "
                "with source_kind and without per-instance arrays."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Blueprint path (exclusive with blueprint_id, prefab_id, and blank)."},
                    "blueprint_id": {"type": "string", "description": "Loaded blueprint ID (exclusive with path, prefab_id, and blank)."},
                    "prefab_id": {"type": "string", "description": "In-session prefab ID (exclusive with path, blueprint_id, and blank)."},
                    "blank": {"type": "boolean", "default": False, "description": "Create a new empty workspace."},
                    "name": {"type": "string", "description": "Optional override name for the workspace."},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "inspect_block",
            "description": (
                "Inspect a single block by construct_index and block_index on a loaded blueprint or active workspace, "
                "including catalog metadata, string_data, has_block_data/block_data_bytes, and optional lossless "
                "ftd_tlv_v1 binary BlockData breakdown."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "blueprint_id": {"type": "string", "description": "Loaded blueprint ID (exclusive with workspace_id)."},
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID (exclusive with blueprint_id)."},
                    "construct_index": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Target construct index (0 = Main Hull, >= 1 = sub-construct).",
                    },
                    "block_index": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "Block slot index within the construct.",
                    },
                    "include_block_data_tlv": {
                        "type": "boolean",
                        "default": False,
                        "description": "When true and the block carries binary BlockData, include parsed ftd_tlv_v1 sections/fields (or raw_hex_fallback).",
                    },
                },
                "required": ["construct_index", "block_index"],
                "additionalProperties": False,
            },
        },
        {
            "name": "apply_cad_ops",
            "description": (
                "Apply a single Tier 4 CAD operation (op) or sequential batch (ops, max 50) on a workspace, "
                "returning compact revision, dirty flag, summary, and per-op results. "
                "Supported ops (10): place_blocks, delete_blocks, delete_region, fill_box, refit_material, "
                "paint_region, copy_paste_region, move_region, mirror_region, rename. "
                "Use move_region (NOT copy_paste_region + delete_region) to relocate blocks, especially across "
                "overlapping regions; move_region preserves binary BlockData, BlockStringData, BP1/BP2, and "
                "block states atomically."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID."},
                    "op": {
                        "type": "object",
                        "description": (
                            "Single Tier 4 CAD operation object (exclusive with ops). "
                            "op.type must be one of: place_blocks, delete_blocks, delete_region, fill_box, "
                            "refit_material, paint_region, copy_paste_region, move_region, mirror_region, rename."
                        ),
                    },
                    "ops": {
                        "type": "array",
                        "items": {"type": "object"},
                        "minItems": 1,
                        "maxItems": MAX_BATCH_OPS,
                        "description": (
                            f"Sequential list of Tier 4 CAD operations (max {MAX_BATCH_OPS}, exclusive with op). "
                            "Use move_region (not copy_paste_region + delete_region) to relocate blocks across overlapping regions."
                        ),
                    },
                },
                "required": ["workspace_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "undo_redo_workspace",
            "description": (
                "Undo or redo one or more operations (1..20 steps) on an active Tier 4 workspace."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID."},
                    "action": {"type": "string", "enum": ["undo", "redo"]},
                    "steps": {
                        "type": "integer",
                        "default": 1,
                        "minimum": 1,
                        "maximum": MAX_UNDO_REDO_STEPS,
                    },
                },
                "required": ["workspace_id", "action"],
                "additionalProperties": False,
            },
        },
        {
            "name": "export_blueprint",
            "description": (
                "Run a safe non-overwriting save_copy inside configured blueprint_dirs, or run a live "
                "diff or vulnerability lint against an active workspace before export."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID."},
                    "mode": {
                        "type": "string",
                        "enum": ["save_copy", "diff", "lint"],
                        "description": "Export/check mode: 'save_copy', 'diff', or 'lint'.",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Required for mode='save_copy'. Safe filename without path separators.",
                    },
                    "target_dir": {
                        "type": ["string", "null"],
                        "default": None,
                        "description": "Optional target directory inside blueprint_dirs for mode='save_copy'.",
                    },
                    "align_origin": {
                        "type": "boolean",
                        "default": False,
                        "description": "Used for mode='diff'.",
                    },
                    **lint_props,
                },
                "required": ["workspace_id", "mode"],
                "additionalProperties": False,
            },
        },
        {
            "name": "list_prefabs",
            "description": (
                "List discoverable prefab/subobject blueprint files (user PrefabsVersion2/SubObjectsVersion2, "
                "game DefaultPrefabs, mod Prefab Blocks) plus in-session prefab entries, optionally filtered "
                "by kind and a case-insensitive substring query."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["prefab", "subobject", "default_prefab", "mod_prefab", "session"],
                        "description": (
                            "Optional kind filter: a disk prefab kind, or 'session' for in-session entries."
                        ),
                    },
                    "query": {
                        "type": "string",
                        "default": "",
                        "description": (
                            "Optional case-insensitive substring filter on name, folder/source_kind, "
                            "profile, mod, path, or id."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "default": 50,
                        "minimum": 1,
                        "maximum": MAX_LIST_BLUEPRINTS_LIMIT,
                        "description": "Maximum number of combined entries to return (default 50, max 500).",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "create_prefab",
            "description": (
                "Extract a prefab/subobject (region box or sub-construct) from a workspace, loaded blueprint, "
                "or blueprint path, then save it to the in-session store or a writable Player Profiles "
                "PrefabsVersion2/SubObjectsVersion2 folder. Never writes into game or mod directories."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_id": {
                        "type": "string",
                        "description": "Active editor workspace ID (exclusive with blueprint_id and path).",
                    },
                    "blueprint_id": {
                        "type": "string",
                        "description": "Loaded blueprint ID (exclusive with workspace_id and path).",
                    },
                    "path": {
                        "type": "string",
                        "description": "Blueprint path (exclusive with workspace_id and blueprint_id).",
                    },
                    "name": {"type": "string", "description": "Prefab name to store."},
                    "mode": {
                        "type": "string",
                        "enum": ["region", "subconstruct"],
                        "default": "region",
                        "description": "'region' extracts a min_pos/max_pos box; 'subconstruct' extracts one sub-construct.",
                    },
                    "construct_index": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Sub-construct index for mode='subconstruct' (0 = main hull).",
                    },
                    "min_pos": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "Region minimum corner [x, y, z] (required for mode='region').",
                    },
                    "max_pos": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "Region maximum corner [x, y, z] (required for mode='region').",
                    },
                    "include_child_subconstructs": {
                        "type": "boolean",
                        "default": True,
                        "description": "Include child sub-constructs reachable from the extracted region.",
                    },
                    "color_mode": {
                        "type": "string",
                        "enum": ["preserve_bci", "reset_slot_0"],
                        "default": "preserve_bci",
                        "description": "Block color handling for the extracted prefab.",
                    },
                    "boundary_mode": {
                        "type": "string",
                        "enum": ["anchor", "contained"],
                        "default": "anchor",
                        "description": "Boundary handling for the extracted prefab.",
                    },
                    "save_target": {
                        "type": "string",
                        "enum": ["session", "prefabs", "subobjects"],
                        "default": "session",
                        "description": (
                            "'session' keeps the prefab in memory; 'prefabs'/'subobjects' write into a "
                            "writable Player Profiles folder (never game or mod directories)."
                        ),
                    },
                    "filename": {
                        "type": "string",
                        "description": "Optional safe filename for 'prefabs'/'subobjects' saves.",
                    },
                    "profile": {
                        "type": "string",
                        "description": "Optional Player Profile folder name for 'prefabs'/'subobjects' saves.",
                    },
                },
                "required": ["name"],
                "additionalProperties": False,
            },
        },
        {
            "name": "place_prefab",
            "description": (
                "Atomically stamp a prefab's blocks or attach a subobject subtree into an active workspace "
                "in a single undoable step. Accepts an in-session prefab_id or a read-allowed prefab/blueprint path."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID."},
                    "prefab_id": {
                        "type": "string",
                        "description": "In-session prefab ID (exclusive with path).",
                    },
                    "path": {
                        "type": "string",
                        "description": "Read-allowed prefab/blueprint path (exclusive with prefab_id).",
                    },
                    "construct_index": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Target construct index (0 = Main Hull, >= 1 = sub-construct).",
                    },
                    "position": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 3,
                        "maxItems": 3,
                        "default": [0, 0, 0],
                        "description": "Target construct-local integer anchor [x, y, z].",
                    },
                    "yaw": {
                        "type": ["integer", "null"],
                        "minimum": 0,
                        "maximum": 3,
                        "default": None,
                        "description": "Optional 90-degree Y-axis yaw steps (0..3).",
                    },
                    "rotation_index": {
                        "type": ["integer", "null"],
                        "minimum": 0,
                        "maximum": 23,
                        "default": None,
                        "description": "Optional full BLR rotation index (0..23).",
                    },
                    "mirror_x": {
                        "type": "boolean",
                        "default": False,
                        "description": "Mirror the prefab across its local X=0 plane before rotating.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["auto", "stamp_blocks", "attach_subconstruct"],
                        "default": "auto",
                        "description": "Placement mode: 'auto', 'stamp_blocks', or 'attach_subconstruct'.",
                    },
                    "collision_mode": {
                        "type": "string",
                        "enum": ["error", "skip", "overwrite"],
                        "default": "error",
                        "description": "Collision handling for stamped blocks: 'error', 'skip', or 'overwrite'.",
                    },
                    "preserve_block_data": {
                        "type": "boolean",
                        "default": True,
                        "description": "Preserve binary BlockData payloads on stamped blocks and attached SCs.",
                    },
                },
                "required": ["workspace_id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "optimize_beams",
            "description": (
                "Plan (and optionally apply on a workspace) greedy longest-run-first consolidation of 1m "
                "structural blocks into 2m/3m/4m beams while preserving paint and skipping BlockData/mount blocks."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "blueprint_id": {
                        "type": "string",
                        "description": "Loaded blueprint ID (exclusive with workspace_id; apply must be false).",
                    },
                    "workspace_id": {
                        "type": "string",
                        "description": "Active editor workspace ID (exclusive with blueprint_id).",
                    },
                    "construct_index": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Target construct index (default 0).",
                    },
                    "region": _region_schema_prop(),
                    "preserve_paint": {
                        "type": "boolean",
                        "default": True,
                        "description": "Only merge 1m blocks sharing the same paint color slot.",
                    },
                    "apply": {
                        "type": "boolean",
                        "default": False,
                        "description": "Apply the planned consolidation atomically on workspace_id (rejected on blueprint_id).",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "audit_symmetry",
            "description": (
                "Audit bilateral X-plane symmetry of a construct on a loaded blueprint or active workspace, "
                "optionally including a compact mirror-sync plan summary."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "blueprint_id": {
                        "type": "string",
                        "description": "Loaded blueprint ID (exclusive with workspace_id).",
                    },
                    "workspace_id": {
                        "type": "string",
                        "description": "Active editor workspace ID (exclusive with blueprint_id).",
                    },
                    "construct_index": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Target construct index (default 0).",
                    },
                    "plane_x": {
                        "type": "number",
                        "default": 0.0,
                        "description": "X mirror plane (integer or .5 half-integer).",
                    },
                    "region": _region_schema_prop(),
                    "check_color": {
                        "type": "boolean",
                        "default": False,
                        "description": "Flag matching counterpart blocks with different paint color slots.",
                    },
                    "include_decorations": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include decoration blocks in symmetry auditing.",
                    },
                    "generate_sync_plan": {
                        "type": "boolean",
                        "default": False,
                        "description": "When true, also return a compact mirror-sync plan summary.",
                    },
                    "source_side": {
                        "type": "string",
                        "enum": ["positive", "negative"],
                        "default": "positive",
                        "description": "Source side used when generate_sync_plan=true.",
                    },
                    "include_color": {
                        "type": "boolean",
                        "default": True,
                        "description": "Copy source paint color slots when generate_sync_plan=true.",
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "mirror_sync",
            "description": (
                "Atomically synchronize one side of a construct across an X mirror plane onto the opposite "
                "side in a single undoable step on an active workspace."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "workspace_id": {"type": "string", "description": "Active editor workspace ID."},
                    "construct_index": {
                        "type": "integer",
                        "minimum": 0,
                        "default": 0,
                        "description": "Target construct index (default 0).",
                    },
                    "plane_x": {
                        "type": "number",
                        "default": 0.0,
                        "description": "X mirror plane (integer or .5 half-integer).",
                    },
                    "source_side": {
                        "type": "string",
                        "enum": ["positive", "negative"],
                        "default": "positive",
                        "description": "Side of plane_x to mirror onto the opposite side.",
                    },
                    "region": _region_schema_prop(),
                    "include_color": {
                        "type": "boolean",
                        "default": True,
                        "description": "Copy source paint color slots to mirrored placements.",
                    },
                    "include_decorations": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include decoration blocks in mirror synchronization.",
                    },
                },
                "required": ["workspace_id"],
                "additionalProperties": False,
            },
        },
    ]


class FtdCadMcpServer:
    """In-process & stdio JSON-RPC 2.0 MCP server for FtD CAD Tier 5."""

    def __init__(
        self,
        settings: Settings | None = None,
        catalog: Catalog | None = None,
        *,
        state: AppState | None = None,
    ) -> None:
        if state is not None:
            self.state = state
        else:
            resolved_settings = settings or Settings.from_env()
            self.state = AppState(resolved_settings, catalog=catalog)
        self._tools: list[dict[str, Any]] = _tool_definitions()
        self._handlers: dict[str, Callable[[dict[str, Any]], list[dict[str, Any]]]] = {
            "list_blueprints": self._tool_list_blueprints,
            "list_prefabs": self._tool_list_prefabs,
            "load_blueprint": self._tool_load_blueprint,
            "search_catalog_palette": self._tool_search_catalog_palette,
            "query_region": self._tool_query_region,
            "query_slice": self._tool_query_slice,
            "inspect_block": self._tool_inspect_block,
            "diff_blueprints": self._tool_diff_blueprints,
            "lint_blueprint": self._tool_lint_blueprint,
            "render_slice_png": self._tool_render_slice_png,
            "render_views_png": self._tool_render_views_png,
            "inspect_block_geometry": self._tool_inspect_block_geometry,
            "find_block_rotation": self._tool_find_block_rotation,
            "open_workspace": self._tool_open_workspace,
            "create_prefab": self._tool_create_prefab,
            "place_prefab": self._tool_place_prefab,
            "optimize_beams": self._tool_optimize_beams,
            "audit_symmetry": self._tool_audit_symmetry,
            "mirror_sync": self._tool_mirror_sync,
            "apply_cad_ops": self._tool_apply_cad_ops,
            "undo_redo_workspace": self._tool_undo_redo_workspace,
            "export_blueprint": self._tool_export_blueprint,
        }

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 framing & dispatch
    # ------------------------------------------------------------------

    @staticmethod
    def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
        err_obj: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err_obj["data"] = data
        return {"jsonrpc": "2.0", "id": req_id, "error": err_obj}

    @staticmethod
    def _text_content(payload: Any) -> list[dict[str, Any]]:
        if isinstance(payload, str):
            text = payload
        else:
            text = _json_dumps_compact(payload)
        return [{"type": "text", "text": text}]

    def handle_message(self, message: dict[str, Any] | str | bytes) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 message (parsed dict or raw JSON text/bytes).

        Returns a JSON-RPC 2.0 response dict, or ``None`` for notifications.
        """
        if isinstance(message, (bytes, bytearray)):
            if len(message) > MAX_MCP_MESSAGE_BYTES:
                return self._err(None, JSONRPC_INVALID_REQUEST, f"JSON-RPC message exceeds {MAX_MCP_MESSAGE_BYTES} bytes.")
            try:
                raw_text = message.decode("utf-8")
            except UnicodeDecodeError as exc:
                return self._err(None, JSONRPC_PARSE_ERROR, f"Invalid UTF-8 input: {exc}")
            try:
                req = json.loads(raw_text, parse_constant=_reject_json_constant)
            except (json.JSONDecodeError, ValueError) as exc:
                return self._err(None, JSONRPC_PARSE_ERROR, f"Parse error: {exc}")
        elif isinstance(message, str):
            if len(message) > MAX_MCP_MESSAGE_BYTES:
                return self._err(None, JSONRPC_INVALID_REQUEST, f"JSON-RPC message exceeds {MAX_MCP_MESSAGE_BYTES} bytes.")
            try:
                req = json.loads(message, parse_constant=_reject_json_constant)
            except (json.JSONDecodeError, ValueError) as exc:
                return self._err(None, JSONRPC_PARSE_ERROR, f"Parse error: {exc}")
        elif isinstance(message, dict):
            req = message
        else:
            return self._err(None, JSONRPC_INVALID_REQUEST, "JSON-RPC message must be an object.")

        if not isinstance(req, dict):
            return self._err(None, JSONRPC_INVALID_REQUEST, "JSON-RPC request must be a JSON object.")

        has_id = "id" in req
        req_id = req.get("id")
        if has_id and (req_id is None or isinstance(req_id, bool) or not isinstance(req_id, (str, int))):
            return self._err(None, JSONRPC_INVALID_REQUEST, "JSON-RPC request id must be a string or integer (not null/bool).")

        if req.get("jsonrpc") != "2.0":
            return self._err(req_id if has_id else None, JSONRPC_INVALID_REQUEST, "jsonrpc must be '2.0'.")

        method = req.get("method")
        if not isinstance(method, str) or not method:
            return self._err(req_id if has_id else None, JSONRPC_INVALID_REQUEST, "method must be a non-empty string.")

        params = req.get("params")
        if params is None:
            params_dict: dict[str, Any] = {}
        elif isinstance(params, dict):
            params_dict = params
        else:
            if not has_id:
                return None
            return self._err(req_id, JSONRPC_INVALID_PARAMS, "params must be a JSON object.")

        # Notifications: no response when id is omitted.
        if not has_id:
            if method == "notifications/initialized" or method.startswith("notifications/"):
                logger.debug("Received notification: %s", method)
            else:
                logger.debug("Ignoring notification for method without id: %s", method)
            return None

        if method == "notifications/initialized" or method.startswith("notifications/"):
            return self._err(req_id, JSONRPC_INVALID_REQUEST, f"Notification method must not include an id: {method}")

        if method == "initialize":
            return self._ok(req_id, self._handle_initialize(params_dict))

        if method == "ping":
            return self._ok(req_id, {})

        if method == "tools/list":
            return self._ok(req_id, {"tools": self._tools})

        if method == "tools/call":
            return self._handle_tools_call(req_id, params_dict)

        if method == "resources/list":
            return self._ok(req_id, self._handle_resources_list())

        if method == "resources/read":
            return self._handle_resources_read(req_id, params_dict)

        return self._err(req_id, JSONRPC_METHOD_NOT_FOUND, f"Method not found: {method}")

    def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
            protocol_version = requested
        else:
            protocol_version = DEFAULT_PROTOCOL_VERSION
        return {
            "protocolVersion": protocol_version,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "serverInfo": {
                "name": "ftd-cad-mcp",
                "version": __version__,
            },
            "instructions": MCP_SERVER_INSTRUCTIONS,
        }

    def _handle_resources_list(self) -> dict[str, Any]:
        return {
            "resources": [
                {
                    "uri": AGENT_GUIDE_URI,
                    "name": AGENT_GUIDE_NAME,
                    "description": AGENT_GUIDE_DESCRIPTION,
                    "mimeType": "text/markdown",
                }
            ]
        }

    def _handle_resources_read(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri.strip():
            return self._err(req_id, JSONRPC_INVALID_PARAMS, "resources/read requires a non-empty string 'uri'.")
        if uri != AGENT_GUIDE_URI:
            return self._err(req_id, MCP_RESOURCE_NOT_FOUND, f"Resource not found: {uri}")
        return self._ok(
            req_id,
            {
                "contents": [
                    {
                        "uri": AGENT_GUIDE_URI,
                        "mimeType": "text/markdown",
                        "text": MCP_AGENT_GUIDE_MARKDOWN,
                    }
                ]
            },
        )

    def _handle_tools_call(self, req_id: Any, params: dict[str, Any]) -> dict[str, Any]:
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return self._err(req_id, JSONRPC_INVALID_PARAMS, "tools/call requires a non-empty string 'name'.")
        raw_args = params.get("arguments")
        if raw_args is None:
            args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            args = raw_args
        else:
            return self._err(req_id, JSONRPC_INVALID_PARAMS, "tools/call 'arguments' must be an object.")

        handler = self._handlers.get(tool_name)
        if handler is None:
            return self._err(req_id, JSONRPC_INVALID_PARAMS, f"Unknown tool: {tool_name}")

        tool_spec = next((t for t in self._tools if t.get("name") == tool_name), None)
        if tool_spec is not None:
            allowed_props = set((tool_spec.get("inputSchema") or {}).get("properties") or ())
            unknown_keys = sorted(k for k in args if k not in allowed_props)
            if unknown_keys:
                return self._ok(
                    req_id,
                    {
                        "content": self._text_content(
                            f"Error: Unknown argument(s) for {tool_name}: {', '.join(unknown_keys)}"
                        ),
                        "isError": True,
                    },
                )

        try:
            content = handler(args)
            return self._ok(req_id, {"content": content, "isError": False})
        except HTTPException as exc:
            return self._ok(
                req_id,
                {
                    "content": self._text_content(f"Error ({exc.status_code}): {exc.detail}"),
                    "isError": True,
                },
            )
        except (ValueError, TypeError, IndexError, KeyError, FileNotFoundError, OSError, OverflowError) as exc:
            return self._ok(
                req_id,
                {
                    "content": self._text_content(f"Error: {exc}"),
                    "isError": True,
                },
            )
        except Exception as exc:  # pragma: no cover - defensive guard for stdio loop stability
            logger.exception("Unhandled error while executing MCP tool %s", tool_name)
            return self._ok(
                req_id,
                {
                    "content": self._text_content(f"Internal error executing {tool_name}: {exc}"),
                    "isError": True,
                },
            )

    def run_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> int:
        """Run the newline-delimited JSON-RPC 2.0 MCP server loop over stdio."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        if stdin is None and hasattr(in_stream, "reconfigure"):
            try:
                in_stream.reconfigure(encoding="utf-8")
            except Exception:
                pass
        if stdout is None and hasattr(out_stream, "reconfigure"):
            try:
                out_stream.reconfigure(encoding="utf-8", errors="strict")
            except Exception:
                pass

        while True:
            raw_line = in_stream.readline(MAX_MCP_MESSAGE_BYTES + 1)
            if not raw_line:
                break
            if len(raw_line) > MAX_MCP_MESSAGE_BYTES and not raw_line.endswith("\n"):
                while True:
                    chunk = in_stream.readline(65536)
                    if not chunk or chunk.endswith("\n"):
                        break
                err_resp = self._err(
                    None,
                    JSONRPC_INVALID_REQUEST,
                    f"JSON-RPC line exceeds maximum size ({MAX_MCP_MESSAGE_BYTES} bytes).",
                )
                out_stream.write(_json_dumps_compact(err_resp) + "\n")
                out_stream.flush()
                continue

            line = raw_line.strip()
            if not line:
                continue
            try:
                response = self.handle_message(line)
            except Exception as exc:  # pragma: no cover - defensive guard
                logger.exception("Fatal error handling JSON-RPC line")
                response = self._err(None, JSONRPC_INTERNAL_ERROR, f"Internal server error: {exc}")
            if response is not None:
                out_stream.write(_json_dumps_compact(response) + "\n")
                out_stream.flush()
        return 0

    # ------------------------------------------------------------------
    # Shared target & overlay resolvers
    # ------------------------------------------------------------------

    def _resolve_target_blueprint(
        self,
        args: dict[str, Any],
    ) -> tuple[LoadedBlueprint, str | None]:
        bp_id = _require_optional_str(args, "blueprint_id", non_empty=True)
        ws_id = _require_optional_str(args, "workspace_id", non_empty=True)
        if (bp_id is None) == (ws_id is None):
            raise ValueError("Provide exactly one of blueprint_id or workspace_id.")
        if ws_id is not None:
            workspace = self.state.get_workspace(ws_id)
            if workspace is None:
                raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")
            return workspace.current_loaded, ws_id
        assert bp_id is not None
        loaded = self.state.get_blueprint_strict(bp_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {bp_id}")
        return loaded, None

    def _resolve_optional_overlays(
        self,
        args: dict[str, Any],
    ) -> tuple[LoadedDiff | None, LoadedLint | None]:
        diff_id = _require_optional_str(args, "diff_id", non_empty=True)
        lint_id = _require_optional_str(args, "lint_id", non_empty=True)
        loaded_diff: LoadedDiff | None = None
        loaded_lint: LoadedLint | None = None
        if diff_id is not None:
            loaded_diff = self.state.get_diff(diff_id)
            if loaded_diff is None:
                raise HTTPException(status_code=404, detail=f"Diff not found: {diff_id}")
        if lint_id is not None:
            loaded_lint = self.state.get_lint(lint_id)
            if loaded_lint is None:
                raise HTTPException(status_code=404, detail=f"Lint report not found: {lint_id}")
        return loaded_diff, loaded_lint

    # ------------------------------------------------------------------
    # Tool implementations (22 tools; base 14 cataloged in docs/tier5-contract.md §5.3)
    # ------------------------------------------------------------------

    def _tool_list_blueprints(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        query = _require_str(args.get("query", ""), "query").strip().lower()
        limit = _require_int(args.get("limit", 50), "limit", min_value=1, max_value=MAX_LIST_BLUEPRINTS_LIMIT)
        files = discover_blueprint_files(self.state.settings.blueprint_dirs)
        if query:
            files = [
                entry
                for entry in files
                if query in entry["name"].lower()
                or query in entry["folder"].lower()
                or query in entry["path"].lower()
            ]
        total_found = len(files)
        sliced = files[:limit]
        return self._text_content(
            {
                "blueprint_dirs": [
                    os.path.realpath(str(p)) if p.exists() else str(p)
                    for p in self.state.settings.blueprint_dirs
                ],
                "total_found": total_found,
                "returned_count": len(sliced),
                "truncated": total_found > len(sliced),
                "files": sliced,
            }
        )

    def _tool_list_prefabs(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        kind = _require_optional_str(args, "kind", non_empty=True)
        query = _require_str(args.get("query", ""), "query").strip().lower()
        limit = _require_int(args.get("limit", 50), "limit", min_value=1, max_value=MAX_LIST_BLUEPRINTS_LIMIT)

        normalized_kind = None
        if kind is not None:
            normalized_kind = kind.strip().lower()
            if normalized_kind not in (*PREFAB_KINDS, "session"):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Invalid prefab kind: {kind!r}. "
                        "Must be one of prefab, subobject, default_prefab, mod_prefab, or session."
                    ),
                )

        files = discover_prefab_files(
            self.state.settings.blueprint_dirs,
            self.state.settings.game_dir,
            extra_mod_dirs=self.state.settings.resolved_extra_mod_dirs(),
        )
        session_entries = self.state.prefab_store.list_entries()
        if normalized_kind == "session":
            candidates: list[tuple[str, dict[str, Any]]] = [("session", entry) for entry in session_entries]
        else:
            if normalized_kind is not None:
                files = [entry for entry in files if entry["kind"] == normalized_kind]
                session_entries = [
                    entry for entry in session_entries if entry.get("source_kind") == normalized_kind
                ]
            candidates = [("file", entry) for entry in files] + [("session", entry) for entry in session_entries]

        if query:
            candidates = [
                (tag, entry)
                for tag, entry in candidates
                if any(
                    isinstance(entry.get(field), str) and query in entry[field].lower()
                    for field in ("name", "folder", "source_kind", "profile", "mod", "path", "id")
                )
            ]

        total_found = len(candidates)
        sliced = candidates[:limit]
        return self._text_content(
            {
                "blueprint_dirs": [
                    os.path.realpath(str(p)) if p.exists() else str(p)
                    for p in self.state.settings.blueprint_dirs
                ],
                "game_dir": (
                    os.path.realpath(str(self.state.settings.game_dir))
                    if self.state.settings.game_dir.exists()
                    else str(self.state.settings.game_dir)
                ),
                "total_found": total_found,
                "returned_count": len(sliced),
                "truncated": total_found > len(sliced),
                "files": [entry for tag, entry in sliced if tag == "file"],
                "session": [entry for tag, entry in sliced if tag == "session"],
            }
        )

    def _tool_load_blueprint(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        path = _require_optional_str(args, "path", non_empty=True)
        prefab_id = _require_optional_str(args, "prefab_id", non_empty=True)
        if (path is None) == (prefab_id is None):
            raise HTTPException(status_code=400, detail="Provide exactly one of path or prefab_id.")
        if path is not None:
            loaded = _load_blueprint_from_path(self.state, path, allow_readonly_prefabs=True)
            source_kind = self.state.get_blueprint_source_kind(loaded.blueprint_id)
        else:
            assert prefab_id is not None
            loaded, source_kind = _load_prefab_from_session(self.state, prefab_id)
        scene = strip_scene_instances(loaded.scene)
        return self._text_content({**scene, "source_kind": source_kind})

    def _tool_search_catalog_palette(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        q = _require_str(args.get("q", ""), "q")
        category = _require_str(args.get("category", ""), "category")
        material = _require_str(args.get("material", ""), "material")
        limit = _require_int(args.get("limit", 50), "limit", min_value=1, max_value=MAX_PALETTE_LIMIT)
        cat = self.state.get_catalog()
        items = cat.list_palette_items(query=q, category=category, material=material, limit=limit)
        cat_map: dict[str, str] = {}
        for item in cat.items.values():
            if item.category not in cat_map:
                cat_map[item.category] = item.category_label
        categories = [
            {"name": name, "label": label}
            for name, label in sorted(cat_map.items(), key=lambda kv: kv[1].lower())
        ]
        return self._text_content(
            {
                "items": items,
                "returned_count": len(items),
                "categories": categories,
                "refit_materials": cat.refit_materials(),
            }
        )

    def _tool_query_region(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        from .spatial import query_region

        loaded, ws_id = self._resolve_target_blueprint(args)
        min_pos = _require_int_vec3(args.get("min_pos"), "min_pos")
        max_pos = _require_int_vec3(args.get("max_pos"), "max_pos")
        construct_index = _require_optional_int(args, "construct_index", min_value=0)
        space = _require_str(args.get("space", "world"), "space", non_empty=True)
        category = _require_str(args.get("category", ""), "category")
        material = _require_str(args.get("material", ""), "material")
        role = _require_str(args.get("role", ""), "role")
        include_decorations = _require_bool(args.get("include_decorations", True), "include_decorations")
        limit = _require_int(args.get("limit", 500), "limit", min_value=1)

        result = query_region(
            loaded,
            min_pos=min_pos,
            max_pos=max_pos,
            construct_index=construct_index,
            space=space,
            category=category,
            material=material,
            role=role,
            include_decorations=include_decorations,
            limit=limit,
        )
        if ws_id is not None:
            result = {**result, "workspace_id": ws_id}
        return self._text_content(result)

    def _tool_query_slice(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        from .spatial import query_slice

        loaded, ws_id = self._resolve_target_blueprint(args)
        axis = _require_str(args.get("axis", "y"), "axis", non_empty=True)
        coord = _require_int(args.get("coord", 0), "coord")
        construct_index = _require_optional_int(args, "construct_index", min_value=0)
        min_u = _require_optional_int(args, "min_u")
        max_u = _require_optional_int(args, "max_u")
        min_v = _require_optional_int(args, "min_v")
        max_v = _require_optional_int(args, "max_v")
        legend_mode = _require_str(args.get("legend_mode", "material"), "legend_mode", non_empty=True)
        include_decorations = _require_bool(args.get("include_decorations", False), "include_decorations")
        loaded_diff, loaded_lint = self._resolve_optional_overlays(args)

        result = query_slice(
            loaded,
            axis=axis,
            coord=coord,
            construct_index=construct_index,
            min_u=min_u,
            max_u=max_u,
            min_v=min_v,
            max_v=max_v,
            legend_mode=legend_mode,
            loaded_diff=loaded_diff,
            loaded_lint=loaded_lint,
            include_decorations=include_decorations,
        )
        if ws_id is not None:
            result = {**result, "workspace_id": ws_id}
        return self._text_content(result)

    def _tool_inspect_block(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        bp_id = _require_optional_str(args, "blueprint_id", non_empty=True)
        ws_id = _require_optional_str(args, "workspace_id", non_empty=True)
        if (bp_id is None) == (ws_id is None):
            raise ValueError("Provide exactly one of blueprint_id or workspace_id.")
        construct_index = _require_int(args.get("construct_index"), "construct_index", min_value=0)
        block_index = _require_int(args.get("block_index"), "block_index", min_value=0)
        include_tlv = _require_bool(args.get("include_block_data_tlv", False), "include_block_data_tlv")

        if ws_id is not None:
            workspace = self.state.get_workspace(ws_id)
            if workspace is None:
                raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")
            if include_tlv:
                detail, raw_body = workspace.get_block_with_raw_data(construct_index, block_index)
            else:
                detail, raw_body = workspace.get_block(construct_index, block_index), None
            if detail is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Block not found: construct={construct_index}, block={block_index}",
                )
            result = dict(detail)
            result["block_data_tlv"] = (
                parse_block_data_tlv(raw_body) if (include_tlv and raw_body is not None) else None
            )
            result["workspace_id"] = ws_id
            return self._text_content(result)

        assert bp_id is not None
        loaded = self.state.get_blueprint_strict(bp_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {bp_id}")
        detail = loaded.get_block(construct_index, block_index)
        if detail is None:
            raise HTTPException(
                status_code=404,
                detail=f"Block not found: construct={construct_index}, block={block_index}",
            )
        result = dict(detail)
        if include_tlv:
            raw_body = loaded.get_block_data_map(construct_index).get(block_index)
            result["block_data_tlv"] = parse_block_data_tlv(raw_body) if raw_body is not None else None
        else:
            result["block_data_tlv"] = None
        return self._text_content(result)

    def _tool_diff_blueprints(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        base_path = _require_optional_str(args, "base_path")
        base_id = _require_optional_str(args, "base_blueprint_id")
        target_path = _require_optional_str(args, "target_path")
        target_id = _require_optional_str(args, "target_blueprint_id")
        align_origin = _require_bool(args.get("align_origin", True), "align_origin")

        cat, gen = self.state.get_catalog_with_generation()
        base = _resolve_diff_blueprint(
            self.state,
            path=base_path,
            blueprint_id=base_id,
            label="base",
        )
        target = _resolve_diff_blueprint(
            self.state,
            path=target_path,
            blueprint_id=target_id,
            label="target",
        )
        loaded_diff = diff_blueprints(base, target, cat, align_origin=align_origin)
        self.state.cache_diff(loaded_diff, generation=gen)
        return self._text_content(strip_diff_instances(loaded_diff.scene))

    def _tool_lint_blueprint(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        path = _require_optional_str(args, "path")
        bp_id = _require_optional_str(args, "blueprint_id")
        has_path = path is not None
        has_id = bp_id is not None
        if has_path == has_id:
            raise ValueError("Provide exactly one of path or blueprint_id.")

        options = _parse_lint_options(args)
        if has_path:
            assert path is not None
            loaded = _load_blueprint_from_path(self.state, path)
        else:
            assert bp_id is not None
            if not bp_id.strip():
                raise ValueError("blueprint_id must not be empty.")
            loaded = self.state.get_blueprint(bp_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {bp_id}")

        cat, gen = self.state.get_catalog_with_generation()
        loaded_lint = lint_blueprint(loaded, cat, options)
        self.state.cache_lint(loaded_lint, generation=gen)
        return self._text_content(strip_lint_instances(loaded_lint.scene))

    def _tool_inspect_block_geometry(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        """Return projected geometric coverage and slope data for a catalog GUID."""
        guid = _require_str(args.get("guid"), "guid", non_empty=True)
        rotation = _require_int(args.get("rotation_index", 0), "rotation_index", min_value=0, max_value=23)
        catalog = self.state.get_catalog()
        item = catalog.get(guid)
        if item is None:
            raise ValueError(f"Unknown catalog GUID: {guid}")
        return self._text_content(project_geometry_at_blr(analyze_item_geometry(item, catalog), rotation))

    def _tool_find_block_rotation(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        """Find a deterministic BLR satisfying requested geometry constraints."""
        guid = _require_str(args.get("guid"), "guid", non_empty=True)
        catalog = self.state.get_catalog()
        item = catalog.get(guid)
        if item is None:
            raise ValueError(f"Unknown catalog GUID: {guid}")
        return self._text_content(solve_block_rotation(
            item, catalog, full_faces=args.get("full_faces"), open_faces=args.get("open_faces"),
            partial_faces=args.get("partial_faces"), slope_facing=args.get("slope_facing"),
            long_axis=args.get("long_axis"), attach_faces=args.get("attach_faces"),
            check_mirror_twin=_require_bool(args.get("check_mirror_twin", True), "check_mirror_twin"),
        ))

    def _tool_render_slice_png(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        from .renderer import render_slice_png_with_meta

        loaded, ws_id = self._resolve_target_blueprint(args)
        axis = _require_str(args.get("axis", "y"), "axis", non_empty=True).strip().lower()
        coord = _require_int(args.get("coord", 0), "coord")
        overlay = _require_str(args.get("overlay", "paint"), "overlay", non_empty=True).strip().lower()
        construct_index = _require_optional_int(args, "construct_index", min_value=0)
        width = _require_int(args.get("width", 960), "width", min_value=MIN_IMAGE_DIM, max_value=MAX_IMAGE_DIM)
        height = _require_int(args.get("height", 720), "height", min_value=MIN_IMAGE_DIM, max_value=MAX_IMAGE_DIM)
        show_grid = _require_bool(args.get("show_grid", True), "show_grid")
        show_legend = _require_bool(args.get("show_legend", True), "show_legend")
        include_decorations = _require_bool(args.get("include_decorations", True), "include_decorations")
        loaded_diff, loaded_lint = self._resolve_optional_overlays(args)
        render_mode = _require_str(args.get("render_mode", "auto"), "render_mode")
        min_pos = args.get("min_pos")
        max_pos = args.get("max_pos")
        if (min_pos is None) != (max_pos is None):
            raise ValueError("min_pos and max_pos must be provided together.")

        png_bytes, render_meta = render_slice_png_with_meta(
            loaded,
            axis=axis,
            coord=coord,
            overlay=overlay,
            loaded_diff=loaded_diff,
            loaded_lint=loaded_lint,
            construct_index=construct_index,
            width=width,
            height=height,
            show_grid=show_grid,
            show_legend=show_legend,
            include_decorations=include_decorations,
            catalog=self.state.get_catalog(), render_mode=render_mode, min_pos=min_pos, max_pos=max_pos,
        )
        metadata: dict[str, Any] = {
            "blueprint_id": loaded.blueprint_id,
            "name": loaded.scene.get("name"),
            "axis": axis,
            "coord": coord,
            "overlay": overlay,
            "construct_index": construct_index,
            "width": width,
            "height": height,
            "size_bytes": len(png_bytes),
            "render_mode_used": render_meta.get("render_mode_used"),
            "mesh_blocks_rendered": render_meta.get("mesh_blocks_rendered", 0),
            "box_fallback_blocks": render_meta.get("box_fallback_blocks", 0),
            "region": render_meta.get("region"),
        }
        if ws_id is not None:
            metadata["workspace_id"] = ws_id
        return [
            {
                "type": "image",
                "data": base64.b64encode(png_bytes).decode("ascii"),
                "mimeType": "image/png",
            },
            {
                "type": "text",
                "text": _json_dumps_compact(metadata),
            },
        ]

    def _tool_render_views_png(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        from .renderer import render_views_png_with_meta

        loaded, ws_id = self._resolve_target_blueprint(args)
        views = _require_str(args.get("views", "4view"), "views", non_empty=True).strip().lower()
        overlay = _require_str(args.get("overlay", "paint"), "overlay", non_empty=True).strip().lower()
        construct_index = _require_optional_int(args, "construct_index", min_value=0)
        width = _require_int(args.get("width", 1280), "width", min_value=MIN_IMAGE_DIM, max_value=MAX_IMAGE_DIM)
        height = _require_int(args.get("height", 960), "height", min_value=MIN_IMAGE_DIM, max_value=MAX_IMAGE_DIM)
        show_legend = _require_bool(args.get("show_legend", True), "show_legend")
        include_decorations = _require_bool(args.get("include_decorations", True), "include_decorations")
        loaded_diff, loaded_lint = self._resolve_optional_overlays(args)
        render_mode = _require_str(args.get("render_mode", "auto"), "render_mode")
        iso_corner = _require_str(args.get("iso_corner", "bow_stbd"), "iso_corner")
        min_pos = args.get("min_pos")
        max_pos = args.get("max_pos")
        if (min_pos is None) != (max_pos is None):
            raise ValueError("min_pos and max_pos must be provided together.")

        png_bytes, render_meta = render_views_png_with_meta(
            loaded,
            views=views,
            overlay=overlay,
            loaded_diff=loaded_diff,
            loaded_lint=loaded_lint,
            construct_index=construct_index,
            width=width,
            height=height,
            show_legend=show_legend,
            include_decorations=include_decorations,
            catalog=self.state.get_catalog(), render_mode=render_mode, iso_corner=iso_corner,
            min_pos=min_pos, max_pos=max_pos,
        )
        metadata: dict[str, Any] = {
            "blueprint_id": loaded.blueprint_id,
            "name": loaded.scene.get("name"),
            "views": views,
            "overlay": overlay,
            "construct_index": construct_index,
            "width": width,
            "height": height,
            "size_bytes": len(png_bytes),
            "render_mode_used": render_meta.get("render_mode_used"),
            "mesh_blocks_rendered": render_meta.get("mesh_blocks_rendered", 0),
            "box_fallback_blocks": render_meta.get("box_fallback_blocks", 0),
            "region": render_meta.get("region"),
        }
        if ws_id is not None:
            metadata["workspace_id"] = ws_id
        return [
            {
                "type": "image",
                "data": base64.b64encode(png_bytes).decode("ascii"),
                "mimeType": "image/png",
            },
            {
                "type": "text",
                "text": _json_dumps_compact(metadata),
            },
        ]

    def _tool_open_workspace(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        path = _require_optional_str(args, "path")
        bp_id = _require_optional_str(args, "blueprint_id")
        prefab_id = _require_optional_str(args, "prefab_id")
        blank = _require_bool(args.get("blank", False), "blank")
        name = _require_optional_str(args, "name")

        has_path = path is not None
        has_id = bp_id is not None
        has_prefab = prefab_id is not None
        if sum((has_path, has_id, has_prefab, blank)) != 1:
            raise ValueError("Provide exactly one of path, blueprint_id, prefab_id, or blank=true.")

        cat, gen = self.state.get_catalog_with_generation()
        source_kind = "constructable"
        if blank:
            workspace = BlueprintWorkspace.create_blank(
                cat,
                name=name if name is not None else "New Blueprint",
            )
        elif has_path:
            assert path is not None
            loaded = _load_blueprint_from_path(self.state, path, allow_readonly_prefabs=True)
            source_kind = self.state.get_blueprint_source_kind(loaded.blueprint_id)
            workspace = BlueprintWorkspace.from_loaded(loaded, cat, name=name)
        elif has_prefab:
            assert prefab_id is not None
            loaded, source_kind = _load_prefab_from_session(self.state, prefab_id)
            workspace = BlueprintWorkspace.from_loaded(loaded, cat, name=name)
        else:
            assert bp_id is not None
            if not bp_id.strip():
                raise ValueError("blueprint_id must not be empty.")
            loaded = self.state.get_blueprint(bp_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {bp_id}")
            source_kind = self.state.get_blueprint_source_kind(bp_id)
            workspace = BlueprintWorkspace.from_loaded(loaded, cat, name=name)

        if not self.state.cache_workspace(workspace, generation=gen):
            raise HTTPException(
                status_code=409,
                detail="Catalog was rebuilt while opening workspace; please retry.",
            )
        self.state.set_workspace_source_kind(workspace.workspace_id, source_kind)
        resp = workspace.to_response(include_instances=False)
        return self._text_content(_compact_workspace_payload({**resp, "source_kind": source_kind}))

    def _tool_create_prefab(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        workspace_id = _require_optional_str(args, "workspace_id", non_empty=True)
        blueprint_id = _require_optional_str(args, "blueprint_id", non_empty=True)
        path = _require_optional_str(args, "path", non_empty=True)
        name = _require_str(args.get("name"), "name", non_empty=True)
        mode = _require_str(args.get("mode", "region"), "mode", non_empty=True)
        color_mode = _require_str(args.get("color_mode", "preserve_bci"), "color_mode", non_empty=True)
        boundary_mode = _require_str(args.get("boundary_mode", "anchor"), "boundary_mode", non_empty=True)
        save_target = _require_str(args.get("save_target", "session"), "save_target", non_empty=True)
        filename = _require_optional_str(args, "filename")
        profile = _require_optional_str(args, "profile")
        construct_index = _require_int(args.get("construct_index", 0), "construct_index", min_value=0)
        include_child_subconstructs = _require_bool(
            args.get("include_child_subconstructs", True),
            "include_child_subconstructs",
        )
        raw_min = args.get("min_pos")
        min_pos = None if raw_min is None else _require_int_vec3(raw_min, "min_pos")
        raw_max = args.get("max_pos")
        max_pos = None if raw_max is None else _require_int_vec3(raw_max, "max_pos")

        # MCP has no HTTP 'download' response, so reject it here; the shared core validates the rest.
        if save_target.strip().lower() not in ("session", "prefabs", "subobjects"):
            raise HTTPException(
                status_code=400,
                detail="save_target must be one of: session, prefabs, subobjects.",
            )

        result = _extract_prefab_core(
            self.state,
            workspace_id=workspace_id,
            blueprint_id=blueprint_id,
            path=path,
            name=name,
            mode=mode,
            construct_index=construct_index,
            min_pos=min_pos,
            max_pos=max_pos,
            include_child_subconstructs=include_child_subconstructs,
            color_mode=color_mode,
            boundary_mode=boundary_mode,
            save_target=save_target,
            filename=filename,
            profile=profile,
        )
        if not isinstance(result, dict):
            raise HTTPException(status_code=500, detail="create_prefab produced a non-JSON response.")
        return self._text_content(result)

    def _tool_apply_cad_ops(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        ws_id = _require_str(args.get("workspace_id"), "workspace_id", non_empty=True)
        has_op = "op" in args and args["op"] is not None
        has_ops = "ops" in args and args["ops"] is not None
        if has_op == has_ops:
            raise ValueError("Provide exactly one of 'op' or 'ops'.")

        if has_op:
            single_op = args["op"]
            if not isinstance(single_op, dict):
                raise ValueError("'op' must be a JSON object.")
            op_list: list[dict[str, Any]] = [single_op]
        else:
            raw_ops = args["ops"]
            if not isinstance(raw_ops, list):
                raise ValueError("'ops' must be a list of operation objects.")
            if len(raw_ops) == 0:
                raise ValueError("'ops' must contain at least 1 operation.")
            if len(raw_ops) > MAX_BATCH_OPS:
                raise ValueError(
                    f"'ops' exceeds maximum batch size of {MAX_BATCH_OPS} operations per call (got {len(raw_ops)})."
                )
            for idx, item in enumerate(raw_ops):
                if not isinstance(item, dict):
                    raise ValueError(f"ops[{idx}] must be a JSON object.")
            op_list = raw_ops

        workspace = self.state.get_workspace(ws_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")

        results: list[dict[str, Any]] = []
        for idx, op_dict in enumerate(op_list):
            try:
                last_op = workspace.apply_operation(op_dict)
            except (ValueError, IndexError, TypeError) as exc:
                if len(op_list) == 1:
                    raise
                raise ValueError(
                    f"Operation {idx} ({op_dict.get('type')!r}) failed after {idx} applied op(s): {exc}"
                ) from exc
            results.append(last_op)

        resp = workspace.to_response(include_instances=False, last_op=results[-1])
        source_kind = self.state.get_workspace_source_kind(ws_id)
        return self._text_content(
            _compact_workspace_payload(
                {**resp, "source_kind": source_kind},
                extra={
                    "applied_count": len(results),
                    "results": results,
                },
            )
        )

    def _tool_undo_redo_workspace(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        ws_id = _require_str(args.get("workspace_id"), "workspace_id", non_empty=True)
        action = _require_str(args.get("action"), "action", non_empty=True)
        if action not in ("undo", "redo"):
            raise ValueError("action must be 'undo' or 'redo'.")
        steps = _require_int(args.get("steps", 1), "steps", min_value=1, max_value=MAX_UNDO_REDO_STEPS)

        workspace = self.state.get_workspace(ws_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")

        results: list[dict[str, Any]] = []
        steps_applied = 0
        noop_label = "Nothing to undo" if action == "undo" else "Nothing to redo"
        for step_idx in range(steps):
            op_res = workspace.undo() if action == "undo" else workspace.redo()
            if op_res.get("label") == noop_label:
                if step_idx == 0:
                    results.append(op_res)
                break
            results.append(op_res)
            steps_applied += 1

        resp = workspace.to_response(include_instances=False, last_op=results[-1])
        source_kind = self.state.get_workspace_source_kind(ws_id)
        return self._text_content(
            _compact_workspace_payload(
                {**resp, "source_kind": source_kind},
                extra={
                    "action": action,
                    "steps_requested": steps,
                    "steps_applied": steps_applied,
                    "results": results,
                },
            )
        )

    def _tool_export_blueprint(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        ws_id = _require_str(args.get("workspace_id"), "workspace_id", non_empty=True)
        mode = _require_str(args.get("mode"), "mode", non_empty=True)
        if mode not in ("save_copy", "diff", "lint"):
            raise ValueError("mode must be one of 'save_copy', 'diff', or 'lint'.")

        workspace, gen = self.state.get_workspace_with_generation(ws_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")

        if mode == "save_copy":
            filename = _require_str(args.get("filename"), "filename", non_empty=True)
            raw_target_dir = _require_optional_str(args, "target_dir")
            saved = _write_save_copy(self.state, workspace, filename, raw_target_dir)
            return self._text_content({"mode": "save_copy", **saved})

        if mode == "diff":
            align_origin = _require_bool(args.get("align_origin", False), "align_origin")
            loaded_diff = workspace.diff_against_original(align_origin=align_origin)
            self.state.cache_diff(loaded_diff, generation=gen)
            return self._text_content({"mode": "diff", **strip_diff_instances(loaded_diff.scene)})

        # mode == "lint"
        options = _parse_lint_options(args)
        loaded_lint = workspace.lint_current(options)
        self.state.cache_lint(loaded_lint, generation=gen)
        return self._text_content({"mode": "lint", **strip_lint_instances(loaded_lint.scene)})

    def _tool_place_prefab(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        ws_id = _require_str(args.get("workspace_id"), "workspace_id", non_empty=True)
        workspace = self.state.get_workspace(ws_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")
        prefab_id = _require_optional_str(args, "prefab_id")
        path = _require_optional_str(args, "path")
        prefab_raw, prefab_name, prefab_source_kind = _load_prefab_raw_for_placement(
            self.state,
            prefab_id=prefab_id,
            path=path,
        )
        construct_index = _require_int(args.get("construct_index", 0), "construct_index", min_value=0)
        position = _require_int_vec3(args.get("position", [0, 0, 0]), "position")
        yaw = _require_optional_int(args, "yaw", min_value=0, max_value=3)
        rotation_index = _require_optional_int(args, "rotation_index", min_value=0, max_value=23)
        mirror_x = _require_bool(args.get("mirror_x", False), "mirror_x")
        mode = _require_str(args.get("mode", "auto"), "mode", non_empty=True)
        collision_mode = _require_str(args.get("collision_mode", "error"), "collision_mode", non_empty=True)
        preserve_block_data = _require_bool(args.get("preserve_block_data", True), "preserve_block_data")

        try:
            resp = workspace.place_prefab(
                prefab_raw,
                construct_index=construct_index,
                position=position,
                yaw=yaw,
                rotation_index=rotation_index,
                mirror_x=mirror_x,
                mode=mode,
                collision_mode=collision_mode,
                preserve_block_data=preserve_block_data,
                prefab_name=prefab_name,
                source_kind=prefab_source_kind,
                include_instances=False,
                response_mode="full",
            )
        except PrefabStampError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        source_kind = self.state.get_workspace_source_kind(ws_id)
        return self._text_content(_compact_workspace_payload({**resp, "source_kind": source_kind}))

    def _tool_optimize_beams(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        bp_id = _require_optional_str(args, "blueprint_id", non_empty=True)
        ws_id = _require_optional_str(args, "workspace_id", non_empty=True)
        if (bp_id is None) == (ws_id is None):
            raise ValueError("Provide exactly one of blueprint_id or workspace_id.")
        construct_index = _require_int(args.get("construct_index", 0), "construct_index", min_value=0)
        region = _parse_optional_region(args.get("region"))
        r_min = tuple(region["min_pos"]) if region is not None else None
        r_max = tuple(region["max_pos"]) if region is not None else None
        preserve_paint = _require_bool(args.get("preserve_paint", True), "preserve_paint")
        apply_flag = _require_bool(args.get("apply", False), "apply")

        if bp_id is not None:
            if apply_flag:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot set apply=true with blueprint_id; open an editor workspace and pass workspace_id.",
                )
            loaded = self.state.get_blueprint_strict(bp_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {bp_id}")
            catalog = self.state.get_catalog()
            try:
                plan = plan_beam_consolidation(
                    loaded,
                    catalog,
                    construct_index=construct_index,
                    region_min=r_min,
                    region_max=r_max,
                    preserve_paint=preserve_paint,
                )
            except BeamOptimizeError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return self._text_content(
                {
                    "applied": False,
                    "blueprint_id": bp_id,
                    "plan": _compact_beam_plan(plan),
                    "workspace": None,
                }
            )

        assert ws_id is not None
        workspace = self.state.get_workspace(ws_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")
        try:
            loaded, slot_map, expected_rev = workspace.current_loaded_slot_map_and_revision(construct_index)
            plan = plan_beam_consolidation(
                loaded,
                workspace.catalog,
                construct_index=construct_index,
                region_min=r_min,
                region_max=r_max,
                preserve_paint=preserve_paint,
                slot_indices=slot_map,
            )
        except BeamOptimizeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if apply_flag and plan["removed_unit_count"] > 0:
            delete_slot_indices = plan["delete_slot_indices"]
            place_blocks = [
                blk
                for op in plan["ops"]
                if op.get("type") == "place_blocks"
                for blk in op.get("blocks", ())
            ]
            saved_blocks = plan["removed_unit_count"] - plan["placed_beam_count"]
            op_cap = max(MAX_OPS_BLOCKS_PER_CALL, len(slot_map) if slot_map is not None else 0)
            try:
                ws_resp = workspace.apply_atomic_block_ops(
                    construct_index,
                    op_type="optimize_beams",
                    label=f"Optimize beams (-{saved_blocks} blocks)",
                    delete_slot_indices=delete_slot_indices,
                    place_blocks=place_blocks,
                    include_instances=False,
                    response_mode="full",
                    max_blocks=op_cap,
                    expected_revision=expected_rev,
                )
            except WorkspaceRevisionConflictError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            source_kind = self.state.get_workspace_source_kind(ws_id)
            return self._text_content(
                {
                    "applied": True,
                    "workspace_id": ws_id,
                    "plan": _compact_beam_plan(plan),
                    "workspace": _compact_workspace_payload({**ws_resp, "source_kind": source_kind}),
                }
            )

        return self._text_content(
            {
                "applied": False,
                "workspace_id": ws_id,
                "plan": _compact_beam_plan(plan),
                "workspace": None,
            }
        )

    def _tool_audit_symmetry(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        bp_id = _require_optional_str(args, "blueprint_id", non_empty=True)
        ws_id = _require_optional_str(args, "workspace_id", non_empty=True)
        if (bp_id is None) == (ws_id is None):
            raise ValueError("Provide exactly one of blueprint_id or workspace_id.")
        construct_index = _require_int(args.get("construct_index", 0), "construct_index", min_value=0)
        plane_x = _require_finite_float(args.get("plane_x", 0.0), "plane_x")
        region = _parse_optional_region(args.get("region"))
        check_color = _require_bool(args.get("check_color", False), "check_color")
        include_decorations = _require_bool(args.get("include_decorations", False), "include_decorations")
        generate_sync_plan = _require_bool(args.get("generate_sync_plan", False), "generate_sync_plan")
        source_side = _require_str(args.get("source_side", "positive"), "source_side", non_empty=True)
        include_color = _require_bool(args.get("include_color", True), "include_color")

        slot_map: list[int] | None = None
        if ws_id is not None:
            workspace = self.state.get_workspace(ws_id)
            if workspace is None:
                raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")
            loaded, slot_map = workspace.current_loaded_and_slot_map(construct_index)
            catalog = workspace.catalog
        else:
            assert bp_id is not None
            loaded = self.state.get_blueprint_strict(bp_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {bp_id}")
            catalog = self.state.get_catalog()

        try:
            audit = audit_construct_symmetry(
                loaded,
                catalog,
                construct_index=construct_index,
                plane_x=plane_x,
                region=region,
                check_color=check_color,
                include_decorations=include_decorations,
                slot_indices=slot_map,
            )
            if generate_sync_plan:
                sync_plan = plan_mirror_sync(
                    loaded,
                    catalog,
                    construct_index=construct_index,
                    plane_x=plane_x,
                    source_side=source_side,
                    region=region,
                    include_color=include_color,
                    include_decorations=include_decorations,
                    raw_blueprint=getattr(loaded, "raw_data", None),
                    slot_indices=slot_map,
                )
                audit = {**audit, "sync_plan": _compact_sync_plan(sync_plan)}
        except SymmetryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if ws_id is not None:
            audit = {**audit, "workspace_id": ws_id}
        else:
            audit = {**audit, "blueprint_id": bp_id}
        return self._text_content(audit)

    def _tool_mirror_sync(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        ws_id = _require_str(args.get("workspace_id"), "workspace_id", non_empty=True)
        workspace = self.state.get_workspace(ws_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {ws_id}")
        construct_index = _require_int(args.get("construct_index", 0), "construct_index", min_value=0)
        plane_x = _require_finite_float(args.get("plane_x", 0.0), "plane_x")
        source_side = _require_str(args.get("source_side", "positive"), "source_side", non_empty=True)
        region = _parse_optional_region(args.get("region"))
        include_color = _require_bool(args.get("include_color", True), "include_color")
        include_decorations = _require_bool(args.get("include_decorations", False), "include_decorations")

        try:
            loaded, slot_map, expected_rev = workspace.current_loaded_slot_map_and_revision(construct_index)
            sync_plan = plan_mirror_sync(
                loaded,
                workspace.catalog,
                construct_index=construct_index,
                plane_x=plane_x,
                source_side=source_side,
                region=region,
                include_color=include_color,
                include_decorations=include_decorations,
                raw_blueprint=getattr(loaded, "raw_data", None),
                slot_indices=slot_map,
            )
        except SymmetryError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        summary = _compact_sync_plan(sync_plan)
        delete_slot_indices = [
            idx
            for op in sync_plan.get("ops", ())
            if op.get("type") == "delete_blocks"
            for idx in op.get("block_indices", ())
        ]
        place_blocks = [
            blk
            for op in sync_plan.get("ops", ())
            if op.get("type") == "place_blocks"
            for blk in op.get("blocks", ())
        ]
        if not delete_slot_indices and not place_blocks:
            return self._text_content(
                {
                    "applied": False,
                    "workspace_id": ws_id,
                    "sync_plan_summary": summary,
                    "workspace": None,
                }
            )

        warning: str | None = None
        bd_warn = int(sync_plan.get("block_data_warning_count") or 0)
        if bd_warn > 0:
            warning = sync_plan.get("block_data_note") or (
                f"{bd_warn} affected block(s) carry non-empty BlockData; "
                "mirrored placements do not copy binary BlockData and may need re-linking in-game."
            )
        target_side = "negative" if sync_plan["source_side"] == "positive" else "positive"
        label = (
            f"Mirror sync ({sync_plan['source_side']} -> {target_side} at X={sync_plan['plane_x']:g}: "
            f"-{len(delete_slot_indices)}/+{len(place_blocks)})"
        )
        op_cap = max(MAX_OPS_BLOCKS_PER_CALL, len(slot_map) if slot_map is not None else 0)
        try:
            ws_resp = workspace.apply_atomic_block_ops(
                construct_index,
                op_type="mirror_sync",
                label=label,
                delete_slot_indices=delete_slot_indices,
                place_blocks=place_blocks,
                warning=warning,
                include_instances=False,
                response_mode="full",
                max_blocks=op_cap,
                expected_revision=expected_rev,
            )
        except WorkspaceRevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        source_kind = self.state.get_workspace_source_kind(ws_id)
        return self._text_content(
            {
                "applied": True,
                "workspace_id": ws_id,
                "sync_plan_summary": summary,
                "workspace": _compact_workspace_payload({**ws_resp, "source_kind": source_kind}),
            }
        )


def main() -> None:
    """CLI entrypoint for ``ftd-cad-mcp`` and ``python -m ftd_cad.mcp_server``."""
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    server = FtdCadMcpServer(Settings.from_env())
    raise SystemExit(server.run_stdio())


if __name__ == "__main__":
    main()
