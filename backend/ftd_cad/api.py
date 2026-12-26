"""FastAPI server implementing the FtD CAD Tier 1 and Tier 1.5 REST API contract."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .blueprint import LoadedBlueprint, parse_blueprint_data, parse_blueprint_file
from .catalog import Catalog, load_or_build_catalog
from .config import Settings, discover_blueprint_files
from .meshes import MeshTooLargeError, clear_mesh_cache, load_mesh_geometry

MAX_CACHED_BLUEPRINTS = 16
MAX_BLUEPRINT_BYTES = 64 * 1024 * 1024  # 64 MB safety cap
MAX_MESH_BATCH_GUIDS = 512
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


class MeshBatchRequest(BaseModel):
    guids: list[str]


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
    path: str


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


class ConstructEntry(BaseModel):
    index: int
    parent_index: int | None
    name: str
    item_guid: str | None
    persistent_index: int
    block_count: int
    local_position: list[float]
    local_rotation: list[float]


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


class BlueprintSceneResponse(BaseModel):
    blueprint_id: str
    name: str
    source_path: str | None
    game_version: str | None
    summary: BlueprintSummary
    palette: list[list[float]]
    constructs: list[ConstructEntry]
    instances: InstancesPayload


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


class AppState:
    def __init__(self, settings: Settings, catalog: Catalog | None = None) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._catalog: Catalog | None = catalog
        self._blueprints: OrderedDict[str, LoadedBlueprint] = OrderedDict()

    def get_catalog(self) -> Catalog:
        with self._lock:
            if self._catalog is None:
                self._catalog = load_or_build_catalog(self.settings, force_rebuild=False)
            return self._catalog

    def rebuild_catalog(self) -> Catalog:
        new_catalog = load_or_build_catalog(self.settings, force_rebuild=True)
        with self._lock:
            self._catalog = new_catalog
            # Invalidate cached blueprints and meshes after swapping catalog under lock
            self._blueprints.clear()
            clear_mesh_cache()
            return self._catalog

    def cache_blueprint(self, loaded: LoadedBlueprint) -> None:
        with self._lock:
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

    def is_allowed_blueprint_path(self, target: Path) -> bool:
        if target.suffix.lower() not in ALLOWED_BLUEPRINT_EXTENSIONS:
            return False
        real_target = os.path.realpath(str(target))
        allowed_roots: list[str] = []
        for base_dir in self.settings.blueprint_dirs:
            if not base_dir or not base_dir.exists():
                continue
            allowed_roots.append(os.path.realpath(str(base_dir)))
            # Also allow immediate symlinked subdirectories (e.g. Player Profiles -> Windows Docs)
            try:
                for child in base_dir.iterdir():
                    if child.is_symlink() and child.is_dir():
                        allowed_roots.append(os.path.realpath(str(child)))
            except OSError:
                pass
        for real_base in allowed_roots:
            try:
                if os.path.commonpath([real_base, real_target]) == real_base:
                    return True
            except ValueError:
                continue
        return False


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

    @app.post("/api/blueprints/load", response_model=BlueprintSceneResponse)
    def load_blueprint(payload: LoadBlueprintRequest) -> dict[str, Any]:
        target = Path(payload.path)
        if not state.is_allowed_blueprint_path(target):
            raise HTTPException(
                status_code=403,
                detail="Blueprint path must be a .blueprint/.json file inside configured blueprint directories.",
            )
        if not target.exists() or not target.is_file():
            raise HTTPException(status_code=404, detail=f"Blueprint file not found: {payload.path}")
        try:
            file_size = target.stat().st_size
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to stat blueprint: {exc}") from exc
        if file_size > MAX_BLUEPRINT_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Blueprint file exceeds maximum allowed size ({MAX_BLUEPRINT_BYTES // (1024 * 1024)} MB).",
            )
        try:
            cat = state.get_catalog()
            loaded = parse_blueprint_file(target, cat)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid blueprint file: {exc}") from exc
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to read blueprint: {exc}") from exc
        state.cache_blueprint(loaded)
        return loaded.scene

    @app.post("/api/blueprints/upload", response_model=BlueprintSceneResponse)
    async def upload_blueprint(file: UploadFile = File(...)) -> dict[str, Any]:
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
            cat = state.get_catalog()
            bp_id = hashlib.sha1(raw_bytes).hexdigest()[:12]
            filename = Path(file.filename).stem if file.filename else None
            loaded = parse_blueprint_data(
                data,
                cat,
                source_path=file.filename,
                name=data.get("Name") or filename,
                blueprint_id=bp_id,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Invalid uploaded blueprint: {exc}") from exc
        state.cache_blueprint(loaded)
        return loaded.scene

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
            return load_mesh_geometry(mesh)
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
                meshes_out[guid] = load_mesh_geometry(mesh)
            except (FileNotFoundError, OSError):
                missing_out.append(guid)
        return {"meshes": meshes_out, "missing": missing_out}

    @app.get(
        "/api/blueprints/{blueprint_id}/block/{construct_index}/{block_index}",
        response_model=BlockDetailResponse,
    )
    def get_block_detail(blueprint_id: str, construct_index: int, block_index: int) -> dict[str, Any]:
        loaded = state.get_blueprint(blueprint_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail=f"Blueprint not loaded: {blueprint_id}")
        detail = loaded.get_block(construct_index, block_index)
        if detail is None:
            raise HTTPException(
                status_code=404,
                detail=f"Block not found: construct={construct_index}, block={block_index}",
            )
        return detail

    # Serve built frontend static assets after all /api/* routes when dist/ exists.
    dist_dir = resolved_settings.frontend_dist_dir
    if dist_dir.exists() and dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app
