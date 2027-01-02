"""FastAPI server implementing the FtD CAD Tier 1, 1.5, 2, 3, and 4 REST API contract."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

from fastapi import Body, FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .blueprint import LoadedBlueprint, parse_blueprint_data, parse_blueprint_file
from .catalog import Catalog, load_or_build_catalog
from .config import Settings, discover_blueprint_files, discover_prefab_files
from .diff import LoadedDiff, diff_blueprints
from .editor import (
    MAX_OPS_BLOCKS_PER_CALL,
    BlueprintWorkspace,
    WorkspaceRevisionConflictError,
    empty_instances_payload,
    strip_scene_instances,
)
from .linter import LintOptions, LoadedLint, lint_blueprint
from .prefab_extract import (
    VALID_BOUNDARY_MODES,
    VALID_COLOR_MODES,
    PrefabExtractError,
    extract_prefab_from_raw,
)
from .prefabs import (
    PREFAB_KINDS,
    PrefabStore,
    PrefabTooLargeError,
    PrefabValidationError,
    inspect_prefab_bytes,
)
from .geometry import analyze_item_geometry, project_geometry_at_blr, solve_block_rotation
from .meshes import MeshTooLargeError, clear_mesh_cache, load_mesh_geometry
from .armor_raytrace import ArmorRaytraceError, raytrace_armor, sweep_broadside_armor
from .beam_optimizer import BeamOptimizeError, plan_beam_consolidation
from .prefab_stamp import MAX_PREFAB_CONSTRUCTS, MAX_PREFAB_DEPTH, PrefabStampError
from .serializer import normalize_sc_local_rotation, parse_block_data_tlv
from .symmetry import SymmetryError, audit_construct_symmetry, plan_mirror_sync
from .turret_sweep import TurretSweepError, check_turret_sweep


def strip_diff_instances(scene: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of a diff scene dict with heavy per-instance arrays cleared."""
    stripped = dict(scene)
    empty = empty_instances_payload()
    empty["diff_colors"] = []
    empty["diff_statuses"] = []
    stripped["instances"] = empty
    return stripped


def strip_lint_instances(scene: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of a lint scene dict with heavy per-instance arrays cleared."""
    stripped = dict(scene)
    empty = empty_instances_payload()
    empty["lint_severities"] = []
    empty["lint_colors"] = []
    stripped["instances"] = empty
    return stripped

MAX_CACHED_BLUEPRINTS = 16
MAX_CACHED_DIFFS = 8
MAX_CACHED_LINTS = 8
MAX_CACHED_WORKSPACES = 8
MAX_BLUEPRINT_BYTES = 64 * 1024 * 1024  # 64 MB safety cap
MAX_BLUEPRINT_SOURCE_KINDS = 64  # bounded source_kind tags for cached blueprints
MAX_WORKSPACE_SOURCE_KINDS = 32  # bounded source_kind tags for cached workspaces
MAX_MESH_BATCH_GUIDS = 512
MAX_PREFAB_PREVIEW_BLOCKS = 20_000
ALLOWED_BLUEPRINT_EXTENSIONS = {".blueprint", ".json"}


class HealthResponse(BaseModel):
    status: str
    version: str


class CatalogStatusResponse(BaseModel):
    loaded: bool
    item_count: int
    base_item_count: int
    dup_item_count: int
    mesh_count: int
    resolved_mesh_count: int
    mod_count: int
    extra_mod_item_count: int
    game_dir: str
    cache_path: str
    built_at: str


class MeshGeometryResponse(BaseModel):
    mesh_guid: str
    name: str
    positions: list[float]
    normals: list[float]
    indices: list[int]
    vertex_count: int
    triangle_count: int
    is_closed_manifold: bool = False


class MeshBatchRequest(BaseModel):
    guids: list[str]


class FindRotationRequest(BaseModel):
    guid: str
    full_faces: list[str] | None = None
    open_faces: list[str] | None = None
    partial_faces: list[str] | None = None
    slope_facing: Any = None
    long_axis: str | None = None
    attach_faces: list[str] | None = None
    check_mirror_twin: bool = True


class MeshBatchResponse(BaseModel):
    meshes: dict[str, MeshGeometryResponse]
    missing: list[str]


class BlueprintFileEntry(BaseModel):
    id: str
    name: str
    path: str
    folder: str
    size_bytes: int
    modified_at: str


class BlueprintListResponse(BaseModel):
    blueprint_dirs: list[str]
    files: list[BlueprintFileEntry]


class LoadBlueprintRequest(BaseModel):
    path: str | None = None
    prefab_id: str | None = None
    include_instances: bool = True


class CategoryBreakdownRow(BaseModel):
    name: str
    label: str
    block_count: int
    cost: float
    weight: float


class MaterialBreakdownRow(BaseModel):
    name: str
    block_count: int
    cost: float
    weight: float


class BlueprintSummary(BaseModel):
    total_blocks: int
    saved_total_block_count: int
    calculated_block_cost: float
    contained_material_cost: float
    saved_material_cost: float
    cost_delta: float
    total_weight: float
    total_volume_voxels: int
    center_of_mass: list[float]
    bounds_min: list[float]
    bounds_max: list[float]
    dimensions: list[float]
    unmapped_guid_count: int
    unmapped_guids: list[str]
    by_category: list[CategoryBreakdownRow]
    by_material: list[MaterialBreakdownRow]


class ConstructTopComponentRow(BaseModel):
    display_name: str
    class_name: str
    count: int


class ConstructSubsystems(BaseModel):
    counts: dict[str, int] = Field(default_factory=dict)
    top_components: list[ConstructTopComponentRow] = Field(default_factory=list)


class ConstructEntry(BaseModel):
    index: int
    parent_index: int | None
    name: str
    item_guid: str | None
    persistent_index: int
    block_count: int
    local_position: list[float]
    local_rotation: list[float]
    subsystems: ConstructSubsystems | None = None


class InstancesPayload(BaseModel):
    count: int
    centers: list[float]
    anchors: list[float]
    extents: list[float]
    quaternions: list[float]
    paint_colors: list[float]
    lod_colors: list[float]
    category_colors: list[float]
    armour_colors: list[float]
    mesh_palette: list[str | None]
    mesh_indices: list[int]
    construct_indices: list[int]
    block_indices: list[int]
    instance_indices: list[int] | None = None
    occluded_flags: list[int] | None = None


class BlueprintSceneResponse(BaseModel):
    blueprint_id: str
    name: str
    source_path: str | None
    game_version: str | None
    summary: BlueprintSummary
    palette: list[list[float]]
    constructs: list[ConstructEntry]
    instances: InstancesPayload
    source_kind: str = "constructable"


class BlockFlags(BaseModel):
    water_tight: bool
    structural_component: bool
    explosion_on_death: int
    flammability: float
    armour_for_heat_and_hesh: bool


class AttachDirections(BaseModel):
    up: bool
    down: bool
    left: bool
    right: bool
    forwards: bool
    back: bool


class BlockDetailResponse(BaseModel):
    construct_index: int
    construct_name: str
    block_index: int
    block_id: int
    guid: str | None
    mesh_guid: str | None
    display_name: str
    raw_name: str
    category: str
    category_label: str
    material_group: str
    local_position: list[int]
    world_center: list[float]
    rotation_index: int
    color_index: int
    size_neg: list[int]
    size_pos: list[int]
    voxel_count: int
    cost: float
    weight: float
    health: float
    armour_class: float
    flags: BlockFlags
    attach_directions: AttachDirections
    mapped: bool
    class_name: str = ""
    roles: list[str] = Field(default_factory=list)
    mirror_lateral_guid: str | None = None
    mirror_vertical_guid: str | None = None
    has_block_data: bool = False
    block_data_bytes: int = 0
    string_data: list[str] = Field(default_factory=list)
    block_data_tlv: dict[str, Any] | None = None


class DiffRequest(BaseModel):
    base_path: str | None = None
    target_path: str | None = None
    base_blueprint_id: str | None = None
    target_blueprint_id: str | None = None
    align_origin: bool = True
    include_instances: bool = True


class DiffBlueprintRef(BaseModel):
    blueprint_id: str
    name: str
    source_path: str | None
    game_version: str | None


class DiffAlignment(BaseModel):
    enabled: bool
    applied_offset: list[int]
    match_count_unaligned: int
    match_count_aligned: int


class CategoryDeltaRow(BaseModel):
    name: str
    label: str
    count_a: int
    count_b: int
    count_delta: int
    cost_delta: float
    weight_delta: float


class MaterialDeltaRow(BaseModel):
    name: str
    count_a: int
    count_b: int
    count_delta: int
    cost_delta: float
    weight_delta: float


class ItemDeltaRow(BaseModel):
    guid: str
    display_name: str
    category_label: str
    count_a: int
    count_b: int
    count_delta: int
    cost_delta: float
    weight_delta: float


class ConstructDiffRow(BaseModel):
    diff_construct_index: int
    parent_diff_construct_index: int | None
    status: str
    name_a: str | None
    name_b: str | None
    construct_index_a: int | None
    construct_index_b: int | None
    block_count_a: int
    block_count_b: int
    block_count_delta: int
    added_blocks: int
    removed_blocks: int
    modified_blocks: int
    unchanged_blocks: int
    mount_shift: list[float]


class DiffSummary(BaseModel):
    added_blocks: int
    removed_blocks: int
    modified_blocks: int
    unchanged_blocks: int
    total_blocks_a: int
    total_blocks_b: int
    total_blocks_delta: int
    calculated_cost_a: float
    calculated_cost_b: float
    calculated_cost_delta: float
    saved_cost_a: float
    saved_cost_b: float
    saved_cost_delta: float
    contained_cost_a: float
    contained_cost_b: float
    contained_cost_delta: float
    weight_a: float
    weight_b: float
    weight_delta: float
    volume_voxels_a: int
    volume_voxels_b: int
    volume_voxels_delta: int
    center_of_mass_a: list[float]
    center_of_mass_b: list[float]
    center_of_mass_delta: list[float]
    center_of_mass_shift_m: float
    dimensions_a: list[float]
    dimensions_b: list[float]
    bounds_min: list[float]
    bounds_max: list[float]
    category_deltas: list[CategoryDeltaRow]
    material_deltas: list[MaterialDeltaRow]
    item_deltas: list[ItemDeltaRow]
    construct_diffs: list[ConstructDiffRow]


class DiffConstructEntry(BaseModel):
    index: int
    parent_index: int | None
    name: str
    diff_status: str
    block_count: int
    world_position: list[float] | None = None
    world_rotation: list[float] | None = None


class DiffInstancesPayload(InstancesPayload):
    diff_colors: list[float]
    diff_statuses: list[int]


class DiffSceneResponse(BaseModel):
    diff_id: str
    base: DiffBlueprintRef
    target: DiffBlueprintRef
    alignment: DiffAlignment
    summary: DiffSummary
    constructs: list[DiffConstructEntry]
    instances: DiffInstancesPayload


class DiffBlockDetailResponse(BaseModel):
    diff_id: str
    instance_index: int
    status: str
    construct_name: str
    aligned_position: list[int]
    change_reasons: list[str]
    base_block: BlockDetailResponse | None
    target_block: BlockDetailResponse | None


class LintRequest(BaseModel):
    path: str | None = None
    blueprint_id: str | None = None
    include_surrounding_armor: bool = True
    armor_targets: list[str] = Field(default_factory=lambda: ["heart", "volatile"])
    enable_armor_rules: bool = True
    enable_volatility_rules: bool = True
    enable_structural_rules: bool = True
    enable_geometry_rules: bool = True
    min_armor_m: int = 2
    min_armor_ac: float = 30.0
    min_chokepoint_blocks: int = 25
    min_chokepoint_pct: float = 5.0
    include_instances: bool = True


class LintOptionsResponse(BaseModel):
    include_surrounding_armor: bool
    armor_targets: list[str]
    enable_armor_rules: bool
    enable_volatility_rules: bool
    enable_structural_rules: bool
    enable_geometry_rules: bool = True
    min_armor_m: int
    min_armor_ac: float
    min_chokepoint_blocks: int
    min_chokepoint_pct: float


class ArmorLayer(BaseModel):
    kind: str
    label: str
    thickness_m: int
    max_ac: float


class ArmorRayProfile(BaseModel):
    axis: str
    label: str
    direction: list[int]
    solid_armor_m: int
    internal_blocks_m: int
    air_gap_m: int
    max_ac: float
    exposed: bool
    layers: list[ArmorLayer]
    profile_text: str


class LintRuleCountRow(BaseModel):
    rule_id: str
    rule_group: str
    severity: str
    count: int


class LintAuditedCounts(BaseModel):
    heart: int
    volatile: int
    weapons: int
    engines: int


class LintSummary(BaseModel):
    total_blocks: int
    total_findings: int
    returned_findings: int
    truncated_findings_count: int
    critical_count: int
    warning_count: int
    info_count: int
    healthy_blocks: int
    flagged_blocks: int
    by_rule: list[LintRuleCountRow]
    audited_counts: LintAuditedCounts
    main_component_blocks: int
    floating_island_count: int
    chokepoint_count: int
    bounds_min: list[float]
    bounds_max: list[float]
    center_of_mass: list[float]
    dimensions: list[float]
    geometry_rules_available: bool = False


class LintFinding(BaseModel):
    finding_id: str
    rule_id: str
    rule_group: str
    severity: str
    severity_code: int
    title: str
    message: str
    caveat: str | None
    instance_index: int
    construct_index: int
    construct_name: str
    block_index: int
    block_name: str
    category_label: str
    local_position: list[int]
    world_center: list[float]
    related_instance_indices: list[int]
    armor_profile: dict[str, ArmorRayProfile] | None
    detached_count: int | None
    detached_pct: float | None
    suggested_blr: int | None = None
    suggested_guid: str | None = None


class LintInstancesPayload(InstancesPayload):
    lint_severities: list[int]
    lint_colors: list[float]


class LintSceneResponse(BaseModel):
    lint_id: str
    blueprint_id: str
    name: str
    source_path: str | None
    game_version: str | None
    options: LintOptionsResponse
    summary: LintSummary
    findings: list[LintFinding]
    constructs: list[ConstructEntry]
    instances: LintInstancesPayload


class LintBlockDetailResponse(BaseModel):
    lint_id: str
    instance_index: int
    severity: str
    severity_code: int
    block: BlockDetailResponse
    findings: list[LintFinding]
    armor_profile: dict[str, ArmorRayProfile] | None


class PaletteItem(BaseModel):
    guid: str
    display_name: str
    category: str
    category_label: str
    material_group: str
    cost: float
    weight: float
    health: float
    armour_class: float
    size_neg: list[int]
    size_pos: list[int]
    extents: list[float]
    mesh_guid: str | None
    lod_color: list[float]
    mirror_lateral_guid: str | None
    mirror_vertical_guid: str | None
    roles: list[str] = Field(default_factory=list)


class PaletteCategoryRow(BaseModel):
    name: str
    label: str
    count: int = 0


class PaletteResponse(BaseModel):
    items: list[PaletteItem]
    total_matched: int = 0
    categories: list[PaletteCategoryRow]
    materials: list[str] = Field(default_factory=list)
    refit_materials: list[str]


class EditorOpenRequest(BaseModel):
    path: str | None = None
    blueprint_id: str | None = None
    prefab_id: str | None = None
    blank: bool = False
    name: str | None = None
    include_instances: bool = True


class EditorOpRequest(BaseModel):
    op: dict[str, Any]
    include_instances: bool = True
    response_mode: Literal["full", "delta"] = "full"


class EditorUndoRedoRequest(BaseModel):
    include_instances: bool = True
    response_mode: Literal["full", "delta"] = "full"


class EditorDiffRequest(BaseModel):
    align_origin: bool = False
    include_instances: bool = True


class EditorLintRequest(BaseModel):
    include_surrounding_armor: bool = True
    armor_targets: list[str] = Field(default_factory=lambda: ["heart", "volatile"])
    enable_armor_rules: bool = True
    enable_volatility_rules: bool = True
    enable_structural_rules: bool = True
    enable_geometry_rules: bool = True
    min_armor_m: int = 2
    min_armor_ac: float = 30.0
    min_chokepoint_blocks: int = 25
    min_chokepoint_pct: float = 5.0
    include_instances: bool = True


class SymmetryAuditRequest(BaseModel):
    construct_index: Any = 0
    plane_x: Any = 0.0
    region: Any = None
    check_color: Any = False
    include_decorations: Any = False
    generate_sync_plan: Any = False
    source_side: Any = "positive"
    include_color: Any = True


class SymmetrySyncRequest(BaseModel):
    construct_index: Any = 0
    plane_x: Any = 0.0
    source_side: Any = "positive"
    region: Any = None
    include_color: Any = True
    include_decorations: Any = False
    include_instances: bool = True
    response_mode: Literal["full", "delta"] = "delta"


class OptimizeBeamsRequest(BaseModel):
    construct_index: Any = 0
    region: Any = None
    preserve_paint: Any = True
    apply: Any = False
    include_instances: bool = True
    response_mode: Literal["full", "delta"] = "delta"


class PlacePrefabRequest(BaseModel):
    prefab_id: str | None = None
    path: str | None = None
    construct_index: Any = 0
    position: Any = Field(default_factory=lambda: [0, 0, 0])
    yaw: Any = None
    rotation_index: Any = None
    mirror_x: Any = False
    mode: Any = "auto"
    collision_mode: Any = "error"
    preserve_block_data: Any = True
    include_instances: bool = True
    response_mode: Literal["full", "delta"] = "delta"


class TurretSweepRequest(BaseModel):
    construct_index: int | bool
    min_angle_deg: float = 0.0
    max_angle_deg: float = 360.0
    step_deg: float = 5.0
    axis: list[float] = Field(default_factory=lambda: [0.0, 1.0, 0.0])
    include_descendants: bool = True
    include_siblings: bool = True
    mount_clearance_radius_m: float = 1.0
    include_decorations: bool = False


class ArmorRaytraceRequest(BaseModel):
    mode: str = "single"
    origin: Any = None
    direction: Any = None
    max_distance: Any = 500.0
    azimuth_deg: Any = 90.0
    elevation_deg: Any = 0.0
    target_roles: Any = Field(default_factory=lambda: ["heart", "volatile"])
    grid_step: Any = 1
    max_rays: Any = 128
    include_subconstructs: bool = True
    include_decorations: bool = False


class EditorSaveCopyRequest(BaseModel):
    filename: str
    target_dir: str | None = None


class EditorSaveCopyResponse(BaseModel):
    saved_path: str
    size_bytes: int
    name: str


class PrefabInspectRequest(BaseModel):
    path: str | None = None
    prefab_id: str | None = None
    include_preview: bool = False


class PrefabCreateRequest(BaseModel):
    workspace_id: str | None = None
    blueprint_id: str | None = None
    path: str | None = None
    name: str
    mode: str = "region"
    # `int | bool` / `list[int | bool]` keep JSON booleans intact so the core can
    # reject them with 400 instead of letting Pydantic coerce True -> 1.
    construct_index: int | bool = 0
    min_pos: list[int | bool] | None = None
    max_pos: list[int | bool] | None = None
    include_child_subconstructs: bool = True
    color_mode: str = "preserve_bci"
    boundary_mode: str = "anchor"
    save_target: str = "session"
    filename: str | None = None
    profile: str | None = None


class EditorLastOp(BaseModel):
    type: str
    label: str
    mode: str | None = None
    prefab_name: str | None = None
    placed: int = 0
    deleted: int = 0
    changed: int = 0
    skipped: int = 0
    moved_with_block_data: int | None = None
    copied_with_block_data: int | None = None
    stamped_blocks: int | None = None
    attached_subconstructs: int | None = None
    attached_subconstruct_blocks: int | None = None
    attached_construct_indices: list[int] | None = None
    block_data_preserved: int | None = None
    block_data_preserved_count: int | None = None
    block_data_warning_count: int | None = None
    warning: str | None = None


class EditorWorkspaceResponse(BaseModel):
    workspace_id: str
    name: str
    source_path: str | None
    revision: int
    dirty: bool
    can_undo: bool
    can_redo: bool
    undo_depth: int
    redo_depth: int
    last_op: EditorLastOp | None = None
    response_mode: Literal["full", "delta"] = "full"
    scene: BlueprintSceneResponse | None = None
    summary: BlueprintSummary | None = None
    constructs: list[ConstructEntry] | None = None
    patch: dict[str, Any] | None = None
    source_kind: str = "constructable"


class AppState:
    def __init__(self, settings: Settings, catalog: Catalog | None = None) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._catalog: Catalog | None = catalog
        self._catalog_generation: int = 0
        self._blueprints: OrderedDict[str, LoadedBlueprint] = OrderedDict()
        self._diffs: OrderedDict[str, LoadedDiff] = OrderedDict()
        self._lints: OrderedDict[str, LoadedLint] = OrderedDict()
        self._workspaces: OrderedDict[str, BlueprintWorkspace] = OrderedDict()
        self._blueprint_source_kinds: OrderedDict[str, str] = OrderedDict()
        self._workspace_source_kinds: OrderedDict[str, str] = OrderedDict()
        self.prefab_store = PrefabStore()

    def get_catalog(self) -> Catalog:
        with self._lock:
            if self._catalog is None:
                self._catalog = load_or_build_catalog(self.settings, force_rebuild=False)
            return self._catalog

    def get_catalog_with_generation(self) -> tuple[Catalog, int]:
        with self._lock:
            if self._catalog is None:
                self._catalog = load_or_build_catalog(self.settings, force_rebuild=False)
            return self._catalog, self._catalog_generation

    def rebuild_catalog(self) -> Catalog:
        new_catalog = load_or_build_catalog(self.settings, force_rebuild=True)
        with self._lock:
            self._catalog = new_catalog
            self._catalog_generation += 1
            # Invalidate cached blueprints, diffs, lints, workspaces, and meshes after swapping catalog under lock
            self._blueprints.clear()
            self._diffs.clear()
            self._lints.clear()
            self._workspaces.clear()
            self._blueprint_source_kinds.clear()
            self._workspace_source_kinds.clear()
            clear_mesh_cache()
            return self._catalog

    def cache_blueprint(self, loaded: LoadedBlueprint, *, generation: int | None = None) -> None:
        with self._lock:
            if generation is not None and generation != self._catalog_generation:
                return
            self._blueprints[loaded.blueprint_id] = loaded
            self._blueprints.move_to_end(loaded.blueprint_id)
            while len(self._blueprints) > MAX_CACHED_BLUEPRINTS:
                self._blueprints.popitem(last=False)

    def get_blueprint(self, blueprint_id: str) -> LoadedBlueprint | None:
        with self._lock:
            loaded = self._blueprints.get(blueprint_id)
            if loaded is not None:
                self._blueprints.move_to_end(blueprint_id)
                return loaded
            workspaces = list(self._workspaces.values())
        # Resolve active Tier 4 workspace blueprints outside AppState._lock so lazy parse never blocks other requests.
        for ws in workspaces:
            if ws.current_blueprint_id == blueprint_id or ws.owns_current_blueprint_id(blueprint_id):
                return ws.current_loaded
            if ws.original_loaded.blueprint_id == blueprint_id:
                return ws.original_loaded
        return None

    def get_blueprint_strict(self, blueprint_id: str) -> LoadedBlueprint | None:
        """Resolve a cached blueprint or an exact current/original workspace blueprint ID (never stale revisions)."""
        with self._lock:
            loaded = self._blueprints.get(blueprint_id)
            if loaded is not None:
                self._blueprints.move_to_end(blueprint_id)
                return loaded
            workspaces = list(self._workspaces.values())
        for ws in workspaces:
            if ws.current_blueprint_id == blueprint_id:
                return ws.current_loaded
            if ws.original_loaded.blueprint_id == blueprint_id:
                return ws.original_loaded
        return None

    def get_block_detail(
        self,
        blueprint_id: str,
        construct_index: int,
        block_index: int,
        *,
        include_block_data_tlv: bool = False,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Fast O(1) block lookup (checks live workspace slots before cached LoadedBlueprints)."""
        with self._lock:
            workspaces = list(self._workspaces.values())
            loaded = self._blueprints.get(blueprint_id)
            if loaded is not None:
                self._blueprints.move_to_end(blueprint_id)
        for ws in workspaces:
            if ws.owns_current_blueprint_id(blueprint_id):
                if include_block_data_tlv:
                    detail, raw_body = ws.get_block_with_raw_data(construct_index, block_index)
                    if detail is not None:
                        detail = dict(detail)
                        detail["block_data_tlv"] = parse_block_data_tlv(raw_body) if raw_body is not None else None
                else:
                    detail = ws.get_block(construct_index, block_index)
                return True, detail
        if loaded is not None:
            detail = loaded.get_block(construct_index, block_index)
            if detail is not None and include_block_data_tlv:
                raw_body = loaded.get_block_data_map(construct_index).get(block_index)
                detail = dict(detail)
                detail["block_data_tlv"] = parse_block_data_tlv(raw_body) if raw_body is not None else None
            return True, detail
        for ws in workspaces:
            if ws.original_loaded.blueprint_id == blueprint_id:
                detail = ws.original_loaded.get_block(construct_index, block_index)
                if detail is not None and include_block_data_tlv:
                    raw_body = ws.original_loaded.get_block_data_map(construct_index).get(block_index)
                    detail = dict(detail)
                    detail["block_data_tlv"] = parse_block_data_tlv(raw_body) if raw_body is not None else None
                return True, detail
        return False, None

    def cache_diff(self, loaded: LoadedDiff, *, generation: int | None = None) -> None:
        with self._lock:
            if generation is not None and generation != self._catalog_generation:
                return
            self._diffs[loaded.diff_id] = loaded
            self._diffs.move_to_end(loaded.diff_id)
            while len(self._diffs) > MAX_CACHED_DIFFS:
                self._diffs.popitem(last=False)

    def get_diff(self, diff_id: str) -> LoadedDiff | None:
        with self._lock:
            loaded = self._diffs.get(diff_id)
            if loaded is not None:
                self._diffs.move_to_end(diff_id)
            return loaded

    def cache_lint(self, loaded: LoadedLint, *, generation: int | None = None) -> None:
        with self._lock:
            if generation is not None and generation != self._catalog_generation:
                return
            self._lints[loaded.lint_id] = loaded
            self._lints.move_to_end(loaded.lint_id)
            while len(self._lints) > MAX_CACHED_LINTS:
                self._lints.popitem(last=False)

    def get_lint(self, lint_id: str) -> LoadedLint | None:
        with self._lock:
            loaded = self._lints.get(lint_id)
            if loaded is not None:
                self._lints.move_to_end(lint_id)
            return loaded

    def cache_workspace(self, workspace: BlueprintWorkspace, *, generation: int | None = None) -> bool:
        with self._lock:
            if generation is not None and generation != self._catalog_generation:
                return False
            self._workspaces[workspace.workspace_id] = workspace
            self._workspaces.move_to_end(workspace.workspace_id)
            while len(self._workspaces) > MAX_CACHED_WORKSPACES:
                self._workspaces.popitem(last=False)
            return True

    def get_workspace(self, workspace_id: str) -> BlueprintWorkspace | None:
        with self._lock:
            workspace = self._workspaces.get(workspace_id)
            if workspace is not None:
                self._workspaces.move_to_end(workspace_id)
            return workspace

    def get_workspace_with_generation(self, workspace_id: str) -> tuple[BlueprintWorkspace | None, int]:
        with self._lock:
            workspace = self._workspaces.get(workspace_id)
            if workspace is not None:
                self._workspaces.move_to_end(workspace_id)
            return workspace, self._catalog_generation

    def set_blueprint_source_kind(self, blueprint_id: str, source_kind: str) -> None:
        """Record how a cached blueprint was opened (bounded LRU, default 'constructable')."""
        with self._lock:
            self._blueprint_source_kinds[blueprint_id] = source_kind
            self._blueprint_source_kinds.move_to_end(blueprint_id)
            while len(self._blueprint_source_kinds) > MAX_BLUEPRINT_SOURCE_KINDS:
                self._blueprint_source_kinds.popitem(last=False)

    def get_blueprint_source_kind(self, blueprint_id: str) -> str:
        with self._lock:
            return self._blueprint_source_kinds.get(blueprint_id, "constructable")

    def set_workspace_source_kind(self, workspace_id: str, source_kind: str) -> None:
        """Record how a cached workspace was opened (bounded LRU, default 'constructable')."""
        with self._lock:
            self._workspace_source_kinds[workspace_id] = source_kind
            self._workspace_source_kinds.move_to_end(workspace_id)
            while len(self._workspace_source_kinds) > MAX_WORKSPACE_SOURCE_KINDS:
                self._workspace_source_kinds.popitem(last=False)

    def get_workspace_source_kind(self, workspace_id: str) -> str:
        with self._lock:
            return self._workspace_source_kinds.get(workspace_id, "constructable")

    def allowed_blueprint_roots(self) -> list[str]:
        allowed_roots: list[str] = []
        for base_dir in self.settings.blueprint_dirs:
            if not base_dir or not base_dir.exists():
                continue
            allowed_roots.append(os.path.realpath(str(base_dir)))
            # Also allow immediate symlinked subdirectories (e.g. Player Profiles -> Windows Docs)
            try:
                for child in base_dir.iterdir():
                    is_link = child.is_symlink() or (hasattr(child, "is_junction") and child.is_junction())
                    if is_link and child.is_dir():
                        allowed_roots.append(os.path.realpath(str(child)))
            except OSError:
                pass
        return allowed_roots

    def is_allowed_blueprint_dir(self, target_dir: Path) -> bool:
        raw_str = str(target_dir)
        if "\x00" in raw_str:
            return False
        try:
            real_target = os.path.realpath(raw_str)
        except (OSError, ValueError):
            return False
        for real_base in self.allowed_blueprint_roots():
            try:
                if os.path.commonpath([real_base, real_target]) == real_base:
                    return True
            except ValueError:
                continue
        return False

    def is_allowed_blueprint_path(self, target: Path) -> bool:
        raw_str = str(target)
        if "\x00" in raw_str:
            return False
        if target.suffix.lower() not in ALLOWED_BLUEPRINT_EXTENSIONS:
            return False
        try:
            real_target = os.path.realpath(raw_str)
        except (OSError, ValueError):
            return False
        if Path(real_target).suffix.lower() not in ALLOWED_BLUEPRINT_EXTENSIONS:
            return False
        for real_base in self.allowed_blueprint_roots():
            try:
                if os.path.commonpath([real_base, real_target]) == real_base:
                    return True
            except ValueError:
                continue
        return False

    def _read_only_prefab_roots(self) -> list[tuple[Path, str]]:
        """(root, kind) read-only prefab roots, mirroring config discovery (direct extra-mod Prefab Blocks win over children)."""
        streaming = self.settings.game_dir / "From_The_Depths_Data" / "StreamingAssets"
        roots: list[tuple[Path, str]] = [(streaming / "DefaultPrefabs", "default_prefab")]

        def _children(directory: Path) -> list[Path]:
            try:
                return sorted(directory.iterdir())
            except OSError:
                return []

        game_mods = streaming / "Mods"
        if game_mods.is_dir():
            roots += [(child / "Prefab Blocks", "mod_prefab") for child in _children(game_mods) if child.is_dir()]
        for extra_dir in self.settings.resolved_extra_mod_dirs():
            if not extra_dir:
                continue
            direct = extra_dir / "Prefab Blocks"
            if direct.is_dir():
                roots.append((direct, "mod_prefab"))
                continue
            roots += [(child / "Prefab Blocks", "mod_prefab") for child in _children(extra_dir) if child.is_dir()]
        return roots

    def allowed_prefab_read_roots(self) -> list[str]:
        """Realpaths of existing read-only prefab roots (game DefaultPrefabs and mod Prefab Blocks)."""
        roots: list[str] = []
        seen: set[str] = set()
        for candidate, _kind in self._read_only_prefab_roots():
            try:
                if not candidate.is_dir():
                    continue
                real = os.path.realpath(str(candidate))
            except OSError:
                continue
            if real not in seen:
                seen.add(real)
                roots.append(real)
        return roots

    def is_allowed_prefab_read_path(self, target: Path) -> bool:
        """Read containment: blueprint_dirs roots plus the read-only game/mod prefab roots."""
        raw_str = str(target)
        if "\x00" in raw_str:
            return False
        if target.suffix.lower() not in ALLOWED_BLUEPRINT_EXTENSIONS:
            return False
        try:
            real_target = os.path.realpath(raw_str)
        except (OSError, ValueError):
            return False
        if Path(real_target).suffix.lower() not in ALLOWED_BLUEPRINT_EXTENSIONS:
            return False
        for real_base in [*self.allowed_blueprint_roots(), *self.allowed_prefab_read_roots()]:
            try:
                if os.path.commonpath([real_base, real_target]) == real_base:
                    return True
            except ValueError:
                continue
        return False


_WINDOWS_RESERVED_STEMS: frozenset[str] = frozenset({
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
})


def _sanitize_download_headers(raw_name: str) -> str:
    """Build an RFC 6266 / RFC 5987 safe Content-Disposition header (ASCII fallback + UTF-8 filename*)."""
    utf8_clean = re.sub(r'[\x00-\x1f\x7f"\\/:*?<>|;]+', "_", raw_name).strip(" ._")
    if not utf8_clean:
        utf8_clean = "blueprint"
    if len(utf8_clean) > 120:
        utf8_clean = utf8_clean[:120].rstrip(" ._") or "blueprint"
    if not utf8_clean.lower().endswith(".blueprint"):
        utf8_clean += ".blueprint"

    ascii_clean = re.sub(r"[^A-Za-z0-9._ -]+", "_", utf8_clean).strip(" ._")
    if not ascii_clean or ascii_clean.lower() == ".blueprint":
        ascii_clean = "blueprint.blueprint"
    elif not ascii_clean.lower().endswith(".blueprint"):
        ascii_clean += ".blueprint"

    encoded_utf8 = quote(utf8_clean, safe="")
    return f'attachment; filename="{ascii_clean}"; filename*=UTF-8\'\'{encoded_utf8}'


def _validate_save_copy_filename(raw_filename: str) -> str:
    if not isinstance(raw_filename, str):
        raise HTTPException(status_code=400, detail="Filename must be a string.")
    if "\x00" in raw_filename or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_filename):
        raise HTTPException(status_code=400, detail="Filename must not contain control characters or NUL bytes.")
    if "/" in raw_filename or "\\" in raw_filename:
        raise HTTPException(status_code=400, detail="Filename must not contain path separators.")
    if ".." in raw_filename:
        raise HTTPException(status_code=400, detail="Filename must not contain '..'.")
    if re.search(r'[<>:"|?*]', raw_filename):
        raise HTTPException(status_code=400, detail='Filename must not contain invalid characters (< > : " | ? *).')
    cleaned = raw_filename.strip()
    if not cleaned or cleaned.startswith("."):
        raise HTTPException(status_code=400, detail="Filename must not be empty or start with a dot.")
    if not cleaned.lower().endswith(".blueprint"):
        cleaned = cleaned.rstrip(".") + ".blueprint"
    if ".." in cleaned:
        raise HTTPException(status_code=400, detail="Filename must not contain '..'.")
    stem = cleaned[:-len(".blueprint")].strip(" .")
    if not stem:
        raise HTTPException(status_code=400, detail="Filename stem must not be empty.")
    first_segment = stem.split(".", 1)[0].strip().lower()
    if stem.lower() in _WINDOWS_RESERVED_STEMS or first_segment in _WINDOWS_RESERVED_STEMS:
        raise HTTPException(status_code=400, detail=f"Filename uses a reserved system name: {stem}")
    if len(cleaned) > 200 or len(cleaned.encode("utf-8")) > 255:
        raise HTTPException(status_code=400, detail="Filename exceeds maximum allowed length.")
    return cleaned


def _resolve_save_copy_dir(state: AppState, raw_target_dir: str | None) -> Path:
    if raw_target_dir is not None:
        if not raw_target_dir.strip():
            raise HTTPException(status_code=400, detail="target_dir must not be empty.")
        candidate = Path(raw_target_dir)
        if not state.is_allowed_blueprint_dir(candidate):
            raise HTTPException(
                status_code=403,
                detail="target_dir must be inside configured blueprint directories.",
            )
        real_dir = Path(os.path.realpath(str(candidate)))
        if not real_dir.exists() or not real_dir.is_dir():
            raise HTTPException(status_code=404, detail=f"Target directory not found: {raw_target_dir}")
        return real_dir

    for base_dir in state.settings.blueprint_dirs:
        if not base_dir or not base_dir.exists() or not base_dir.is_dir():
            continue
        real_dir = Path(os.path.realpath(str(base_dir)))
        if os.access(str(real_dir), os.W_OK):
            return real_dir
    raise HTTPException(status_code=400, detail="No writable blueprint directory is configured.")


def _resolve_prefab_save_dir(state: AppState, save_target: str, profile: str | None) -> tuple[Path, str]:
    """Resolve ``(dest_dir, profile_name)`` for a prefab/subobject save inside writable blueprint_dirs.

    Only user `Player Profiles/<profile>/(PrefabsVersion2|SubObjectsVersion2)` folders are ever
    writable targets; game `DefaultPrefabs`, `Mods`, and `extra_mod_dirs` stay read-only.
    """
    if not isinstance(save_target, str):
        raise HTTPException(status_code=400, detail="save_target must be a string.")
    normalized = save_target.strip().lower()
    folder_name = {"prefabs": "PrefabsVersion2", "subobjects": "SubObjectsVersion2"}.get(normalized)
    if folder_name is None:
        raise HTTPException(status_code=400, detail="save_target must be 'prefabs' or 'subobjects'.")

    if profile is not None:
        if not isinstance(profile, str):
            raise HTTPException(status_code=400, detail="profile must be a string.")
        cleaned = profile.strip()
        if (
            not cleaned
            or "\x00" in profile
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in profile)
            or "/" in cleaned
            or "\\" in cleaned
            or ":" in cleaned
            or any(ch in cleaned for ch in '<>"|?*')
            or ".." in cleaned
            or cleaned.startswith(".")
        ):
            raise HTTPException(
                status_code=400,
                detail="profile must be a plain profile folder name (no separators, drive letters, '..', control chars, or leading dot).",
            )
        found: Path | None = None
        for base_dir in state.settings.blueprint_dirs:
            if not base_dir or not base_dir.exists() or not base_dir.is_dir():
                continue
            candidate = Path(os.path.realpath(str(base_dir))) / "Player Profiles" / cleaned
            if candidate.is_dir():
                found = candidate
                break
        if found is None:
            raise HTTPException(status_code=404, detail=f"Player profile not found: {cleaned}")
        profile_dir = found
        if not state.is_allowed_blueprint_dir(profile_dir):
            raise HTTPException(status_code=403, detail="Resolved profile directory escapes configured blueprint directories.")
        if not os.access(str(profile_dir), os.W_OK):
            raise HTTPException(status_code=400, detail=f"Profile directory is not writable: {cleaned}")
        profile_name = profile_dir.name
    else:
        candidates: list[Path] = []
        for base_dir in state.settings.blueprint_dirs:
            if not base_dir or not base_dir.exists() or not base_dir.is_dir():
                continue
            profiles_root = Path(os.path.realpath(str(base_dir))) / "Player Profiles"
            if not profiles_root.is_dir():
                continue
            try:
                children = sorted(profiles_root.iterdir())
            except OSError:
                continue
            for child in children:
                if child.is_dir() and state.is_allowed_blueprint_dir(child) and os.access(str(child), os.W_OK):
                    candidates.append(child)
        if not candidates:
            raise HTTPException(status_code=400, detail="No writable player profile directory is configured.")
        preferred = next((cand for cand in candidates if (cand / folder_name).is_dir()), None)
        profile_dir = preferred if preferred is not None else candidates[0]
        profile_name = profile_dir.name

    if not state.is_allowed_blueprint_dir(profile_dir):
        raise HTTPException(status_code=403, detail="Resolved profile directory escapes configured blueprint directories.")
    dest_dir = profile_dir / folder_name
    try:
        dest_dir.mkdir(exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create prefab save directory: {exc}") from exc
    real_dest = Path(os.path.realpath(str(dest_dir)))
    inside_roots = False
    for real_base in state.allowed_blueprint_roots():
        try:
            if os.path.commonpath([real_base, str(real_dest)]) == real_base:
                inside_roots = True
                break
        except ValueError:
            continue
    if not inside_roots:
        raise HTTPException(status_code=403, detail="Prefab save directory must stay inside configured blueprint directories.")
    if not os.access(str(real_dest), os.W_OK):
        raise HTTPException(status_code=400, detail="Prefab save directory is not writable.")
    return real_dest, profile_name


def _write_bytes_exclusive(
    state: AppState,
    target_dir: Path,
    safe_filename: str,
    raw_bytes: bytes,
) -> dict[str, Any]:
    """Atomically write bytes with ``O_WRONLY|O_CREAT|O_EXCL`` (never overwrites) inside blueprint_dirs."""
    if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Payload exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
        )
    filename = _validate_save_copy_filename(safe_filename)
    if not state.is_allowed_blueprint_dir(target_dir):
        raise HTTPException(
            status_code=403,
            detail="Destination path must be inside configured blueprint directories.",
        )
    dest = target_dir / filename
    if not state.is_allowed_blueprint_path(dest):
        raise HTTPException(
            status_code=403,
            detail="Destination path must be inside configured blueprint directories.",
        )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    dir_fd: int | None = None
    try:
        if hasattr(os, "O_DIRECTORY"):
            dir_flags = os.O_RDONLY | os.O_DIRECTORY
            if hasattr(os, "O_NOFOLLOW"):
                dir_flags |= os.O_NOFOLLOW
            dir_fd = os.open(str(target_dir), dir_flags)
            fd = os.open(filename, flags, 0o644, dir_fd=dir_fd)
        else:
            fd = os.open(str(dest), flags, 0o644)
    except FileExistsError as exc:
        raise HTTPException(
            status_code=409,
            detail=f"Destination file already exists and will not be overwritten: {filename}",
        ) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create blueprint copy: {exc}") from exc
    finally:
        if dir_fd is not None:
            try:
                os.close(dir_fd)
            except OSError:
                pass
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw_bytes)
    except OSError as exc:
        try:
            os.unlink(str(dest))
        except OSError:
            pass
        raise HTTPException(status_code=500, detail=f"Failed to write blueprint copy: {exc}") from exc
    return {
        "saved_path": os.path.realpath(str(dest)),
        "size_bytes": len(raw_bytes),
    }


def _write_save_copy(
    state: AppState,
    workspace: BlueprintWorkspace,
    filename: str,
    raw_target_dir: str | None = None,
) -> dict[str, Any]:
    """Atomically write a non-overwriting blueprint copy inside configured blueprint_dirs."""
    safe_filename = _validate_save_copy_filename(filename)
    target_dir = _resolve_save_copy_dir(state, raw_target_dir)
    raw_bytes = workspace.export_bytes()
    result = _write_bytes_exclusive(state, target_dir, safe_filename, raw_bytes)
    return {**result, "name": workspace.name}


def _infer_source_kind(state: AppState, real_path: Path) -> str:
    """Classify a resolved blueprint path as prefab/subobject/default/mod/constructable."""
    try:
        real_target = os.path.realpath(str(real_path))
    except (OSError, ValueError):
        return "constructable"

    def _inside(base: Path) -> bool:
        try:
            real_base = os.path.realpath(str(base))
        except (OSError, ValueError):
            return False
        try:
            return os.path.commonpath([real_base, real_target]) == real_base
        except ValueError:
            return False

    for base_dir in state.settings.blueprint_dirs:
        if not base_dir or not base_dir.exists() or not base_dir.is_dir():
            continue
        profiles_root = base_dir / "Player Profiles"
        if not profiles_root.is_dir():
            continue
        try:
            profile_dirs = sorted(profiles_root.iterdir())
        except OSError:
            continue
        for profile_dir in profile_dirs:
            if not profile_dir.is_dir():
                continue
            if _inside(profile_dir / "PrefabsVersion2"):
                return "prefab"
            if _inside(profile_dir / "SubObjectsVersion2"):
                return "subobject"

    for root, kind in state._read_only_prefab_roots():
        if _inside(root):
            return kind
    return "constructable"


def _load_prefab_from_session(state: AppState, prefab_id: str) -> tuple[LoadedBlueprint, str]:
    """Load an in-session prefab entry as a blueprint; returns ``(loaded, source_kind)``."""
    if not isinstance(prefab_id, str) or not prefab_id.strip() or "\x00" in prefab_id:
        raise HTTPException(status_code=400, detail="prefab_id must be a non-empty string without NUL bytes.")
    raw_bytes = state.prefab_store.get_bytes(prefab_id)
    entry = state.prefab_store.get_entry(prefab_id)
    if raw_bytes is None or entry is None:
        raise HTTPException(status_code=404, detail=f"Session prefab not found: {prefab_id}")
    if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Session prefab exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
        )
    try:
        data = json.loads(raw_bytes.decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("Prefab JSON root must be an object")
        cat, gen = state.get_catalog_with_generation()
        loaded = parse_blueprint_data(
            data,
            cat,
            source_path=None,
            name=data.get("Name") or entry.get("name") or prefab_id,
            blueprint_id=prefab_id,
            keep_raw=True,
            copy_raw=False,
        )
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError, OverflowError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid session prefab: {exc}") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read session prefab: {exc}") from exc
    source_kind = str(entry.get("source_kind") or "session")
    state.set_blueprint_source_kind(prefab_id, source_kind)
    state.cache_blueprint(loaded, generation=gen)
    return loaded, source_kind


def _reject_non_finite_json(token: str) -> Any:
    raise ValueError(f"Non-finite JSON constant not allowed: {token}")


def _parse_preview_int_pos(raw: Any) -> list[int]:
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) == 3:
            try:
                return [int(parts[0]), int(parts[1]), int(parts[2])]
            except ValueError:
                try:
                    vals = [float(p) for p in parts]
                    if all(math.isfinite(v) for v in vals):
                        return [int(round(v)) for v in vals]
                except (ValueError, OverflowError):
                    pass
    elif isinstance(raw, (list, tuple)) and len(raw) >= 3:
        if not any(isinstance(v, bool) for v in raw[:3]):
            try:
                vals = [float(v) for v in raw[:3]]
                if all(math.isfinite(v) for v in vals):
                    return [int(round(v)) for v in vals]
            except (TypeError, ValueError, OverflowError):
                pass
    elif isinstance(raw, dict):
        raw_vals = [raw.get(k, 0) for k in ("x", "y", "z")]
        if not any(isinstance(v, bool) for v in raw_vals):
            try:
                vals = [float(v) for v in raw_vals]
                if all(math.isfinite(v) for v in vals):
                    return [int(round(v)) for v in vals]
            except (TypeError, ValueError, OverflowError):
                pass
    return [0, 0, 0]


def _parse_preview_float_vec3(raw: Any) -> list[float]:
    if isinstance(raw, str):
        parts = raw.split(",")
        if len(parts) == 3:
            try:
                vals = [float(p) for p in parts]
                if all(math.isfinite(v) for v in vals):
                    return vals
            except ValueError:
                pass
    elif isinstance(raw, (list, tuple)) and len(raw) >= 3:
        if not any(isinstance(v, bool) for v in raw[:3]):
            try:
                vals = [float(v) for v in raw[:3]]
                if all(math.isfinite(v) for v in vals):
                    return vals
            except (TypeError, ValueError, OverflowError):
                pass
    elif isinstance(raw, dict):
        raw_vals = [raw.get(k, 0.0) for k in ("x", "y", "z")]
        if not any(isinstance(v, bool) for v in raw_vals):
            try:
                vals = [float(v) for v in raw_vals]
                if all(math.isfinite(v) for v in vals):
                    return vals
            except (TypeError, ValueError, OverflowError):
                pass
    return [0.0, 0.0, 0.0]


def _build_prefab_preview(
    data: dict[str, Any],
    catalog: Catalog,
    *,
    summary: dict[str, Any],
    max_blocks: int | None = None,
) -> dict[str, Any]:
    """Build a bounded 3D ghost-preview payload from parsed prefab JSON and catalog."""
    cap = MAX_PREFAB_PREVIEW_BLOCKS if max_blocks is None else max_blocks
    raw_item_dict = data.get("ItemDictionary")
    id_to_guid: dict[str, str] = {}
    if isinstance(raw_item_dict, dict):
        for k, v in raw_item_dict.items():
            if isinstance(v, str) and v.strip():
                id_to_guid[str(k)] = v.strip()

    emitted_count = 0
    construct_count = 0
    truncated = False
    mesh_guids: list[str] = []
    mesh_guids_seen: set[str] = set()

    def walk_node(node: dict[str, Any], depth: int = 0) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        nonlocal emitted_count, construct_count, truncated
        if depth > MAX_PREFAB_DEPTH:
            raise PrefabStampError(
                f"Prefab sub-construct nesting depth exceeds maximum of {MAX_PREFAB_DEPTH}."
            )
        construct_count += 1
        if construct_count > MAX_PREFAB_CONSTRUCTS:
            raise PrefabStampError(
                f"Prefab construct count exceeds maximum of {MAX_PREFAB_CONSTRUCTS}."
            )
        blocks_out: list[dict[str, Any]] = []
        block_ids = node.get("BlockIds") if isinstance(node.get("BlockIds"), list) else []
        blp_list = node.get("BLP") if isinstance(node.get("BLP"), list) else []
        blr_list = node.get("BLR") if isinstance(node.get("BLR"), list) else []

        for idx, raw_bid in enumerate(block_ids):
            if emitted_count >= cap:
                truncated = True
                break
            guid: str | None = None
            if raw_bid is not None and not isinstance(raw_bid, bool):
                guid = id_to_guid.get(str(raw_bid))
            pos = _parse_preview_int_pos(blp_list[idx] if idx < len(blp_list) else None)
            raw_blr = blr_list[idx] if idx < len(blr_list) else 0
            if isinstance(raw_blr, int) and not isinstance(raw_blr, bool) and 0 <= raw_blr < 24:
                rot = raw_blr
            else:
                rot = 0

            item = catalog.get(guid) if guid else None
            resolved_mesh_guid: str | None = None
            if item is not None:
                size_info = [
                    int(item.size_neg[0]) + int(item.size_pos[0]) + 1,
                    int(item.size_neg[1]) + int(item.size_pos[1]) + 1,
                    int(item.size_neg[2]) + int(item.size_pos[2]) + 1,
                ]
                local_center = [
                    float(item.local_center[0]),
                    float(item.local_center[1]),
                    float(item.local_center[2]),
                ]
                if item.mesh_guid:
                    mesh_rec = catalog.get_mesh(item.mesh_guid)
                    if mesh_rec is not None and mesh_rec.obj_path:
                        resolved_mesh_guid = item.mesh_guid
                        if resolved_mesh_guid not in mesh_guids_seen:
                            mesh_guids_seen.add(resolved_mesh_guid)
                            mesh_guids.append(resolved_mesh_guid)
            else:
                size_info = [1, 1, 1]
                local_center = [0.0, 0.0, 0.0]

            blocks_out.append(
                {
                    "guid": guid,
                    "mesh_guid": resolved_mesh_guid,
                    "position": pos,
                    "rotation_index": rot,
                    "size_info": size_info,
                    "local_center": local_center,
                }
            )
            emitted_count += 1

        scs_out: list[dict[str, Any]] = []
        raw_scs = node.get("SCs") if isinstance(node.get("SCs"), list) else []
        for sc in raw_scs:
            if not isinstance(sc, dict):
                continue
            sc_blocks, sc_children = walk_node(sc, depth + 1)
            sc_pos = _parse_preview_float_vec3(sc.get("LocalPosition"))
            sc_rot = list(normalize_sc_local_rotation(sc.get("LocalRotation")))
            scs_out.append(
                {
                    "local_position": sc_pos,
                    "local_rotation": sc_rot,
                    "blocks": sc_blocks,
                    "subconstructs": sc_children,
                }
            )
        return blocks_out, scs_out

    bp = data.get("Blueprint")
    root_blocks, root_scs = walk_node(bp, 0) if isinstance(bp, dict) else ([], [])
    root_local_rotation = (
        list(normalize_sc_local_rotation(bp.get("LocalRotation")))
        if isinstance(bp, dict)
        else [0.0, 0.0, 0.0, 1.0]
    )
    return {
        "name": summary.get("name") or "Untitled Prefab",
        "bounds_min": list(summary.get("bounds_min") or [0, 0, 0]),
        "bounds_max": list(summary.get("bounds_max") or [0, 0, 0]),
        "root_local_rotation": root_local_rotation,
        "blocks": root_blocks,
        "subconstructs": root_scs,
        "mesh_guids": mesh_guids,
        "truncated": truncated,
    }


def _load_prefab_raw_for_placement(
    state: AppState,
    *,
    prefab_id: str | None,
    path: str | None,
) -> tuple[dict[str, Any], str | None, str]:
    """Validate and load raw prefab JSON for placement from `prefab_id` XOR `path`.

    Returns ``(prefab_raw, prefab_name, source_kind)``.
    """
    has_path = path is not None
    has_prefab_id = prefab_id is not None
    if has_path == has_prefab_id:
        raise HTTPException(status_code=400, detail="Provide exactly one of prefab_id or path.")

    if has_path:
        assert path is not None
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise HTTPException(status_code=400, detail="Prefab path must not be empty or contain NUL bytes.")
        target = Path(path)
        if not state.is_allowed_prefab_read_path(target):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Prefab path must be a .blueprint/.json file "
                    "inside configured blueprint or prefab directories."
                ),
            )
        real_path = Path(os.path.realpath(str(target)))
        if not real_path.exists() or not real_path.is_file():
            raise HTTPException(status_code=404, detail=f"Prefab file not found: {path}")
        try:
            file_size = real_path.stat().st_size
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to stat prefab: {exc}") from exc
        if file_size > MAX_BLUEPRINT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Prefab file exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
            )
        try:
            with open(real_path, "rb") as fh:
                raw_bytes = fh.read(MAX_BLUEPRINT_BYTES + 1)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to read prefab: {exc}") from exc
        if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Prefab file exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
            )
        try:
            data = json.loads(raw_bytes.decode("utf-8-sig"), parse_constant=_reject_non_finite_json)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid prefab JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="Prefab JSON root must be an object.")
        source_kind = _infer_source_kind(state, real_path)
        raw_name = data.get("Name")
        prefab_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else real_path.stem
        return data, prefab_name, source_kind

    assert prefab_id is not None
    if not isinstance(prefab_id, str) or not prefab_id.strip() or "\x00" in prefab_id:
        raise HTTPException(status_code=400, detail="prefab_id must be a non-empty string without NUL bytes.")
    entry = state.prefab_store.get_entry(prefab_id)
    raw_bytes = state.prefab_store.get_bytes(prefab_id)
    if entry is None or raw_bytes is None:
        raise HTTPException(status_code=404, detail=f"Session prefab not found: {prefab_id}")
    if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Session prefab exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
        )
    try:
        data = json.loads(raw_bytes.decode("utf-8-sig"), parse_constant=_reject_non_finite_json)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid session prefab JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Prefab JSON root must be an object.")
    source_kind = str(entry.get("source_kind") or "session")
    entry_name = entry.get("name")
    raw_name = data.get("Name")
    if isinstance(entry_name, str) and entry_name.strip():
        prefab_name = entry_name.strip()
    elif isinstance(raw_name, str) and raw_name.strip():
        prefab_name = raw_name.strip()
    else:
        prefab_name = None
    return data, prefab_name, source_kind


def _normalize_symmetry_construct_index(raw: Any) -> int:
    if isinstance(raw, bool):
        raise HTTPException(status_code=400, detail="construct_index must be an integer, not boolean.")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
        return int(raw)
    raise HTTPException(status_code=400, detail="construct_index must be an integer.")


def _parse_optimize_beams_request(
    payload: OptimizeBeamsRequest,
) -> tuple[int, tuple[int, int, int] | None, tuple[int, int, int] | None, bool, bool]:
    if isinstance(payload.construct_index, bool) or not isinstance(payload.construct_index, int):
        raise HTTPException(status_code=400, detail="construct_index must be an integer, not boolean.")
    if not isinstance(payload.preserve_paint, bool):
        raise HTTPException(status_code=400, detail="preserve_paint must be a boolean.")
    if not isinstance(payload.apply, bool):
        raise HTTPException(status_code=400, detail="apply must be a boolean.")
    region_min: tuple[int, int, int] | None = None
    region_max: tuple[int, int, int] | None = None
    if payload.region is not None:
        if not isinstance(payload.region, dict):
            raise HTTPException(status_code=400, detail="region must be an object with min_pos and max_pos.")
        raw_min = payload.region.get("min_pos")
        raw_max = payload.region.get("max_pos")
        if raw_min is None or raw_max is None:
            raise HTTPException(status_code=400, detail="region requires both min_pos and max_pos.")
        region_min = raw_min
        region_max = raw_max
    return payload.construct_index, region_min, region_max, payload.preserve_paint, payload.apply


def _load_blueprint_from_path(
    state: AppState,
    raw_path: str,
    *,
    allow_readonly_prefabs: bool = False,
) -> LoadedBlueprint:
    """Validate path containment/size, parse a blueprint file, and cache it."""
    if not raw_path or not raw_path.strip() or "\x00" in raw_path:
        raise HTTPException(status_code=400, detail="Blueprint path must not be empty or contain NUL bytes.")
    target = Path(raw_path)
    if allow_readonly_prefabs:
        allowed = state.is_allowed_prefab_read_path(target)
        denied_detail = (
            "Blueprint or prefab path must be a .blueprint/.json file "
            "inside configured blueprint or prefab directories."
        )
    else:
        allowed = state.is_allowed_blueprint_path(target)
        denied_detail = "Blueprint path must be a .blueprint/.json file inside configured blueprint directories."
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail=denied_detail,
        )
    real_target = Path(os.path.realpath(str(target)))
    if not real_target.exists() or not real_target.is_file():
        raise HTTPException(status_code=404, detail=f"Blueprint file not found: {raw_path}")
    try:
        file_size = real_target.stat().st_size
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to stat blueprint: {exc}") from exc
    if file_size > MAX_BLUEPRINT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Blueprint file exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
        )
    try:
        with open(real_target, "rb") as fh:
            raw_bytes = fh.read(MAX_BLUEPRINT_BYTES + 1)
        if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Blueprint file exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
            )
        data = json.loads(raw_bytes.decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("Blueprint JSON root must be an object")
        cat, gen = state.get_catalog_with_generation()
        bp_id = hashlib.sha1(str(real_target).encode("utf-8")).hexdigest()[:12]
        loaded = parse_blueprint_data(
            data,
            cat,
            source_path=str(real_target),
            name=data.get("Name") or real_target.stem,
            blueprint_id=bp_id,
            keep_raw=True,
            copy_raw=False,
        )
    except HTTPException:
        raise
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError, OverflowError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"Invalid blueprint file: {exc}") from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read blueprint: {exc}") from exc
    state.cache_blueprint(loaded, generation=gen)
    state.set_blueprint_source_kind(loaded.blueprint_id, _infer_source_kind(state, real_target))
    return loaded


def _resolve_diff_blueprint(
    state: AppState,
    *,
    path: str | None,
    blueprint_id: str | None,
    label: str,
) -> LoadedBlueprint:
    has_path = path is not None
    has_id = blueprint_id is not None
    if has_path == has_id:
        raise HTTPException(
            status_code=400,
            detail=f"Provide exactly one of {label}_path or {label}_blueprint_id.",
        )
    if has_path:
        assert path is not None
        return _load_blueprint_from_path(state, path)
    assert blueprint_id is not None
    if not blueprint_id.strip():
        raise HTTPException(status_code=400, detail=f"{label}_blueprint_id must not be empty.")
    loaded = state.get_blueprint(blueprint_id)
    if loaded is None:
        raise HTTPException(status_code=404, detail=f"{label} blueprint not loaded: {blueprint_id}")
    return loaded


def _extract_prefab_core(
    state: AppState,
    *,
    workspace_id: str | None,
    blueprint_id: str | None,
    path: str | None,
    name: str,
    mode: str,
    construct_index: Any,
    min_pos: Any,
    max_pos: Any,
    include_child_subconstructs: Any,
    color_mode: str,
    boundary_mode: str,
    save_target: str,
    filename: str | None,
    profile: str | None,
) -> dict[str, Any] | Response:
    """Shared `create_prefab` logic for REST and MCP: validate, extract, then save."""
    selector_count = sum(item is not None for item in (workspace_id, blueprint_id, path))
    if selector_count != 1:
        raise HTTPException(
            status_code=400,
            detail="Provide exactly one of workspace_id, blueprint_id, or path.",
        )
    if not isinstance(name, str):
        raise HTTPException(status_code=400, detail="name must be a string.")
    if not isinstance(mode, str):
        raise HTTPException(status_code=400, detail="mode must be a string.")
    normalized_mode = mode.strip().lower()
    if normalized_mode not in ("region", "subconstruct"):
        raise HTTPException(status_code=400, detail="mode must be 'region' or 'subconstruct'.")
    if not isinstance(color_mode, str) or color_mode.strip().lower() not in VALID_COLOR_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"color_mode must be one of: {', '.join(VALID_COLOR_MODES)}.",
        )
    normalized_color = color_mode.strip().lower()
    if not isinstance(boundary_mode, str) or boundary_mode.strip().lower() not in VALID_BOUNDARY_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"boundary_mode must be one of: {', '.join(VALID_BOUNDARY_MODES)}.",
        )
    normalized_boundary = boundary_mode.strip().lower()
    if not isinstance(save_target, str):
        raise HTTPException(status_code=400, detail="save_target must be a string.")
    normalized_save_target = save_target.strip().lower()
    if normalized_save_target not in ("session", "download", "prefabs", "subobjects"):
        raise HTTPException(
            status_code=400,
            detail="save_target must be one of: session, download, prefabs, subobjects.",
        )
    if isinstance(construct_index, bool) or not isinstance(construct_index, int) or construct_index < 0:
        raise HTTPException(status_code=400, detail="construct_index must be a non-negative integer.")
    for label, bounds in (("min_pos", min_pos), ("max_pos", max_pos)):
        if bounds is None:
            continue
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 3:
            raise HTTPException(status_code=400, detail=f"{label} must be a 3-element integer array [x, y, z].")
        for item in bounds:
            if isinstance(item, bool) or not isinstance(item, int):
                raise HTTPException(status_code=400, detail=f"{label} must contain integers (not booleans).")
    if (min_pos is None) != (max_pos is None):
        raise HTTPException(status_code=400, detail="Provide both min_pos and max_pos, or neither.")
    if normalized_mode == "region" and min_pos is None:
        raise HTTPException(status_code=400, detail="region mode requires both min_pos and max_pos.")
    if normalized_mode == "subconstruct" and min_pos is not None:
        raise HTTPException(status_code=400, detail="subconstruct mode must not provide min_pos or max_pos.")
    if not isinstance(include_child_subconstructs, bool):
        raise HTTPException(status_code=400, detail="include_child_subconstructs must be a boolean.")

    raw: dict[str, Any] | None
    if workspace_id is not None:
        if not isinstance(workspace_id, str) or not workspace_id.strip():
            raise HTTPException(status_code=400, detail="workspace_id must be a non-empty string.")
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        try:
            raw = json.loads(workspace.export_bytes().decode("utf-8-sig"))
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Failed to serialize workspace blueprint: {exc}") from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to serialize workspace blueprint: {exc}") from exc
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="Workspace blueprint JSON root must be an object.")
    elif blueprint_id is not None:
        if not isinstance(blueprint_id, str) or not blueprint_id.strip():
            raise HTTPException(status_code=400, detail="blueprint_id must be a non-empty string.")
        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        raw = loaded.raw_data
        if raw is None:
            raise HTTPException(status_code=400, detail=f"Blueprint has no raw source data: {blueprint_id}")
    else:
        assert path is not None
        loaded = _load_blueprint_from_path(state, path, allow_readonly_prefabs=True)
        raw = loaded.raw_data
        if raw is None:
            raise HTTPException(status_code=400, detail="Blueprint has no raw source data.")

    try:
        cat = state.get_catalog()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc

    try:
        json_bytes, meta = extract_prefab_from_raw(
            raw,
            name=name,
            construct_index=construct_index,
            min_pos=tuple(min_pos) if min_pos is not None else None,
            max_pos=tuple(max_pos) if max_pos is not None else None,
            boundary_mode=normalized_boundary,
            include_child_subconstructs=include_child_subconstructs,
            color_mode=normalized_color,
            catalog=cat,
        )
    except PrefabExtractError as exc:
        raise HTTPException(status_code=400, detail=f"Prefab extraction failed: {exc}") from exc
    except IndexError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=f"Prefab extraction failed: {exc}") from exc

    if len(json_bytes) > MAX_BLUEPRINT_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Extracted prefab exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
        )

    if normalized_save_target == "session":
        try:
            entry = state.prefab_store.put(
                json_bytes,
                summary=meta,
                name=meta["name"],
                source_kind=meta["source_kind"],
            )
        except PrefabTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except PrefabValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"save_target": "session", "prefab_id": entry["id"], "entry": entry, "metadata": meta}

    if normalized_save_target == "download":
        download_name = _validate_save_copy_filename(filename) if isinstance(filename, str) and filename.strip() else meta["name"]
        return Response(
            content=json_bytes,
            media_type="application/json",
            headers={
                "Content-Disposition": _sanitize_download_headers(download_name),
                "X-Prefab-Source-Kind": str(meta["source_kind"]),
                "X-Prefab-Subconstruct-Count": str(meta["subconstruct_count"]),
            },
        )

    # save_target in ("prefabs", "subobjects"): writable Player Profiles tree only.
    raw_filename = filename if filename is not None else meta["name"]
    safe_filename = _validate_save_copy_filename(raw_filename)
    dest_dir, profile_name = _resolve_prefab_save_dir(state, normalized_save_target, profile)
    result = _write_bytes_exclusive(state, dest_dir, safe_filename, json_bytes)
    return {
        "save_target": normalized_save_target,
        "saved_path": result["saved_path"],
        "size_bytes": result["size_bytes"],
        "name": meta["name"],
        "profile": profile_name,
        "metadata": meta,
    }


def create_app(settings: Settings | None = None, catalog: Catalog | None = None) -> FastAPI:
    """Create and configure the FtD CAD FastAPI application."""
    resolved_settings = settings or Settings.from_env()
    state = AppState(resolved_settings, catalog=catalog)

    app = FastAPI(title="FtD CAD API", version=__version__)
    app.state.ftd_cad = state

    @app.get("/api/health", response_model=HealthResponse)
    def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/catalog/status", response_model=CatalogStatusResponse)
    def catalog_status() -> dict[str, Any]:
        try:
            cat = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        return cat.status_dict()

    @app.get("/api/catalog/block/{guid}/geometry")
    def get_catalog_block_geometry(guid: str, rotation_index: int = 0) -> dict[str, Any]:
        """Return mesh-derived block geometry projected at a requested BLR."""
        if not 0 <= rotation_index <= 23:
            raise HTTPException(status_code=400, detail="rotation_index must be in 0..23.")
        try:
            catalog = state.get_catalog()
        except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        item = catalog.get(guid)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Catalog block not found: {guid}")
        return project_geometry_at_blr(analyze_item_geometry(item, catalog), rotation_index)

    @app.post("/api/catalog/block/find-rotation")
    def find_catalog_block_rotation(payload: FindRotationRequest) -> dict[str, Any]:
        """Solve a catalog block orientation matching requested face constraints."""
        try:
            catalog = state.get_catalog()
        except (FileNotFoundError, OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        item = catalog.get(payload.guid)
        if item is None:
            raise HTTPException(status_code=404, detail=f"Catalog block not found: {payload.guid}")
        try:
            return solve_block_rotation(item, catalog, full_faces=payload.full_faces, open_faces=payload.open_faces,
                                        partial_faces=payload.partial_faces, slope_facing=payload.slope_facing,
                                        long_axis=payload.long_axis, attach_faces=payload.attach_faces,
                                        check_mirror_twin=payload.check_mirror_twin)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/catalog/rebuild", response_model=CatalogStatusResponse)
    def catalog_rebuild() -> dict[str, Any]:
        try:
            cat = state.rebuild_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog rebuild failed: {exc}") from exc
        return cat.status_dict()

    @app.get("/api/blueprints", response_model=BlueprintListResponse)
    def list_blueprints() -> dict[str, Any]:
        files = discover_blueprint_files(state.settings.blueprint_dirs)
        return {
            "blueprint_dirs": [os.path.realpath(str(p)) if p.exists() else str(p) for p in state.settings.blueprint_dirs],
            "files": files,
        }

    @app.get("/api/prefabs")
    def list_prefabs(kind: str | None = None) -> dict[str, Any]:
        """List discoverable prefab/subobject blueprint files and/or in-session prefab entries."""
        normalized_kind = None
        if kind is not None:
            normalized_kind = kind.strip().lower()
            if normalized_kind not in PREFAB_KINDS + ("session",):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Invalid prefab kind: {kind!r}. "
                        "Must be one of prefab, subobject, default_prefab, mod_prefab, or session."
                    ),
                )
        discovered = discover_prefab_files(
            state.settings.blueprint_dirs,
            state.settings.game_dir,
            extra_mod_dirs=state.settings.resolved_extra_mod_dirs(),
        )
        session_entries = state.prefab_store.list_entries()
        if normalized_kind == "session":
            files: list[dict[str, Any]] = []
            session = session_entries
        elif normalized_kind is not None:
            files = [f for f in discovered if f["kind"] == normalized_kind]
            session = []
        else:
            files = discovered
            session = session_entries
        return {
            "blueprint_dirs": [os.path.realpath(str(p)) if p.exists() else str(p) for p in state.settings.blueprint_dirs],
            "game_dir": os.path.realpath(str(state.settings.game_dir)) if state.settings.game_dir.exists() else str(state.settings.game_dir),
            "files": files,
            "session": session,
        }

    @app.post("/api/prefabs/inspect")
    def inspect_prefab(payload: PrefabInspectRequest) -> dict[str, Any]:
        """Inspect prefab/subobject bytes from a read-only path or an in-session prefab_id."""
        has_path = payload.path is not None
        has_prefab_id = payload.prefab_id is not None
        if has_path == has_prefab_id:
            raise HTTPException(status_code=400, detail="Provide exactly one of path or prefab_id.")

        if has_path:
            raw_path = payload.path
            assert raw_path is not None
            if not raw_path.strip() or "\x00" in raw_path:
                raise HTTPException(status_code=400, detail="Prefab path must not be empty or contain NUL bytes.")
            target = Path(raw_path)
            if not state.is_allowed_prefab_read_path(target):
                raise HTTPException(
                    status_code=403,
                    detail=(
                        "Prefab path must be a .blueprint/.json file "
                        "inside configured blueprint or prefab directories."
                    ),
                )
            real_path = Path(os.path.realpath(str(target)))
            if not real_path.exists() or not real_path.is_file():
                raise HTTPException(status_code=404, detail=f"Prefab file not found: {raw_path}")
            try:
                file_size = real_path.stat().st_size
            except OSError as exc:
                raise HTTPException(status_code=500, detail=f"Failed to stat prefab: {exc}") from exc
            if file_size > MAX_BLUEPRINT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Prefab file exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
                )
            try:
                with open(real_path, "rb") as fh:
                    raw_bytes = fh.read(MAX_BLUEPRINT_BYTES + 1)
            except OSError as exc:
                raise HTTPException(status_code=500, detail=f"Failed to read prefab: {exc}") from exc
            if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Prefab file exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
                )
            source_kind = _infer_source_kind(state, real_path)
            inspect_kwargs: dict[str, Any] = {
                "source_kind": source_kind,
                "name": None,
                "path": str(real_path),
                "read_only": source_kind in ("default_prefab", "mod_prefab"),
            }
        else:
            prefab_id = payload.prefab_id
            assert prefab_id is not None
            if not prefab_id.strip() or "\x00" in prefab_id:
                raise HTTPException(status_code=400, detail="prefab_id must be a non-empty string without NUL bytes.")
            entry = state.prefab_store.get_entry(prefab_id)
            raw_bytes = state.prefab_store.get_bytes(prefab_id)
            if entry is None or raw_bytes is None:
                raise HTTPException(status_code=404, detail=f"Session prefab not found: {prefab_id}")
            inspect_kwargs = {
                "source_kind": str(entry.get("source_kind") or "session"),
                "name": entry.get("name"),
                "path": None,
                "read_only": False,
            }

        try:
            cat = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        try:
            summary = inspect_prefab_bytes(
                raw_bytes,
                catalog=cat,
                max_bytes=MAX_BLUEPRINT_BYTES,
                **inspect_kwargs,
            )
        except PrefabTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except (PrefabValidationError, PrefabStampError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if payload.include_preview:
            try:
                parsed_data = json.loads(raw_bytes.decode("utf-8-sig"), parse_constant=_reject_non_finite_json)
                if not isinstance(parsed_data, dict):
                    raise PrefabStampError("Prefab JSON root must be an object.")
                preview = _build_prefab_preview(parsed_data, cat, summary=summary)
            except (UnicodeDecodeError, json.JSONDecodeError, PrefabStampError, ValueError, OverflowError, RecursionError) as exc:
                raise HTTPException(status_code=400, detail=f"Invalid prefab preview: {exc}") from exc
            return {**summary, "preview": preview}
        return summary

    @app.post("/api/prefabs/upload")
    async def upload_prefab(file: UploadFile = File(...)) -> dict[str, Any]:
        """Upload a prefab/subobject blueprint JSON into the bounded in-session prefab store."""
        chunks: list[bytes] = []
        total_read = 0
        chunk_size = 1024 * 1024
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > MAX_BLUEPRINT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Uploaded prefab exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
                )
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded prefab file is empty.")
        try:
            parsed = json.loads(raw_bytes.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid uploaded prefab JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise HTTPException(status_code=400, detail="Uploaded prefab JSON root must be an object.")
        raw_name = parsed.get("Name")
        if isinstance(raw_name, str) and raw_name.strip():
            resolved_name: str | None = raw_name.strip()
        elif file.filename:
            resolved_name = Path(file.filename).stem
        else:
            resolved_name = None
        try:
            cat = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        try:
            summary = inspect_prefab_bytes(
                raw_bytes,
                catalog=cat,
                name=resolved_name,
                source_kind="session",
                max_bytes=MAX_BLUEPRINT_BYTES,
            )
            entry = state.prefab_store.put(
                raw_bytes,
                summary=summary,
                name=summary["name"],
                source_kind="session",
            )
        except PrefabTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except PrefabValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "prefab_id": entry["id"],
            "summary": summary,
            "size_bytes": entry["size_bytes"],
        }

    @app.post("/api/prefabs/create", response_model=None)
    def create_prefab(payload: PrefabCreateRequest) -> dict[str, Any] | Response:
        """Extract a prefab/subobject from a workspace, blueprint, or path and save it."""
        return _extract_prefab_core(
            state,
            workspace_id=payload.workspace_id,
            blueprint_id=payload.blueprint_id,
            path=payload.path,
            name=payload.name,
            mode=payload.mode,
            construct_index=payload.construct_index,
            min_pos=payload.min_pos,
            max_pos=payload.max_pos,
            include_child_subconstructs=payload.include_child_subconstructs,
            color_mode=payload.color_mode,
            boundary_mode=payload.boundary_mode,
            save_target=payload.save_target,
            filename=payload.filename,
            profile=payload.profile,
        )

    @app.get("/api/prefabs/{prefab_id}")
    def get_prefab_entry(prefab_id: str) -> dict[str, Any]:
        """Return one in-session prefab entry's metadata."""
        entry = state.prefab_store.get_entry(prefab_id)
        if entry is None:
            raise HTTPException(status_code=404, detail=f"Session prefab not found: {prefab_id}")
        return entry

    @app.delete("/api/prefabs/{prefab_id}")
    def delete_prefab_entry(prefab_id: str) -> dict[str, Any]:
        """Delete one in-session prefab entry."""
        if not state.prefab_store.delete(prefab_id):
            raise HTTPException(status_code=404, detail=f"Session prefab not found: {prefab_id}")
        return {"deleted": True, "prefab_id": prefab_id}

    @app.get("/api/prefabs/{prefab_id}/download")
    def download_prefab_entry(prefab_id: str) -> Response:
        """Stream an in-session prefab's raw JSON bytes as an attachment."""
        entry = state.prefab_store.get_entry(prefab_id)
        raw_bytes = state.prefab_store.get_bytes(prefab_id)
        if entry is None or raw_bytes is None:
            raise HTTPException(status_code=404, detail=f"Session prefab not found: {prefab_id}")
        if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Session prefab exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
            )
        return Response(
            content=raw_bytes,
            media_type="application/json",
            headers={
                "Content-Disposition": _sanitize_download_headers(str(entry.get("name") or prefab_id)),
                "X-Prefab-Source-Kind": str(entry.get("source_kind") or "session"),
            },
        )

    @app.post("/api/blueprints/load", response_model=BlueprintSceneResponse)
    def load_blueprint(payload: LoadBlueprintRequest) -> dict[str, Any]:
        has_path = payload.path is not None
        has_prefab_id = payload.prefab_id is not None
        if has_path == has_prefab_id:
            raise HTTPException(status_code=400, detail="Provide exactly one of path or prefab_id.")
        if has_path:
            loaded = _load_blueprint_from_path(state, payload.path, allow_readonly_prefabs=True)
            source_kind = state.get_blueprint_source_kind(loaded.blueprint_id)
        else:
            loaded, source_kind = _load_prefab_from_session(state, payload.prefab_id)
        scene = loaded.scene if payload.include_instances else strip_scene_instances(loaded.scene)
        return {**scene, "source_kind": source_kind}

    @app.post("/api/blueprints/upload", response_model=BlueprintSceneResponse)
    async def upload_blueprint(
        file: UploadFile = File(...),
        include_instances: bool = True,
    ) -> dict[str, Any]:
        chunks: list[bytes] = []
        total_read = 0
        chunk_size = 1024 * 1024
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > MAX_BLUEPRINT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Uploaded blueprint exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
                )
            chunks.append(chunk)
        raw_bytes = b"".join(chunks)
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="Uploaded blueprint file is empty")
        try:
            data = json.loads(raw_bytes.decode("utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("Blueprint JSON root must be an object")
            cat, gen = state.get_catalog_with_generation()
            bp_id = hashlib.sha1(raw_bytes).hexdigest()[:12]
            filename = Path(file.filename).stem if file.filename else None
            loaded = parse_blueprint_data(
                data,
                cat,
                source_path=file.filename,
                name=data.get("Name") or filename,
                blueprint_id=bp_id,
                keep_raw=True,
                copy_raw=False,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, OverflowError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid uploaded blueprint: {exc}") from exc
        state.cache_blueprint(loaded, generation=gen)
        state.set_blueprint_source_kind(loaded.blueprint_id, "constructable")
        scene = loaded.scene if include_instances else strip_scene_instances(loaded.scene)
        return {**scene, "source_kind": "constructable"}

    @app.get("/api/meshes/{mesh_guid}", response_model=MeshGeometryResponse)
    def get_mesh_geometry(mesh_guid: str) -> dict[str, Any]:
        try:
            cat = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        mesh = cat.get_mesh(mesh_guid)
        if mesh is None or not mesh.obj_path:
            raise HTTPException(status_code=404, detail=f"Mesh not found or unresolved: {mesh_guid}")
        try:
            geo = load_mesh_geometry(mesh)
            if "is_closed_manifold" not in geo:
                return {**geo, "is_closed_manifold": False}
            return geo
        except MeshTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=f"Mesh .obj file missing: {mesh_guid}") from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to read mesh .obj: {exc}") from exc

    @app.post("/api/meshes/batch", response_model=MeshBatchResponse)
    def get_meshes_batch(payload: MeshBatchRequest) -> dict[str, Any]:
        if len(payload.guids) > MAX_MESH_BATCH_GUIDS:
            raise HTTPException(
                status_code=400,
                detail=f"Batch request exceeds maximum allowed GUIDs ({MAX_MESH_BATCH_GUIDS}).",
            )
        try:
            cat = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc

        meshes_out: dict[str, dict[str, Any]] = {}
        missing_out: list[str] = []
        seen: set[str] = set()
        for raw_guid in payload.guids:
            guid = raw_guid.strip() if isinstance(raw_guid, str) else ""
            if not guid or guid in seen:
                continue
            seen.add(guid)
            mesh = cat.get_mesh(guid)
            if mesh is None or not mesh.obj_path:
                missing_out.append(guid)
                continue
            try:
                geo = load_mesh_geometry(mesh)
                if "is_closed_manifold" not in geo:
                    geo = {**geo, "is_closed_manifold": False}
                meshes_out[guid] = geo
            except (FileNotFoundError, OSError):
                missing_out.append(guid)
        return {"meshes": meshes_out, "missing": missing_out}

    @app.get(
        "/api/blueprints/{blueprint_id}/block/{construct_index}/{block_index}",
        response_model=BlockDetailResponse,
    )
    def get_block_detail(
        blueprint_id: str,
        construct_index: int,
        block_index: int,
        include_block_data_tlv: bool = Query(default=False),
    ) -> dict[str, Any]:
        found_bp, detail = state.get_block_detail(
            blueprint_id,
            construct_index,
            block_index,
            include_block_data_tlv=include_block_data_tlv,
        )
        if not found_bp:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        if detail is None:
            raise HTTPException(
                status_code=404,
                detail=f"Block not found: construct={construct_index}, block={block_index}",
            )
        return detail

    @app.post("/api/diff", response_model=DiffSceneResponse)
    def compute_diff(payload: DiffRequest) -> dict[str, Any]:
        try:
            cat, gen = state.get_catalog_with_generation()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        base = _resolve_diff_blueprint(
            state,
            path=payload.base_path,
            blueprint_id=payload.base_blueprint_id,
            label="base",
        )
        target = _resolve_diff_blueprint(
            state,
            path=payload.target_path,
            blueprint_id=payload.target_blueprint_id,
            label="target",
        )
        try:
            loaded_diff = diff_blueprints(base, target, cat, align_origin=payload.align_origin)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Diff failed: {exc}") from exc
        state.cache_diff(loaded_diff, generation=gen)
        if payload.include_instances:
            return loaded_diff.scene
        return strip_diff_instances(loaded_diff.scene)

    @app.get("/api/diff/{diff_id}/block/{instance_index}", response_model=DiffBlockDetailResponse)
    def get_diff_block_detail(diff_id: str, instance_index: int) -> dict[str, Any]:
        loaded_diff = state.get_diff(diff_id)
        if loaded_diff is None:
            raise HTTPException(status_code=404, detail=f"Diff not found: {diff_id}")
        detail = loaded_diff.get_block(instance_index)
        if detail is None:
            raise HTTPException(
                status_code=404,
                detail=f"Diff block not found: diff={diff_id}, instance={instance_index}",
            )
        return detail

    @app.post("/api/lint", response_model=LintSceneResponse)
    def compute_lint(payload: LintRequest) -> dict[str, Any]:
        has_path = payload.path is not None
        has_id = payload.blueprint_id is not None
        if has_path == has_id:
            raise HTTPException(
                status_code=400,
                detail="Provide exactly one of path or blueprint_id.",
            )
        if not math.isfinite(payload.min_armor_ac) or not math.isfinite(payload.min_chokepoint_pct):
            raise HTTPException(
                status_code=400,
                detail="Numeric lint thresholds must be finite numbers.",
            )
        if has_path:
            assert payload.path is not None
            loaded = _load_blueprint_from_path(state, payload.path)
        else:
            assert payload.blueprint_id is not None
            if not payload.blueprint_id.strip():
                raise HTTPException(status_code=400, detail="blueprint_id must not be empty.")
            loaded = state.get_blueprint(payload.blueprint_id)
            if loaded is None:
                raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {payload.blueprint_id}")
        options = LintOptions(
            include_surrounding_armor=payload.include_surrounding_armor,
            armor_targets=tuple(payload.armor_targets),
            enable_armor_rules=payload.enable_armor_rules,
            enable_volatility_rules=payload.enable_volatility_rules,
            enable_structural_rules=payload.enable_structural_rules,
            enable_geometry_rules=payload.enable_geometry_rules,
            min_armor_m=payload.min_armor_m,
            min_armor_ac=payload.min_armor_ac,
            min_chokepoint_blocks=payload.min_chokepoint_blocks,
            min_chokepoint_pct=payload.min_chokepoint_pct,
        )
        try:
            cat, gen = state.get_catalog_with_generation()
            loaded_lint = lint_blueprint(loaded, cat, options)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Lint failed: {exc}") from exc
        state.cache_lint(loaded_lint, generation=gen)
        if payload.include_instances:
            return loaded_lint.scene
        return strip_lint_instances(loaded_lint.scene)

    @app.get("/api/lint/{lint_id}/block/{instance_index}", response_model=LintBlockDetailResponse)
    def get_lint_block_detail(lint_id: str, instance_index: int) -> dict[str, Any]:
        loaded_lint = state.get_lint(lint_id)
        if loaded_lint is None:
            raise HTTPException(status_code=404, detail=f"Lint report not found: {lint_id}")
        detail = loaded_lint.get_block(instance_index)
        if detail is None:
            raise HTTPException(
                status_code=404,
                detail=f"Lint block not found: lint={lint_id}, instance={instance_index}",
            )
        return detail

    @app.get("/api/catalog/palette", response_model=PaletteResponse)
    def get_catalog_palette(
        q: str = "",
        category: str = "",
        material: str = "",
        limit: int = 120,
        offset: int = 0,
        guids: str = "",
    ) -> dict[str, Any]:
        try:
            cat = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        parsed_guids: list[str] | None = None
        if isinstance(guids, str) and guids.strip():
            if len(guids) > 8192:
                raise HTTPException(status_code=400, detail="guids parameter exceeds maximum length.")
            tokens = [part.strip() for part in guids.split(",", 65) if part.strip()]
            if not tokens:
                raise HTTPException(status_code=400, detail="guids parameter contains no valid GUIDs.")
            if len(tokens) > 64:
                raise HTTPException(status_code=400, detail="At most 64 GUIDs may be requested at once.")
            parsed_guids = tokens
        items, total_matched = cat.query_palette_items(
            query=q,
            category=category,
            material=material,
            limit=limit,
            offset=offset,
            guids=parsed_guids,
        )
        cat_map: dict[str, str] = {}
        cat_counts: dict[str, int] = {}
        mat_set: set[str] = set()
        for item in cat.items.values():
            if item.category not in cat_map:
                cat_map[item.category] = item.category_label
            cat_counts[item.category] = cat_counts.get(item.category, 0) + 1
            if item.material_group:
                mat_set.add(item.material_group)
        categories = [
            {"name": name, "label": label, "count": cat_counts.get(name, 0)}
            for name, label in sorted(cat_map.items(), key=lambda kv: kv[1].lower())
        ]
        return {
            "items": items,
            "total_matched": total_matched,
            "categories": categories,
            "materials": sorted(mat_set),
            "refit_materials": cat.refit_materials(),
        }

    @app.post("/api/editor/open", response_model=EditorWorkspaceResponse)
    def editor_open(payload: EditorOpenRequest) -> dict[str, Any]:
        has_path = payload.path is not None
        has_id = payload.blueprint_id is not None
        has_prefab_id = payload.prefab_id is not None
        has_blank = bool(payload.blank)
        if sum((has_path, has_id, has_prefab_id, has_blank)) != 1:
            raise HTTPException(
                status_code=400,
                detail="Provide exactly one of path, blueprint_id, prefab_id, or blank=true.",
            )
        try:
            cat, gen = state.get_catalog_with_generation()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc

        source_kind = "constructable"
        try:
            if has_blank:
                workspace = BlueprintWorkspace.create_blank(
                    cat,
                    name=payload.name if payload.name is not None else "New Blueprint",
                )
            elif has_path:
                assert payload.path is not None
                loaded = _load_blueprint_from_path(state, payload.path, allow_readonly_prefabs=True)
                source_kind = state.get_blueprint_source_kind(loaded.blueprint_id)
                workspace = BlueprintWorkspace.from_loaded(loaded, cat, name=payload.name)
            elif has_prefab_id:
                assert payload.prefab_id is not None
                loaded, source_kind = _load_prefab_from_session(state, payload.prefab_id)
                workspace = BlueprintWorkspace.from_loaded(loaded, cat, name=payload.name)
            else:
                assert payload.blueprint_id is not None
                if not payload.blueprint_id.strip():
                    raise HTTPException(status_code=400, detail="blueprint_id must not be empty.")
                loaded = state.get_blueprint(payload.blueprint_id)
                if loaded is None:
                    raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {payload.blueprint_id}")
                source_kind = state.get_blueprint_source_kind(payload.blueprint_id)
                workspace = BlueprintWorkspace.from_loaded(loaded, cat, name=payload.name)
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=f"Failed to open editor workspace: {exc}") from exc

        if not state.cache_workspace(workspace, generation=gen):
            raise HTTPException(
                status_code=409,
                detail="Catalog was rebuilt while opening workspace; please retry.",
            )
        state.set_workspace_source_kind(workspace.workspace_id, source_kind)
        return {**workspace.to_response(include_instances=payload.include_instances), "source_kind": source_kind}

    @app.get("/api/editor/{workspace_id}", response_model=EditorWorkspaceResponse)
    def editor_get_workspace(workspace_id: str, include_instances: bool = True) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        return {
            **workspace.to_response(include_instances=include_instances),
            "source_kind": state.get_workspace_source_kind(workspace_id),
        }

    @app.post("/api/editor/{workspace_id}/ops", response_model=EditorWorkspaceResponse)
    def editor_apply_op(workspace_id: str, payload: EditorOpRequest) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        try:
            response = workspace.apply_operation_response(
                payload.op,
                include_instances=payload.include_instances,
                response_mode=payload.response_mode,
            )
        except (ValueError, IndexError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**response, "source_kind": state.get_workspace_source_kind(workspace_id)}

    @app.post("/api/editor/{workspace_id}/place-prefab", response_model=EditorWorkspaceResponse)
    def editor_place_prefab(workspace_id: str, payload: PlacePrefabRequest) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        prefab_raw, prefab_name, prefab_source_kind = _load_prefab_raw_for_placement(
            state,
            prefab_id=payload.prefab_id,
            path=payload.path,
        )
        try:
            response = workspace.place_prefab(
                prefab_raw,
                construct_index=payload.construct_index,
                position=payload.position,
                yaw=payload.yaw,
                rotation_index=payload.rotation_index,
                mirror_x=payload.mirror_x,
                mode=payload.mode,
                collision_mode=payload.collision_mode,
                preserve_block_data=payload.preserve_block_data,
                prefab_name=prefab_name,
                source_kind=prefab_source_kind,
                include_instances=payload.include_instances,
                response_mode=payload.response_mode,
            )
        except (PrefabStampError, ValueError, IndexError, TypeError, OverflowError, RecursionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**response, "source_kind": state.get_workspace_source_kind(workspace_id)}

    @app.post("/api/blueprints/{blueprint_id}/optimize-beams")
    def blueprint_optimize_beams(
        blueprint_id: str,
        payload: OptimizeBeamsRequest = Body(default_factory=OptimizeBeamsRequest),
    ) -> dict[str, Any]:
        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        ci, region_min, region_max, preserve_paint, apply_flag = _parse_optimize_beams_request(payload)
        if apply_flag:
            raise HTTPException(
                status_code=400,
                detail="Cannot apply beam optimization to a read-only blueprint; open an editor workspace first.",
            )
        try:
            catalog = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        try:
            plan = plan_beam_consolidation(
                loaded,
                catalog,
                construct_index=ci,
                region_min=region_min,
                region_max=region_max,
                preserve_paint=preserve_paint,
            )
        except (BeamOptimizeError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"applied": False, "plan": plan, "workspace": None}

    @app.post("/api/editor/{workspace_id}/optimize-beams")
    def editor_optimize_beams(
        workspace_id: str,
        payload: OptimizeBeamsRequest = Body(default_factory=OptimizeBeamsRequest),
    ) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        ci, region_min, region_max, preserve_paint, apply_flag = _parse_optimize_beams_request(payload)
        try:
            loaded, slot_map, expected_rev = workspace.current_loaded_slot_map_and_revision(ci)
            plan = plan_beam_consolidation(
                loaded,
                workspace.catalog,
                construct_index=ci,
                region_min=region_min,
                region_max=region_max,
                preserve_paint=preserve_paint,
                slot_indices=slot_map,
            )
        except (BeamOptimizeError, ValueError, TypeError, IndexError) as exc:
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
                    ci,
                    op_type="optimize_beams",
                    label=f"Optimize beams (-{saved_blocks} blocks)",
                    delete_slot_indices=delete_slot_indices,
                    place_blocks=place_blocks,
                    include_instances=payload.include_instances,
                    response_mode=payload.response_mode,
                    max_blocks=op_cap,
                    expected_revision=expected_rev,
                )
            except WorkspaceRevisionConflictError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except (ValueError, IndexError, TypeError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {
                "applied": True,
                "plan": plan,
                "workspace": {
                    **ws_resp,
                    "source_kind": state.get_workspace_source_kind(workspace_id),
                },
            }
        return {"applied": False, "plan": plan, "workspace": None}

    @app.post("/api/editor/{workspace_id}/undo", response_model=EditorWorkspaceResponse)
    def editor_undo(
        workspace_id: str,
        payload: EditorUndoRedoRequest = Body(default_factory=EditorUndoRedoRequest),
    ) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        try:
            response = workspace.undo_response(
                include_instances=payload.include_instances,
                response_mode=payload.response_mode,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**response, "source_kind": state.get_workspace_source_kind(workspace_id)}

    @app.post("/api/editor/{workspace_id}/redo", response_model=EditorWorkspaceResponse)
    def editor_redo(
        workspace_id: str,
        payload: EditorUndoRedoRequest = Body(default_factory=EditorUndoRedoRequest),
    ) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        try:
            response = workspace.redo_response(
                include_instances=payload.include_instances,
                response_mode=payload.response_mode,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {**response, "source_kind": state.get_workspace_source_kind(workspace_id)}

    @app.post("/api/editor/{workspace_id}/diff", response_model=DiffSceneResponse)
    def editor_diff(
        workspace_id: str,
        payload: EditorDiffRequest = Body(default_factory=EditorDiffRequest),
    ) -> dict[str, Any]:
        workspace, gen = state.get_workspace_with_generation(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        try:
            loaded_diff = workspace.diff_against_original(align_origin=payload.align_origin)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Workspace diff failed: {exc}") from exc
        state.cache_diff(loaded_diff, generation=gen)
        if payload.include_instances:
            return loaded_diff.scene
        return strip_diff_instances(loaded_diff.scene)

    @app.post("/api/editor/{workspace_id}/lint", response_model=LintSceneResponse)
    def editor_lint(
        workspace_id: str,
        payload: EditorLintRequest = Body(default_factory=EditorLintRequest),
    ) -> dict[str, Any]:
        workspace, gen = state.get_workspace_with_generation(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        if not math.isfinite(payload.min_armor_ac) or not math.isfinite(payload.min_chokepoint_pct):
            raise HTTPException(
                status_code=400,
                detail="Numeric lint thresholds must be finite numbers.",
            )
        options = LintOptions(
            include_surrounding_armor=payload.include_surrounding_armor,
            armor_targets=tuple(payload.armor_targets),
            enable_armor_rules=payload.enable_armor_rules,
            enable_volatility_rules=payload.enable_volatility_rules,
            enable_structural_rules=payload.enable_structural_rules,
            enable_geometry_rules=payload.enable_geometry_rules,
            min_armor_m=payload.min_armor_m,
            min_armor_ac=payload.min_armor_ac,
            min_chokepoint_blocks=payload.min_chokepoint_blocks,
            min_chokepoint_pct=payload.min_chokepoint_pct,
        )
        try:
            loaded_lint = workspace.lint_current(options)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=f"Workspace lint failed: {exc}") from exc
        state.cache_lint(loaded_lint, generation=gen)
        if payload.include_instances:
            return loaded_lint.scene
        return strip_lint_instances(loaded_lint.scene)

    def _run_symmetry_audit(
        loaded: LoadedBlueprint,
        catalog: Catalog,
        payload: SymmetryAuditRequest,
        *,
        slot_indices: list[int] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(payload.generate_sync_plan, bool):
            raise HTTPException(status_code=400, detail="generate_sync_plan must be a boolean.")
        if not isinstance(payload.source_side, str) or payload.source_side.strip().lower() not in (
            "positive",
            "negative",
        ):
            raise HTTPException(status_code=400, detail="source_side must be 'positive' or 'negative'.")
        try:
            audit = audit_construct_symmetry(
                loaded,
                catalog,
                construct_index=payload.construct_index,
                plane_x=payload.plane_x,
                region=payload.region,
                check_color=payload.check_color,
                include_decorations=payload.include_decorations,
                slot_indices=slot_indices,
            )
            if payload.generate_sync_plan:
                plan = plan_mirror_sync(
                    loaded,
                    catalog,
                    construct_index=payload.construct_index,
                    plane_x=payload.plane_x,
                    source_side=payload.source_side,
                    region=payload.region,
                    include_color=payload.include_color,
                    include_decorations=payload.include_decorations,
                    raw_blueprint=getattr(loaded, "raw_data", None),
                    slot_indices=slot_indices,
                )
                audit = {**audit, "sync_plan": plan}
        except (SymmetryError, ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return audit

    @app.post("/api/blueprints/{blueprint_id}/symmetry/audit")
    def blueprint_symmetry_audit(
        blueprint_id: str,
        payload: SymmetryAuditRequest = Body(default_factory=SymmetryAuditRequest),
    ) -> dict[str, Any]:
        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        try:
            catalog = state.get_catalog()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=500, detail=f"Catalog error: {exc}") from exc
        return _run_symmetry_audit(loaded, catalog, payload)

    @app.post("/api/editor/{workspace_id}/symmetry/audit")
    def editor_symmetry_audit(
        workspace_id: str,
        payload: SymmetryAuditRequest = Body(default_factory=SymmetryAuditRequest),
    ) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        ci = _normalize_symmetry_construct_index(payload.construct_index)
        try:
            loaded, slot_map = workspace.current_loaded_and_slot_map(ci)
        except (ValueError, TypeError, IndexError) as exc:
            raise HTTPException(status_code=400, detail=f"Workspace load failed: {exc}") from exc
        return _run_symmetry_audit(loaded, workspace.catalog, payload, slot_indices=slot_map)

    @app.post("/api/editor/{workspace_id}/symmetry/sync")
    def editor_symmetry_sync(
        workspace_id: str,
        payload: SymmetrySyncRequest = Body(default_factory=SymmetrySyncRequest),
    ) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        ci = _normalize_symmetry_construct_index(payload.construct_index)
        try:
            loaded, slot_map, expected_rev = workspace.current_loaded_slot_map_and_revision(ci)
            sync_plan = plan_mirror_sync(
                loaded,
                workspace.catalog,
                construct_index=ci,
                plane_x=payload.plane_x,
                source_side=payload.source_side,
                region=payload.region,
                include_color=payload.include_color,
                include_decorations=payload.include_decorations,
                raw_blueprint=getattr(loaded, "raw_data", None),
                slot_indices=slot_map,
            )
        except (SymmetryError, ValueError, TypeError, IndexError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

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
            return {"applied": False, "sync_plan": sync_plan, "workspace": None}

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
                ci,
                op_type="mirror_sync",
                label=label,
                delete_slot_indices=delete_slot_indices,
                place_blocks=place_blocks,
                warning=warning,
                include_instances=payload.include_instances,
                response_mode=payload.response_mode,
                max_blocks=op_cap,
                expected_revision=expected_rev,
            )
        except WorkspaceRevisionConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, IndexError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "applied": True,
            "sync_plan": sync_plan,
            "workspace": {
                **ws_resp,
                "source_kind": state.get_workspace_source_kind(workspace_id),
            },
        }

    def _run_turret_sweep(loaded: LoadedBlueprint, payload: TurretSweepRequest) -> dict[str, Any]:
        try:
            return check_turret_sweep(
                loaded,
                construct_index=payload.construct_index,  # type: ignore[arg-type]
                min_angle_deg=payload.min_angle_deg,
                max_angle_deg=payload.max_angle_deg,
                step_deg=payload.step_deg,
                axis=tuple(payload.axis),  # type: ignore[arg-type]
                include_descendants=payload.include_descendants,
                include_siblings=payload.include_siblings,
                mount_clearance_radius_m=payload.mount_clearance_radius_m,
                include_decorations=payload.include_decorations,
            )
        except TurretSweepError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/blueprints/{blueprint_id}/turret-sweep")
    def blueprint_turret_sweep(blueprint_id: str, payload: TurretSweepRequest) -> dict[str, Any]:
        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        return _run_turret_sweep(loaded, payload)

    @app.post("/api/editor/{workspace_id}/turret-sweep")
    def editor_turret_sweep(workspace_id: str, payload: TurretSweepRequest) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        return _run_turret_sweep(workspace.current_loaded, payload)

    def _run_armor_raytrace(loaded: LoadedBlueprint, payload: ArmorRaytraceRequest) -> dict[str, Any]:
        try:
            if payload.mode not in ("single", "broadside"):
                raise ArmorRaytraceError("mode must be 'single' or 'broadside'")
            if payload.mode == "single":
                if payload.origin is None or payload.direction is None:
                    raise ArmorRaytraceError("single mode requires origin and direction")
                return raytrace_armor(
                    loaded,
                    origin=payload.origin,
                    direction=payload.direction,
                    max_distance=payload.max_distance,
                    include_subconstructs=payload.include_subconstructs,
                    include_decorations=payload.include_decorations,
                )
            return sweep_broadside_armor(
                loaded,
                azimuth_deg=payload.azimuth_deg,
                elevation_deg=payload.elevation_deg,
                target_roles=payload.target_roles,
                grid_step=payload.grid_step,
                max_rays=payload.max_rays,
                include_subconstructs=payload.include_subconstructs,
                include_decorations=payload.include_decorations,
            )
        except ArmorRaytraceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/blueprints/{blueprint_id}/armor-raytrace")
    def blueprint_armor_raytrace(
        blueprint_id: str,
        payload: ArmorRaytraceRequest = Body(default_factory=ArmorRaytraceRequest),
    ) -> dict[str, Any]:
        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        return _run_armor_raytrace(loaded, payload)

    @app.post("/api/editor/{workspace_id}/armor-raytrace")
    def editor_armor_raytrace(
        workspace_id: str,
        payload: ArmorRaytraceRequest = Body(default_factory=ArmorRaytraceRequest),
    ) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        return _run_armor_raytrace(workspace.current_loaded, payload)

    @app.get("/api/editor/{workspace_id}/export")
    def editor_export(workspace_id: str, filename: str | None = None) -> Response:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        raw_bytes = workspace.export_bytes()
        if len(raw_bytes) > MAX_BLUEPRINT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Exported blueprint exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
            )
        chosen_name = filename.strip() if isinstance(filename, str) and filename.strip() else workspace.name
        content_disp = _sanitize_download_headers(chosen_name)
        return Response(
            content=raw_bytes,
            media_type="application/json",
            headers={"Content-Disposition": content_disp},
        )

    @app.post("/api/editor/{workspace_id}/save-copy", response_model=EditorSaveCopyResponse)
    def editor_save_copy(workspace_id: str, payload: EditorSaveCopyRequest) -> dict[str, Any]:
        workspace = state.get_workspace(workspace_id)
        if workspace is None:
            raise HTTPException(status_code=404, detail=f"Editor workspace not found: {workspace_id}")
        return _write_save_copy(state, workspace, payload.filename, payload.target_dir)

    @app.get("/api/blueprints/{blueprint_id}/region")
    def get_blueprint_region(
        blueprint_id: str,
        min_x: int,
        min_y: int,
        min_z: int,
        max_x: int,
        max_y: int,
        max_z: int,
        construct_index: int | None = None,
        space: str = "world",
        category: str = "",
        material: str = "",
        role: str = "",
        include_decorations: bool = True,
        limit: int = 500,
    ) -> dict[str, Any]:
        from .spatial import query_region

        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        try:
            return query_region(
                loaded,
                min_pos=(min_x, min_y, min_z),
                max_pos=(max_x, max_y, max_z),
                construct_index=construct_index,
                space=space,
                category=category,
                material=material,
                role=role,
                include_decorations=include_decorations,
                limit=limit,
            )
        except IndexError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/blueprints/{blueprint_id}/slice")
    def get_blueprint_slice(
        blueprint_id: str,
        axis: str = "y",
        coord: int = 0,
        construct_index: int | None = None,
        min_u: int | None = None,
        max_u: int | None = None,
        min_v: int | None = None,
        max_v: int | None = None,
        legend_mode: str = "material",
        diff_id: str | None = None,
        lint_id: str | None = None,
        include_decorations: bool = False,
    ) -> dict[str, Any]:
        from .spatial import query_slice

        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        loaded_diff = None
        if diff_id is not None:
            loaded_diff = state.get_diff(diff_id)
            if loaded_diff is None:
                raise HTTPException(status_code=404, detail=f"Diff not found: {diff_id}")
        loaded_lint = None
        if lint_id is not None:
            loaded_lint = state.get_lint(lint_id)
            if loaded_lint is None:
                raise HTTPException(status_code=404, detail=f"Lint report not found: {lint_id}")
        try:
            return query_slice(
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
        except IndexError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/blueprints/{blueprint_id}/render/slice.png")
    def get_blueprint_slice_png(
        blueprint_id: str,
        axis: str = "y",
        coord: int = 0,
        overlay: str = "paint",
        diff_id: str | None = None,
        lint_id: str | None = None,
        construct_index: int | None = None,
        width: int = 960,
        height: int = 720,
        show_grid: bool = True,
        show_legend: bool = True,
        include_decorations: bool = True,
        render_mode: str = "auto",
        min_x: float | None = None,
        min_y: float | None = None,
        min_z: float | None = None,
        max_x: float | None = None,
        max_y: float | None = None,
        max_z: float | None = None,
    ) -> Response:
        from .renderer import render_slice_png_with_meta

        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        loaded_diff = None
        if diff_id is not None:
            loaded_diff = state.get_diff(diff_id)
            if loaded_diff is None:
                raise HTTPException(status_code=404, detail=f"Diff not found: {diff_id}")
        loaded_lint = None
        if lint_id is not None:
            loaded_lint = state.get_lint(lint_id)
            if loaded_lint is None:
                raise HTTPException(status_code=404, detail=f"Lint report not found: {lint_id}")
        try:
            bounds = (min_x, min_y, min_z, max_x, max_y, max_z)
            if any(v is not None for v in bounds) and not all(v is not None for v in bounds):
                raise HTTPException(status_code=400, detail="Provide all 6 region bounds (min_x..max_z) or none.")
            min_pos = (min_x, min_y, min_z) if all(v is not None for v in bounds) else None
            max_pos = (max_x, max_y, max_z) if all(v is not None for v in bounds) else None
            png_bytes, meta = render_slice_png_with_meta(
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
                catalog=state.get_catalog(), render_mode=render_mode, min_pos=min_pos, max_pos=max_pos,
            )
        except IndexError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(content=png_bytes, media_type="image/png", headers={
            "X-Render-Mode-Used": str(meta.get("render_mode_used", "voxel")),
            "X-Mesh-Blocks-Rendered": str(meta.get("mesh_blocks_rendered", 0)),
            "X-Box-Fallback-Blocks": str(meta.get("box_fallback_blocks", 0)),
        })

    @app.get("/api/blueprints/{blueprint_id}/render/views.png")
    def get_blueprint_views_png(
        blueprint_id: str,
        views: str = "4view",
        overlay: str = "paint",
        diff_id: str | None = None,
        lint_id: str | None = None,
        construct_index: int | None = None,
        width: int = 1280,
        height: int = 960,
        show_legend: bool = True,
        include_decorations: bool = True,
        render_mode: str = "auto",
        iso_corner: str = "bow_stbd",
        min_x: float | None = None,
        min_y: float | None = None,
        min_z: float | None = None,
        max_x: float | None = None,
        max_y: float | None = None,
        max_z: float | None = None,
    ) -> Response:
        from .renderer import render_views_png_with_meta

        loaded = state.get_blueprint_strict(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        loaded_diff = None
        if diff_id is not None:
            loaded_diff = state.get_diff(diff_id)
            if loaded_diff is None:
                raise HTTPException(status_code=404, detail=f"Diff not found: {diff_id}")
        loaded_lint = None
        if lint_id is not None:
            loaded_lint = state.get_lint(lint_id)
            if loaded_lint is None:
                raise HTTPException(status_code=404, detail=f"Lint report not found: {lint_id}")
        try:
            bounds = (min_x, min_y, min_z, max_x, max_y, max_z)
            if any(v is not None for v in bounds) and not all(v is not None for v in bounds):
                raise HTTPException(status_code=400, detail="Provide all 6 region bounds (min_x..max_z) or none.")
            min_pos = (min_x, min_y, min_z) if all(v is not None for v in bounds) else None
            max_pos = (max_x, max_y, max_z) if all(v is not None for v in bounds) else None
            png_bytes, meta = render_views_png_with_meta(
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
                catalog=state.get_catalog(), render_mode=render_mode, iso_corner=iso_corner,
                min_pos=min_pos, max_pos=max_pos,
            )
        except IndexError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, OverflowError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return Response(content=png_bytes, media_type="image/png", headers={
            "X-Render-Mode-Used": str(meta.get("render_mode_used", "voxel")),
            "X-Mesh-Blocks-Rendered": str(meta.get("mesh_blocks_rendered", 0)),
            "X-Box-Fallback-Blocks": str(meta.get("box_fallback_blocks", 0)),
        })

    # Serve built frontend static assets after all /api/* routes when dist/ exists.
    dist_dir = resolved_settings.frontend_dist_dir
    if dist_dir.exists() and dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app
