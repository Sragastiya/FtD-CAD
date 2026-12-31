# Tier 5.5 Contract: Real `.obj` Mesh Views & Slices, Deterministic `BLR` Solver & Slope-Seam Geometry Lint (`D19`)

## 1. Purpose & Scope

This contract locks the mathematical, behavioral, API, and MCP interfaces for `D19`:
1. **Part 1 (`backend/ftd_cad/renderer.py`):** Real `.obj` triangle mesh rendering for both `render_views_png` (3D orthographic & 4-corner isometric views + region close-up crops) and `render_slice_png` (lower-half slab projection + filled cut-plane cross-sections + region cropping), defaulting `render_mode="auto"` to `"mesh"` when `.obj` meshes exist on disk.
2. **Part 2 (`backend/ftd_cad/geometry.py`, `api.py`, `mcp_server.py`):** Mesh-derived `BLR = 0` face coverage & sloped-normal extraction, `BLR` projection (`0..23`), deterministic `solve_block_rotation` with automatic chiral mirror-twin lookup, REST endpoints, and MCP tools #15 (`inspect_block_geometry`) and #16 (`find_block_rotation`).
3. **Part 3 (`backend/ftd_cad/linter.py`, `incremental_lint.py`):** Geometric `"geometry"` lint rule group (`SLOPE_REVERSED_EXTERIOR` Warning with suggested `BLR`/GUID fix, and `SLOPE_SEAM_MISMATCH` Info) with full `IncrementalLintSession` parity and zero false positives on enclosed internal HESH/HEAT air-gap spall liners.

Pure Python + Pillow only (zero new runtime dependencies). Preserves `D05` handedness invariants, `403` path-containment allowlists, `413` caps, finite-float validation, and backward compatibility for existing callers.

---

## 2. Coordinate, Winding & Handedness Invariants (`D05`)

`meshes.load_mesh_geometry(mesh)` outputs triangulated `(positions, normals, indices)` in **Three.js right-handed local space** anchored at integer `BLP = (0, 0, 0)` with `X/Y/ZScale` and `X/Y/ZOffset` applied (`x_three = -x_ftd`).

For every triangle `(p0, p1, p2)` in Three.js space:
1. Compute `cross = (p1 - p0) × (p2 - p0)` **before** reflection. Skip degenerate triangles where `|cross| <= 1e-9`.
2. Outward Three.js normal `n_three = cross / |cross|`; triangle area `area = 0.5 * |cross|`.
3. Reflect into **FtD local (`BLR = 0`)** via `S = diag(-1, 1, 1)`:
   - `p_ftd_local = (-p_three.x, p_three.y, p_three.z)`
   - `n_ftd_local = (-n_three.x, n_three.y, n_three.z)`
4. Transform to **FtD world space** from construct-local `BLP` (`ConstructBlockList.local_px/py/pz`, never already-world-transformed `scene["instances"]["anchors"]`), `R = BLR_MATRICES[blr]`, and construct transform `(c_pos, c_quat)`:
   - `p_ftd_world = quat_rotate(c_quat, R @ p_ftd_local + BLP) + c_pos`
   - `n_ftd_world = quat_rotate(c_quat, R @ n_ftd_local)`

---

## 3. Part 1: Real `.obj` Mesh Rendering (`renderer.py`)

### 3.1 Constants & Parameters
- `VALID_VIEW_MODES`: `("4view", "top", "bottom", "side", "left", "front", "back", "iso", "iso_all")`
- `VALID_ISO_CORNERS`: `("bow_stbd", "bow_port", "stern_stbd", "stern_port")`
- `VALID_RENDER_MODES`: `("auto", "mesh", "voxel")`
- `render_views_png(loaded, *, views="4view", overlay="paint", loaded_diff=None, loaded_lint=None, construct_index=None, width=1280, height=960, show_legend=True, include_decorations=True, catalog=None, render_mode="auto", iso_corner="bow_stbd", min_pos=None, max_pos=None) -> bytes`
- `render_views_png_with_meta(...) -> tuple[bytes, dict[str, Any]]`
- `render_slice_png(loaded, *, axis="y", coord=0, overlay="paint", loaded_diff=None, loaded_lint=None, construct_index=None, width=960, height=720, show_grid=True, show_legend=True, include_decorations=True, catalog=None, render_mode="auto", min_pos=None, max_pos=None) -> bytes`
- `render_slice_png_with_meta(...) -> tuple[bytes, dict[str, Any]]`
- `render_mode="auto"` selects `"mesh"` when `catalog` is provided and at least one `.obj` mesh resolves on disk for the scene/slice (or full-box blocks exist alongside a catalog with meshes), falling back to `"voxel"` when `catalog is None` or no `.obj` meshes resolve. `render_mode="mesh"` raises `ValueError` if `catalog is None`.
- `min_pos` / `max_pos`: optional 3-element coordinate bounds (`abs <= MAX_ABS_COORD`, finite). Must provide both or neither (`ValueError` on partial). Normalized so `min <= max`. When zero blocks intersect the crop region, renders `_draw_empty_panel(..., "No blocks in region", ...)`.

### 3.2 Mesh Render Cache, Subdivision, Creases & Shading
- Thread-safe LRU cache keyed by `(mesh_guid, obj_path, st_mtime_ns, st_size, sx, sy, sz, ox, oy, oz)` cleared inside `meshes.clear_mesh_cache()`.
- Any cached triangle with longest edge `> 1.25m` is midpoint-subdivided once (so `2m`–`4m` slopes, wedges, transitions, and beams Painter-sort cleanly against `1m` neighbors).
- Crease edges: boundary edges (1 adjacent triangle) or dihedral edges with `dot(n1, n2) < 0.92` (`> ~23°`), drawn per front-facing triangle when scale `>= 5 px/m`.
- Priority-aware conservative opaque culling: integer occupancy map `opaque_occ[(vx, vy, vz)] = max(prev, prio)` built only from `is_full_opaque_box == True` blocks on axis-aligned constructs (`c_quat ≈ (0,0,0,1)` and integer `c_pos`). Rotated sub-constructs neither populate nor get culled by the integer grid. Buried `prio > 0` Diff/Lint blocks shine through.
- Camera bases `(U, V, D)` (`D` toward viewer, `U × V = -D`):
  - `iso_corner`: `D = norm(sx, +1, sz)`, `U = norm(D × (0, 1, 0))`, `V = norm(U × D)` (`bow_stbd=(+1,+1)`, `bow_port=(-1,+1)`, `stern_stbd=(+1,-1)`, `stern_port=(-1,-1)`).
  - Camera-space key/fill lighting (`L_key = norm(0.35*U + 0.55*V + 0.75*D)`, `L_fill = norm(-0.55*U - 0.25*V + 0.50*D)`), tightened to `[0.80, 1.02]` on `prio > 0` Diff/Lint highlights.
- **2D Mesh Slice (`render_slice_png`):**
  - Cut plane `w_cut = coord + 0.001` (avoids coplanar degeneracies at `0.0` / `±0.5`).
  - `is_full_opaque_box` blocks draw fast crisp unit squares; non-opaque `.obj` meshes clip triangles to lower half-slab `[coord - 0.5, w_cut]` (shaded + crease lines) and overlay closed cut-plane cross-section polygons at `w == w_cut`.
- **Telemetry:** PNG header badge includes `MESH` or `VOXEL` (plus `CROP` when cropped). REST endpoints return `X-Render-Mode-Used`, `X-Mesh-Blocks-Rendered`, and `X-Box-Fallback-Blocks` headers. MCP returns `render_mode_used`, `mesh_blocks_rendered`, `box_fallback_blocks`, and `region` in JSON metadata.

---

## 4. Part 2: Mesh-Derived Geometry & Deterministic `BLR` Solver (`geometry.py`)

### 4.1 `analyze_item_geometry(item: CatalogItem, catalog: Catalog) -> dict[str, Any]`
- Thread-safe LRU cache keyed by `(item.guid, mesh_guid, norm_obj_path, st_mtime_ns, st_size, sx, sy, sz, ox, oy, oz, size_neg, size_pos, is_full_opaque_box)` with a clear-generation guard; cleared via `clear_geometry_cache()` inside `meshes.clear_mesh_cache()`. Always returns a **fresh defensive copy** (never leaks mutable cached objects).
- Outer-plane face coverage (`+X`, `-X`, `+Y`, `-Y`, `+Z`, `-Z`):
  - Triangle qualifies iff all 3 FtD verts are within `plane_tol = 0.03` of the outer plane AND `dot(n_ftd, face_dir) > 0.995` (strict enough that a `4m` half-wedge at `7.13°`, `dot = 0.9923`, is never misclassified as flat).
  - Triangles are 2D Sutherland-Hodgman clipped to the block's outer face bounds and unit local voxel cells (`[u-0.5, u+0.5] × [v-0.5, v+0.5]`) so protrusions never inflate coverage past true face area.
  - `classification`: `"full"` (`>= 0.90`), `"partial"` (`0.05..0.90`), `"empty"` (`< 0.05`) computed consistently with rounded `coverage`.
  - `voxel_faces`: list of `{"voxel": [lx, ly, lz], "face": str, "coverage": float}` (always `list[int]` coordinates).
- Sloped normals (`sloped_normals`):
  - Collect non-cardinal triangles with `max(|nx|, |ny|, |nz|) < 0.998` (`> ~3.6°`).
  - Cluster at `dot >= 0.996`, area-weighted normalized mean normal, `direction_label` using `abs(c) > 0.05` (ordered X, Y, Z), sorted by `area` descending.
- `metadata_only` fallback (when mesh missing, file missing, or `load_mesh_geometry` raises `FileNotFoundError`/`OSError`/`MeshTooLargeError`/`ValueError`):
  - `geometry_source: "metadata_only"`, `sloped_normals: []`.
  - If `item.is_full_opaque_box` is `True`: all 6 `faces` are `{"coverage": 1.0, "classification": "full"}` and `voxel_faces` populated with `1.0` for every outer voxel face. Otherwise `faces: None`, `voxel_faces: []`.

### 4.2 `project_geometry_at_blr(base_geo: dict[str, Any], blr: int) -> dict[str, Any]`
- Validates `isinstance(blr, int) and not isinstance(blr, bool) and 0 <= blr <= 23`.
- Rotates `faces`, `voxel_faces` (preserving `list[int]` voxel coords via `round`), `sloped_normals` (recomputing `direction_label`), `attach_directions` (exact parity with `voxel_graph.rotated_attach_faces`), `rotated_min`, `rotated_max`, and `extents`. Sets `rotation_index: blr`. Never aliases mutable lists from `base_geo`.

### 4.3 `solve_block_rotation(...) -> dict[str, Any]`
- Inputs: `item_or_guid`, `catalog`, optional `full_faces`, `open_faces`, `partial_faces`, `slope_facing` (label like `"+Y+Z"` or strict finite non-zero 3-element numeric sequence rejecting `bool`/dicts/`len != 3`), `long_axis` (`"x"|"y"|"z"`), `attach_faces`, `check_mirror_twin=True`.
- Evaluates all 24 `BLR_MATRICES`: deterministic sort by `(-slope_cosine, blr)`.
- Chiral mirror-twin fallback: if `0` exact matches on `item` and `check_mirror_twin=True`, evaluates unique valid twins (`mirror_lateral_guid`, `mirror_vertical_guid`, excluding self) without overwriting `item`'s own `closest_candidates` if twins also fail.
- Returns: `guid`, `recommended_guid`, `recommended_blr`, `matching_blrs`, `matches`, `used_mirror_twin`, `mirror_note`, `resolved_geometry` (projected geometry at `recommended_blr` or `None`), `closest_candidates` (top 3 when no match), `geometry_source` (of resolved candidate), `geometry_unavailable` (True only when requested constraints actually lacked geometry on the resolved candidate), `geometry_note`.

### 4.4 REST & MCP Interfaces
- REST:
  - `GET /api/catalog/block/{guid}/geometry?rotation_index=0`
  - `POST /api/catalog/block/find-rotation`
  - Extended `GET /api/blueprints/{id}/render/views.png` & `slice.png` (all-6-or-none `min_x..max_z` -> `400` on partial; `X-Render-Mode-Used`, `X-Mesh-Blocks-Rendered`, `X-Box-Fallback-Blocks`).
- MCP (16 tools total):
  - #15 `inspect_block_geometry`
  - #16 `find_block_rotation`
  - Updated `render_views_png`, `render_slice_png`, and `lint_blueprint` (`enable_geometry_rules`).
  - `MCP_SERVER_INSTRUCTIONS` remains within `500..2000` characters; detailed examples live in `ftd-cad://guide/agent`.

---

## 5. Part 3: Geometric Slope & Corner Seam Orientation Lint (`linter.py`, `incremental_lint.py`)

- New option `LintOptions.enable_geometry_rules: bool = True`, new rule group `"geometry"`.
- Applies to structural sloped blocks (`category == "Core_Structural"` or `flags.get("structural_component")`, `is_full_opaque_box == False`, `geometry_source == "obj_mesh"`, `len(sloped_normals) >= 1`, excluding decorations and subconstruct mounts). Skips cleanly when `.obj` meshes are absent (`geometry_rules_available: false` in summary).
- **`SLOPE_REVERSED_EXTERIOR` (`SEVERITY_WARNING` / `2`):**
  - Fires ONLY on **exterior** sloped blocks (at least one outer voxel face borders empty air; enclosed internal HESH/HEAT spall-liner air-gap slopes are strictly excluded) when:
    1. At least one open face (`coverage < 0.05`) abuts a same-construct neighbor whose opposing face is full (`coverage >= 0.90`).
    2. At least one full face (`coverage >= 0.90`) is exposed directly to empty air (no neighbor).
    3. The primary sloped normal points toward a full-face solid neighbor (`dot(n_primary, solid_dir) > 0.15`) rather than open air.
  - Runs `solve_block_rotation` against the observed solid-neighbor/open-air directions to attach `suggested_blr` (and `suggested_guid` when a chiral twin is needed) to the finding.
- **`SLOPE_SEAM_MISMATCH` (`SEVERITY_INFO` / `1`):**
  - Fires on exterior sloped blocks sharing a voxel face with another non-opaque neighbor where one face is partial (`0.05 <= cov_a < 0.90`) and the neighbor's opposing face is either empty (`cov_b < 0.05`) or strongly mismatched (`|cov_a - cov_b| > 0.25`) while neither face is full (`< 0.90`).
- **Incremental Parity:** `IncrementalWorkspaceLint` maintains exact parity with `lint_blueprint` using local 6-neighbor invalidation on each block edit.
