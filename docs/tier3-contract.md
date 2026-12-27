# FtD CAD Tier 3 Contract: Voxel Connectivity Graph & Vulnerability Linter

This document locks the shared backend/frontend contract for **Tier 3 (Voxel Connectivity Graph & Vulnerability Linter)** of **FtD CAD**, extending Tier 1 (`docs/tier1-contract.md`), Tier 1.5 (`docs/tier15-contract.md`), and Tier 2 (`docs/tier2-contract.md`).

---

## 1. Catalog Schema v4 (`backend/ftd_cad/catalog.py`)

- Bump `CATALOG_SCHEMA_VERSION = 4` so prior v3 JSON caches rebuild automatically.
- `CatalogItem` adds two fields (and `BlockRecord` in `blueprint.py` mirrors both):
  - `class_name: str` — extracted from `raw["Code"]["ClassName"]` on base `.item` files and inherited by `ItemDup` entries (`""` if absent).
  - `roles: list[str]` — deterministic sorted subset of:
    - `"armor"` — solid armor blocks (`Core_Structural` with `AC >= 3` excluding `LightBlock`, `Core_Struts` with `AC >= 8`, `Core_ACDeco` `Plate`/`Applique`/`MovingDoor`, `Core_NuclearEngine` containment `Block`, plus modded `structural_component` blocks with `AC >= 8` outside functional weapon/engine/AI/resource/deco categories).
    - `"decoration"` — cosmetic/non-physical blocks excluded from structural connectivity and armor checks (`Mimic`, `DecorationPivot`, `HologramProjector`, `LightFitting`, `SpotLightFitting`, `MovingLight`, `SignPost`, `PosterHolder`, `VideoBlock`, `DisplayPanel`, `SoundBlock`, `TrailGenerator`, `SmokeGenerator`, `Podium`, `GuideSpawner`, `HelpPageSpawner`, `UsefulSpawnerBlock`, `ScentedCandleHolder*`, `Core_Decorations` non-door blocks, `Core_Candle`, and `Core_ACDeco` items with empty `class_name`).
    - `"heart"` — `AIMainframe`, `HeartStone`, `FortressController`.
    - `"volatile"` — explosive or combustible blocks (excluding `(empty)` storage variants): `AmmoBarrel`, `AdvCannonAmmoClip`, `AdvCannonAutoloader`, `AdvCannonBeltFeedAutoloader`, `CannonExplosiveWarhead`, `CannonFragWarhead`, `CannonIncendiaryWarhead`, `CannonEmpWarhead`, `SteamBoiler`, `Battery`, `FuelTank`, `AprilFirst`, `BoomBlock`, `FlamerTank`, `FlamerTankLarge`.
    - `"volatile_explosive"` — high-blast subset of `"volatile"` (all of the above except `Battery` and `FuelTank`).
    - `"weapon"` — firing pieces & weapon cores (`AdvCannonFiringPiece`, `CannonFiringPiece`, `MissileControl`, `LaserCombiner`, `ShortRangeLaser`, `LaserMultipurpose`, `LaserCavity`, `ParticleCannon*` lenses, `PlasmaGenerator`, `PlasmaChamber`, `FlamerMainForward`, `FlamerMainSwivel`, `WorldWarCannon`, `WorldWarCannonCustomShells`, `Laser`, `Drill`).
    - `"engine"` — power generation & propulsion cores (`EngineModelBlock`, `FuelEngineCylinderBlock`, `FuelEngineCrankBlock`, `SteamBoilerController`, `SteamCrankGenerator`, `SteamTurbineGenerator`, `SteamCrankPiston*`, `ElectricEngine`, `RTG`, `JetController`, `JetGenerator`, `JetCombuster`, `WarpDriveController`).
    - `"subconstruct_mount"` — intentional single-block sub-object mounts excluded from structural chokepoint warnings (`Turret360Precision*`, `BallTurret`, `PrecisionSpinBlock*`, `TelescopicPiston*`, `BallJoint*`, `Separator`, `AttachmentPoint`).

---

## 2. Internal Backend Seam (`backend/ftd_cad/voxel_graph.py`)

`voxel_graph.py` is a pure-Python analysis engine imported by `linter.py`. Exact public types and functions:

```python
CARDINAL_AXES: tuple[tuple[str, str, tuple[int, int, int]], ...] = (
    ("pos_x", "Starboard (+X)", (1, 0, 0)),
    ("neg_x", "Port (-X)", (-1, 0, 0)),
    ("pos_y", "Top (+Y)", (0, 1, 0)),
    ("neg_y", "Bottom (-Y)", (0, -1, 0)),
    ("pos_z", "Bow (+Z)", (0, 0, 1)),
    ("neg_z", "Stern (-Z)", (0, 0, -1)),
)
```

- `rotated_attach_faces(attach_directions: dict[str, bool], rotation_index: int) -> dict[tuple[int, int, int], bool]`
  - Maps FtD local face directions (`right=(1,0,0)`, `left=(-1,0,0)`, `up=(0,1,0)`, `down=(0,-1,0)`, `forwards=(0,0,1)`, `back=(0,0,-1)`) through `blr_matrix(rotation_index)` to construct-local cardinal direction vectors.
- `block_local_voxels(block: BlockRecord) -> list[tuple[int, int, int]]`
  - Returns all integer voxels `BLP + R_blr @ (ox, oy, oz)` for `ox in [-size_neg[0], size_pos[0]]`, `oy in [-size_neg[1], size_pos[1]]`, `oz in [-size_neg[2], size_pos[2]]`.
- `@dataclass(slots=True) class ConstructGraph`:
  - `construct_index: int`
  - `voxel_to_block: dict[tuple[int, int, int], int]` (maps local integer voxel -> `block_index`; decorations skipped)
  - `block_voxels: dict[int, list[tuple[int, int, int]]]` (non-decoration `block_index` -> occupied voxels)
  - `adjacency: dict[int, set[int]]` (physical 6-neighbor adjacency between non-decoration blocks)
  - `attach_adjacency: dict[int, set[int]]` (mutual rotated `AttachDirections` face connectivity)
  - `global_index_map: dict[int, int]` (`block_index` -> flat `instance_index` in `LoadedBlueprint.scene["instances"]`)
- `@dataclass(slots=True) class StructuralAnalysis`:
  - `main_component: set[int]` (`block_index` set of largest attached component)
  - `floating_islands: list[list[int]]` (other connected components, sorted descending by size)
  - `articulation_impacts: dict[int, dict[str, Any]]` — for each articulation point `block_index` in `main_component`:
    - `detached_count: int` (total non-decoration blocks in all non-main subtrees severed if `block_index` is removed)
    - `detached_pct: float` (`detached_count / max(1, len(main_component)) * 100.0`)
    - `detached_blocks: list[int]` (capped to first 512 `block_index` values for highlighting)
    - `severs_heart: bool`
    - `severed_heart_blocks: list[int]`
- `build_construct_graph(loaded: LoadedBlueprint, construct_index: int) -> ConstructGraph`
- `analyze_structure(graph: ConstructGraph, blocks: list[BlockRecord]) -> StructuralAnalysis`
  - MUST use an **iterative** Tarjan DFS (no recursion, safe for 150,000+ block hulls).
- `@dataclass(slots=True) class ArmorVoxel`:
  - `global_index: int`
  - `construct_index: int`
  - `block_index: int`
  - `is_armor: bool`
  - `armour_class: float`
  - `material_group: str`
  - `display_name: str`
- `@dataclass(slots=True) class ArmorGrid`:
  - `voxels: dict[tuple[int, int, int], ArmorVoxel]`
  - `bounds_min: tuple[int, int, int]`
  - `bounds_max: tuple[int, int, int]`
- `build_armor_grid(loaded: LoadedBlueprint, *, include_surrounding_armor: bool, construct_index: int | None = None) -> ArmorGrid`
  - When `include_surrounding_armor=True`: projects all non-decoration blocks across the main hull and all sub-constructs (at rest orientation using each construct's world transform) into integer world voxels `(round(wx), round(wy), round(wz))`, keeping the highest-AC armor voxel if two constructs coincide at rest.
  - When `include_surrounding_armor=False`: builds an isolated local voxel grid for `construct_index` only.
- `cast_cardinal_armor_rays(loaded: LoadedBlueprint, block: BlockRecord, global_index: int, grid: ArmorGrid, *, include_surrounding_armor: bool) -> dict[str, dict[str, Any]]`
  - Casts rays from the block's voxels along all 6 cardinal axes (`pos_x`, `neg_x`, `pos_y`, `neg_y`, `pos_z`, `neg_z`) in the grid frame until exiting `grid.bounds_min..bounds_max`.
  - Ignores voxels belonging to the source block itself (`v.global_index == global_index`).
  - Compresses consecutive voxels along each ray into `layers: list[dict[str, Any]]`, where each layer has:
    - `kind: "armor" | "air" | "internal"`
    - `label: str` (e.g. `"Heavy Armour"`, `"Metal"`, `"Alloy"`, `"Air"`, `"Internal"`)
    - `thickness_m: int`
    - `max_ac: float`
  - Strips trailing exterior `"air"` after the outermost non-air block along each ray so `"air"` layers strictly represent **internal air gaps** (HEAT/HESH spall gaps or turret barbette clearance).
  - Returns per-axis dict:
    - `axis: str` (`"pos_x"`, etc.)
    - `label: str` (`"Starboard (+X)"`, etc.)
    - `direction: list[int]`
    - `solid_armor_m: int`
    - `internal_blocks_m: int`
    - `air_gap_m: int`
    - `max_ac: float`
    - `exposed: bool` (`solid_armor_m == 0`)
    - `layers: list[dict[str, Any]]`
    - `profile_text: str` (human-readable compressed string, e.g. `"Heavy Armour 1m | Air 1m | Metal 2m"`, or `"Exposed (0m armor)"`)

---

## 3. Linter Rules & Thresholds (`backend/ftd_cad/linter.py`)

### 3.1 Request Options (`LintOptions`)
All options are optional with sensible defaults:
- `include_surrounding_armor: bool = True` (toggleable barbette/world-space projection)
- `armor_targets: list[str] = ["heart", "volatile"]` — subset of `["heart", "volatile", "weapons", "engines"]`
- `enable_armor_rules: bool = True`
- `enable_volatility_rules: bool = True`
- `enable_structural_rules: bool = True`
- `min_armor_m: int = 2` (clamped `1..10`)
- `min_armor_ac: float = 30.0` (clamped `1.0..100.0`)
- `min_chokepoint_blocks: int = 25` (clamped `2..10000`)
- `min_chokepoint_pct: float = 5.0` (clamped `0.1..50.0`)

### 3.2 Severity Scale
- `0` = `"ok"` (Healthy) — color `[0.36, 0.42, 0.50]` (ghosted in Lint overlay)
- `1` = `"info"` (Info) — color `[0.22, 0.78, 0.96]` (`#38c7f5`)
- `2` = `"warning"` (Warning) — color `[0.98, 0.72, 0.16]` (`#fab829`)
- `3` = `"critical"` (Critical) — color `[0.95, 0.28, 0.30]` (`#f2474d`)

Each instance's `lint_severities[i]` is the **maximum** severity across all findings referencing that instance (and `lint_colors` stores the corresponding RGB triplet).

### 3.3 Rule Definitions
- **Rule Group `"armor"` (Cardinal Armor Profiles):**
  Applies to blocks matching any enabled category in `armor_targets` (`"heart"` -> role `"heart"`, `"volatile"` -> role `"volatile"`, `"weapons"` -> role `"weapon"`, `"engines"` -> role `"engine"`).
  - `ARMOR_EXPOSED` (`critical` for `"heart"` / `"volatile_explosive"`, `warning` for `"volatile"` non-explosive / `"weapons"` / `"engines"`): one or more cardinal axes have `0m` solid armor (`exposed == True`).
  - `ARMOR_THIN` (`warning`): no axis is completely exposed, but at least one horizontal or top axis (`+X/-X/+Z/-Z/+Y`) has `solid_armor_m < min_armor_m` or `max_ac < min_armor_ac`.
  - `ARMOR_NO_AIRGAP` (`info`): only for `"heart"` blocks that have `>= min_armor_m` solid armor on all horizontal/top axes, yet `0m` internal air gap on at least one horizontal axis (HEAT/HESH spall tip).
  - If the block is on a sub-construct (`construct_index > 0`) and `include_surrounding_armor=True`, include a `caveat`: `"Evaluated with surrounding hull/sub-construct armor at saved rest orientation; turret rotation changes facing arcs."`
- **Rule Group `"volatility"` (Chain-Reaction Proximity):**
  Applies to blocks with role `"volatile"`:
  - `VOLATILE_NEXT_TO_HEART` (`critical`): volatile block is 6-neighbor adjacent (`1m`) to a `"heart"` block on the same construct (or within `<= 1.5m` world distance across constructs when `include_surrounding_armor=True`).
  - `VOLATILE_NEXT_TO_ENGINE` (`warning`): `"volatile_explosive"` block is 6-neighbor adjacent (`1m`) to an `"engine"` or `FuelTank` block.
  - `VOLATILE_EXPOSED` (`warning`): volatile block has `0m` solid armor on at least one cardinal axis (only emitted if `"volatile"` is NOT already emitting `ARMOR_EXPOSED` for this block, preventing duplicate noise!).
  - For `AdvCannonAmmoClip`, `AdvCannonAutoloader`, `AdvCannonBeltFeedAutoloader`, include `caveat`: `"APS shell composition (kinetic vs. HE/GP) is stored in binary BlockData; clips/loaders are flagged conservatively."`
- **Rule Group `"structure"` (Scoped Structural Chokepoints & Floating Blocks):**
  Runs on the main hull (`construct_index == 0`) via iterative Tarjan articulation-point analysis:
  - `CHOKEPOINT_HEART` (`critical`): single non-mount block (`"subconstruct_mount"` excluded) whose removal disconnects one or more `"heart"` blocks from the main hull component.
  - `CHOKEPOINT_MAJOR` (`warning`): single non-mount block whose removal detaches `>= min_chokepoint_blocks` blocks AND `>= min_chokepoint_pct`% of the main hull component (skipping blocks already flagged `CHOKEPOINT_HEART`).
  - `FLOATING_ISLAND` (`warning`): disconnected component(s) on the main hull not attached to the main hull component via mutual rotated `AttachDirections`. Emits one finding per floating island anchored at the island's first block with `related_instance_indices` listing the island's blocks (capped at 512). Note in `caveat`: `"Sloped-face attachment uses catalog AttachDirections (exact Unity mesh-collider faces are approximated)."`

### 3.4 Finding Cap & Grouping
- Findings are sorted deterministically by `(-severity_code, rule_group, rule_id, construct_index, block_index)`.
- Cap returned `findings` list at `500` items (preserving exact total counts in `summary.total_findings`, `summary.critical_count`, `summary.warning_count`, `summary.info_count`, and `summary.truncated_findings_count`), while `lint_severities` / `lint_colors` cover **all** instances.

---

## 4. REST API Endpoints (`backend/ftd_cad/api.py`)

### `POST /api/lint`
Request body (`LintRequest`):
```json
{
  "path": "/path/to/craft.blueprint",
  "blueprint_id": null,
  "include_surrounding_armor": true,
  "armor_targets": ["heart", "volatile"],
  "enable_armor_rules": true,
  "enable_volatility_rules": true,
  "enable_structural_rules": true,
  "min_armor_m": 2,
  "min_armor_ac": 30.0,
  "min_chokepoint_blocks": 25,
  "min_chokepoint_pct": 5.0
}
```
- Exactly one of `path` or `blueprint_id` must be provided (`400` otherwise).
- Reuses `_load_blueprint_from_path` (enforcing `403` path allowlist, `404`, `413` 64 MB cap, `400` invalid JSON).
- Response (`LintSceneResponse`):
  - `lint_id: str`
  - `blueprint_id: str`
  - `name: str`
  - `source_path: str | None`
  - `game_version: str | None`
  - `options: LintOptionsResponse`
  - `summary: LintSummary` (`total_blocks`, `total_findings`, `returned_findings`, `truncated_findings_count`, `critical_count`, `warning_count`, `info_count`, `healthy_blocks`, `flagged_blocks`, `by_rule: list[{rule_id, rule_group, severity, count}]`, `audited_counts: {heart, volatile, weapons, engines}`, `main_component_blocks`, `floating_island_count`, `chokepoint_count`, `bounds_min`, `bounds_max`, `center_of_mass`, `dimensions`)
  - `findings: list[LintFinding]` — each finding:
    - `finding_id: str`
    - `rule_id: str`
    - `rule_group: "armor" | "volatility" | "structure"`
    - `severity: "critical" | "warning" | "info"`
    - `severity_code: int` (`3 | 2 | 1`)
    - `title: str`
    - `message: str`
    - `caveat: str | None`
    - `instance_index: int`
    - `construct_index: int`
    - `construct_name: str`
    - `block_index: int`
    - `block_name: str`
    - `category_label: str`
    - `local_position: list[int]`
    - `world_center: list[float]`
    - `related_instance_indices: list[int]`
    - `armor_profile: dict[str, ArmorRayProfile] | None`
    - `detached_count: int | None`
    - `detached_pct: float | None`
  - `constructs: list[ConstructEntry]`
  - `instances: LintInstancesPayload` (extends `InstancesPayload` with `lint_severities: list[int]` and `lint_colors: list[float]`)

### `GET /api/lint/{lint_id}/block/{instance_index}`
- Returns `LintBlockDetailResponse`:
  - `lint_id: str`
  - `instance_index: int`
  - `severity: "ok" | "info" | "warning" | "critical"`
  - `severity_code: int`
  - `block: BlockDetailResponse` (with `class_name` and `roles` optional/included)
  - `findings: list[LintFinding]` (all findings targeting this `instance_index`)
  - `armor_profile: dict[str, ArmorRayProfile] | None` (computed/cached 6-axis armor profile for this block!)
- Caches up to `MAX_CACHED_LINTS = 8` reports in `AppState` LRU cache, cleared on `/api/catalog/rebuild`.

---

## 5. Frontend DOM & UX Contract (`frontend/`)

### Topbar & Mode Tabs
- `#app-mode-lint` (`button.mode-tab`, text `"Lint"`) alongside `#app-mode-inspect` and `#app-mode-diff`.
- `#color-mode-select` gains `<option value="lint" hidden>Lint Severity</option>`.

### Floating Legend
- `#lint-legend` (`div.armour-legend.lint-legend.hidden`) showing swatches:
  - Critical (`#f2474d`)
  - Warning (`#fab829`)
  - Info (`#38c7f5`)
  - Healthy (`#5c6b80`)

### Left Sidebar Lint Panel (`#lint-panel.lint-panel.hidden`)
1. **Target & Run:**
   - `#lint-target-select` (library + uploaded blueprints)
   - `#btn-run-lint` (`button.button-primary`, `"Run Vulnerability Lint"`)
2. **Audit Scope & Toggles (all user-toggleable):**
   - `#lint-include-surrounding` (checkbox, default checked): `"Include hull / barbette armor"`
   - Target categories for armor profiling:
     - `#lint-cat-heart` (checkbox, default checked): `"Heart (AI / Core)"`
     - `#lint-cat-volatile` (checkbox, default checked): `"Volatile (Ammo / Fuel)"`
     - `#lint-cat-weapons` (checkbox, default unchecked): `"Weapons"`
     - `#lint-cat-engines` (checkbox, default unchecked): `"Engines & Power"`
   - Rule groups:
     - `#lint-rule-armor` (checkbox, default checked): `"Armor Profiles"`
     - `#lint-rule-volatility` (checkbox, default checked): `"Volatility Proximity"`
     - `#lint-rule-structure` (checkbox, default checked): `"Chokepoints & Floating"`
   - Click-a-finding behavior switch:
     - `#lint-click-behavior` (`select` with `<option value="focus3d" selected>Frame in 3D</option>` and `<option value="autoslice">Auto-Slice (2D)</option>`)
3. **Overlay Filters:**
   - `#lint-show-critical` (checkbox, checked)
   - `#lint-show-warning` (checkbox, checked)
   - `#lint-show-info` (checkbox, checked)
   - `#lint-show-healthy` (checkbox, checked)
   - `#lint-ghost-healthy` (checkbox, checked): `"Ghost healthy hull"`
4. **Lint Summary (`#lint-summary`)** & **Findings List (`#lint-findings-list`)**:
   - Filterable by rule group (`#lint-group-filter`: `all`, `armor`, `volatility`, `structure`) and search (`#lint-search`).
   - Clicking a finding selects its `instance_index` in the 3D/2D viewport, highlights related blocks (`related_instance_indices`), draws 6-axis cardinal ray indicators when an armor profile exists, applies either **Frame in 3D** or **Auto-Slice (2D)** per `#lint-click-behavior`, and renders the detailed Lint Inspector card in the right sidebar (which always includes one-click **"Focus 3D"** and **"Slice to layer"** buttons).

### Security & Quality Invariants
- All dynamic text (block names, finding messages, armor material names) rendered via `textContent` (no `innerHTML`).
- Clean WebGL VBO/material disposal (`InstancedMesh.dispose()`, highlight meshes, ray lines).
- Responsive layout across desktop and narrow (`390px`) viewports without clipped status bars or unreachable panels.
