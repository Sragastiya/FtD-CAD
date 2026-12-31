"""Mesh-derived block geometry and deterministic BLR solving."""

from __future__ import annotations

import copy
import math
import os
import stat
import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import Any

from .catalog import Catalog, CatalogItem
from .meshes import MeshTooLargeError, load_mesh_geometry
from .rotations import BLR_MATRICES, mat_apply
from .voxel_graph import rotated_attach_faces

_FACES: tuple[str, ...] = ("+X", "-X", "+Y", "-Y", "+Z", "-Z")
_FACE_NORMALS: dict[str, tuple[float, float, float]] = {
    "+X": (1.0, 0.0, 0.0), "-X": (-1.0, 0.0, 0.0),
    "+Y": (0.0, 1.0, 0.0), "-Y": (0.0, -1.0, 0.0),
    "+Z": (0.0, 0.0, 1.0), "-Z": (0.0, 0.0, -1.0),
}
_ATTACH_NAMES: dict[tuple[int, int, int], str] = {
    (1, 0, 0): "right", (-1, 0, 0): "left",
    (0, 1, 0): "up", (0, -1, 0): "down",
    (0, 0, 1): "forwards", (0, 0, -1): "back",
}
_GEOMETRY_CACHE_MAX = 512
_cache_lock = threading.RLock()
_geometry_cache: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
_clear_generation = 0


def clear_geometry_cache() -> None:
    """Clear cached geometry and invalidate analyses currently in flight."""
    global _clear_generation
    with _cache_lock:
        _geometry_cache.clear()
        _clear_generation += 1


def _classification(coverage: float) -> str:
    """Return the coverage class using the rounded coverage value."""
    if coverage >= 0.90:
        return "full"
    if coverage >= 0.05:
        return "partial"
    return "empty"


def _round_coverage(value: float) -> float:
    """Clamp and round a face coverage value."""
    rounded = round(max(0.0, min(1.0, value)), 4)
    return 0.0 if rounded == 0.0 else rounded


def _clip_polygon(
    polygon: list[tuple[float, float]], axis: int, bound: float, keep_greater: bool
) -> list[tuple[float, float]]:
    """Clip a polygon against one axis-aligned half-plane."""
    if not polygon:
        return []
    result: list[tuple[float, float]] = []
    previous = polygon[-1]
    prev_inside = previous[axis] >= bound if keep_greater else previous[axis] <= bound
    for current in polygon:
        inside = current[axis] >= bound if keep_greater else current[axis] <= bound
        if inside != prev_inside:
            delta = current[axis] - previous[axis]
            if abs(delta) > 1e-15:
                t = (bound - previous[axis]) / delta
                point = (previous[0] + t * (current[0] - previous[0]),
                         previous[1] + t * (current[1] - previous[1]))
                result.append(point)
        if inside:
            result.append(current)
        previous, prev_inside = current, inside
    return result


def _clip_rect(
    polygon: list[tuple[float, float]], bounds: tuple[float, float, float, float]
) -> list[tuple[float, float]]:
    """Clip a polygon to ``(u_lo, u_hi, v_lo, v_hi)``."""
    u_lo, u_hi, v_lo, v_hi = bounds
    clipped = _clip_polygon(polygon, 0, u_lo, True)
    clipped = _clip_polygon(clipped, 0, u_hi, False)
    clipped = _clip_polygon(clipped, 1, v_lo, True)
    return _clip_polygon(clipped, 1, v_hi, False)


def _polygon_area(polygon: list[tuple[float, float]]) -> float:
    """Return the absolute shoelace area of a 2D polygon."""
    if len(polygon) < 3:
        return 0.0
    total = 0.0
    for idx, point in enumerate(polygon):
        nxt = polygon[(idx + 1) % len(polygon)]
        total += point[0] * nxt[1] - nxt[0] * point[1]
    return abs(total) * 0.5


def _face_uv(face: str, point: tuple[float, float, float]) -> tuple[float, float]:
    """Map a point to the two coordinates on a cardinal face."""
    if face in ("+X", "-X"):
        return point[1], point[2]
    if face in ("+Y", "-Y"):
        return point[0], point[2]
    return point[0], point[1]


def _metadata_geometry(item: CatalogItem) -> dict[str, Any]:
    """Build a metadata-only geometry record for an item."""
    opaque = bool(item.is_full_opaque_box)
    faces = None
    voxel_faces: list[dict[str, Any]] = []
    if opaque:
        faces = {face: {"coverage": 1.0, "classification": "full"} for face in _FACES}
        for x in range(-int(item.size_neg[0]), int(item.size_pos[0]) + 1):
            for y in range(-int(item.size_neg[1]), int(item.size_pos[1]) + 1):
                for z in range(-int(item.size_neg[2]), int(item.size_pos[2]) + 1):
                        for coord, low, high, plus, minus in (
                            (x, -int(item.size_neg[0]), int(item.size_pos[0]), "+X", "-X"),
                            (y, -int(item.size_neg[1]), int(item.size_pos[1]), "+Y", "-Y"),
                            (z, -int(item.size_neg[2]), int(item.size_pos[2]), "+Z", "-Z"),
                        ):
                            if coord == high:
                                voxel_faces.append({"voxel": [x, y, z], "face": plus, "coverage": 1.0})
                            if coord == low:
                                voxel_faces.append({"voxel": [x, y, z], "face": minus, "coverage": 1.0})
    return {
        "guid": item.guid,
        "display_name": item.display_name,
        "geometry_source": "metadata_only",
        "size_neg": list(item.size_neg),
        "size_pos": list(item.size_pos),
        "is_full_opaque_box": opaque,
        "mirror_lateral_guid": item.mirror_lateral_guid,
        "mirror_vertical_guid": item.mirror_vertical_guid,
        "faces": faces,
        "voxel_faces": voxel_faces,
        "sloped_normals": [],
        "attach_directions": copy.deepcopy(item.attach_directions),
        "rotated_min": [-int(v) for v in item.size_neg],
        "rotated_max": [int(v) for v in item.size_pos],
        "extents": [float(a + b + 1) for a, b in zip(item.size_neg, item.size_pos)],
        "rotation_index": 0,
    }


def _mesh_cache_key(item: CatalogItem, catalog: Catalog) -> tuple[tuple[Any, ...] | None, Any | None]:
    """Resolve a mesh and construct its complete file-sensitive cache key."""
    mesh = catalog.meshes.get(item.mesh_guid) if item.mesh_guid else None
    if mesh is None or not mesh.obj_path:
        return None, mesh
    path = os.path.normcase(os.path.abspath(os.path.normpath(mesh.obj_path)))
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode):
            return None, mesh
    except OSError:
        return None, mesh
    scale = [float(mesh.scale[i]) if i < len(mesh.scale) else 1.0 for i in range(3)]
    offset = [float(mesh.offset[i]) if i < len(mesh.offset) else 0.0 for i in range(3)]
    key = (
        item.guid, mesh.guid, path, st.st_mtime_ns, st.st_size,
        *scale, *offset, tuple(item.size_neg), tuple(item.size_pos), bool(item.is_full_opaque_box),
    )
    return key, mesh


def _analyze(item: CatalogItem, mesh: Any) -> dict[str, Any]:
    """Analyze mesh triangles into clipped outer-face coverage and slope normals."""
    parsed = load_mesh_geometry(mesh)
    positions = parsed.get("positions", [])
    indices = parsed.get("indices", [])
    mins = [-float(item.size_neg[i]) - 0.5 for i in range(3)]
    maxs = [float(item.size_pos[i]) + 0.5 for i in range(3)]
    face_area = {"+X": (maxs[1] - mins[1]) * (maxs[2] - mins[2]),
                 "-X": (maxs[1] - mins[1]) * (maxs[2] - mins[2]),
                 "+Y": (maxs[0] - mins[0]) * (maxs[2] - mins[2]),
                 "-Y": (maxs[0] - mins[0]) * (maxs[2] - mins[2]),
                 "+Z": (maxs[0] - mins[0]) * (maxs[1] - mins[1]),
                 "-Z": (maxs[0] - mins[0]) * (maxs[1] - mins[1])}
    sums = {face: 0.0 for face in _FACES}
    cell_sums: dict[tuple[int, int, int, str], float] = {}
    slope_clusters: list[dict[str, Any]] = []
    plane_tol = 0.03
    for idx in range(0, len(indices) - 2, 3):
        mesh_points = [
            tuple(float(positions[indices[idx + j] * 3 + k]) for k in range(3))
            for j in range(3)
        ]
        points = [(-point[0], point[1], point[2]) for point in mesh_points]
        p0, p1, p2 = points
        m0, m1, m2 = mesh_points
        e1 = tuple(m1[k] - m0[k] for k in range(3))
        e2 = tuple(m2[k] - m0[k] for k in range(3))
        cross = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
        mag = math.sqrt(sum(v * v for v in cross))
        if mag <= 1e-9:
            continue
        area = mag * 0.5
        normal = (-cross[0] / mag, cross[1] / mag, cross[2] / mag)
        if max(abs(v) for v in normal) < 0.998:
            cluster = None
            for entry in slope_clusters:
                weighted = entry["weighted"]
                weighted_mag = math.sqrt(sum(value * value for value in weighted))
                if weighted_mag > 1e-12 and sum(
                    weighted[i] * normal[i] / weighted_mag for i in range(3)
                ) >= 0.996:
                    cluster = entry
                    break
            if cluster is None:
                slope_clusters.append({"weighted": [normal[i] * area for i in range(3)], "area": area})
            else:
                for axis in range(3):
                    cluster["weighted"][axis] += normal[axis] * area
                cluster["area"] += area
        for face in _FACES:
            axis = {"X": 0, "Y": 1, "Z": 2}[face[1]]
            plane = maxs[axis] if face[0] == "+" else mins[axis]
            if not all(abs(point[axis] - plane) <= plane_tol for point in points):
                continue
            if sum(normal[i] * _FACE_NORMALS[face][i] for i in range(3)) <= 0.995:
                continue
            uv = [_face_uv(face, point) for point in points]
            if face[1] == "X":
                u_axis, v_axis = 1, 2
            elif face[1] == "Y":
                u_axis, v_axis = 0, 2
            else:
                u_axis, v_axis = 0, 1
            clipped = _clip_rect(uv, (mins[u_axis], maxs[u_axis], mins[v_axis], maxs[v_axis]))
            sums[face] += _polygon_area(clipped)
            fixed_coord = int(item.size_pos[axis]) if face[0] == "+" else -int(item.size_neg[axis])
            for u_coord in range(-int(item.size_neg[u_axis]), int(item.size_pos[u_axis]) + 1):
                for v_coord in range(-int(item.size_neg[v_axis]), int(item.size_pos[v_axis]) + 1):
                    cell = _clip_rect(uv, (u_coord - 0.5, u_coord + 0.5, v_coord - 0.5, v_coord + 0.5))
                    cell_area = _polygon_area(cell)
                    if cell_area > 1e-10:
                        voxel_pos = [0, 0, 0]
                        voxel_pos[axis] = fixed_coord
                        voxel_pos[u_axis] = u_coord
                        voxel_pos[v_axis] = v_coord
                        key = (voxel_pos[0], voxel_pos[1], voxel_pos[2], face)
                        cell_sums[key] = cell_sums.get(key, 0.0) + cell_area
    faces: dict[str, dict[str, Any]] = {}
    for face in _FACES:
        coverage = _round_coverage(sums[face] / face_area[face] if face_area[face] > 0 else 0.0)
        faces[face] = {"coverage": coverage, "classification": _classification(coverage)}
    voxel_faces = []
    for x in range(-int(item.size_neg[0]), int(item.size_pos[0]) + 1):
        for y in range(-int(item.size_neg[1]), int(item.size_pos[1]) + 1):
            for z in range(-int(item.size_neg[2]), int(item.size_pos[2]) + 1):
                for coord, low, high, plus, minus in (
                    (x, -int(item.size_neg[0]), int(item.size_pos[0]), "+X", "-X"),
                    (y, -int(item.size_neg[1]), int(item.size_pos[1]), "+Y", "-Y"),
                    (z, -int(item.size_neg[2]), int(item.size_pos[2]), "+Z", "-Z"),
                ):
                    if coord == high:
                        voxel_faces.append({
                            "voxel": [x, y, z],
                            "face": plus,
                            "coverage": _round_coverage(cell_sums.get((x, y, z, plus), 0.0)),
                        })
                    if coord == low:
                        voxel_faces.append({
                            "voxel": [x, y, z],
                            "face": minus,
                            "coverage": _round_coverage(cell_sums.get((x, y, z, minus), 0.0)),
                        })
    slopes = []
    for cluster in slope_clusters:
        norm = math.sqrt(sum(v * v for v in cluster["weighted"]))
        if norm <= 1e-12:
            continue
        vector = [round(v / norm, 4) for v in cluster["weighted"]]
        label = "".join(("+" if value >= 0 else "-") + axis for axis, value in zip("XYZ", vector) if abs(value) > 0.05)
        slopes.append({"normal": vector, "area": round(cluster["area"], 4), "direction_label": label})
    slopes.sort(key=lambda entry: (-entry["area"], entry["direction_label"]))
    return {
        "guid": item.guid,
        "display_name": item.display_name,
        "geometry_source": "obj_mesh",
        "size_neg": list(item.size_neg),
        "size_pos": list(item.size_pos),
        "is_full_opaque_box": bool(item.is_full_opaque_box),
        "mirror_lateral_guid": item.mirror_lateral_guid,
        "mirror_vertical_guid": item.mirror_vertical_guid,
        "faces": faces,
        "voxel_faces": voxel_faces,
        "sloped_normals": slopes,
        "attach_directions": copy.deepcopy(item.attach_directions),
        "rotated_min": [-int(v) for v in item.size_neg],
        "rotated_max": [int(v) for v in item.size_pos],
        "extents": [float(a + b + 1) for a, b in zip(item.size_neg, item.size_pos)],
        "rotation_index": 0,
    }


def analyze_item_geometry(item: CatalogItem, catalog: Catalog) -> dict[str, Any]:
    """Return clipped BLR=0 geometry for an item as a fresh defensive copy."""
    key, mesh = _mesh_cache_key(item, catalog)
    if key is None or mesh is None:
        return _metadata_geometry(item)
    with _cache_lock:
        cached = _geometry_cache.get(key)
        if cached is not None:
            _geometry_cache.move_to_end(key)
            return copy.deepcopy(cached)
        generation = _clear_generation
    try:
        geometry = _analyze(item, mesh)
    except (FileNotFoundError, OSError, MeshTooLargeError, ValueError):
        geometry = _metadata_geometry(item)
    with _cache_lock:
        if generation == _clear_generation:
            _geometry_cache[key] = copy.deepcopy(geometry)
            _geometry_cache.move_to_end(key)
            while len(_geometry_cache) > _GEOMETRY_CACHE_MAX:
                _geometry_cache.popitem(last=False)
    return copy.deepcopy(geometry)


def _direction_label(normal: Sequence[float]) -> str:
    """Format significant signed components as a cardinal direction label."""
    return "".join(("+" if value >= 0 else "-") + axis for axis, value in zip("XYZ", normal) if abs(value) > 0.05)


def project_geometry_at_blr(base_geo: dict[str, Any], blr: int) -> dict[str, Any]:
    """Rotate a BLR=0 geometry record into one of the 24 supported orientations."""
    if not isinstance(blr, int) or isinstance(blr, bool) or not 0 <= blr <= 23:
        raise ValueError("blr must be an integer in the range 0..23")
    matrix = BLR_MATRICES[blr]
    result = copy.deepcopy(base_geo)
    if base_geo.get("faces") is not None:
        faces: dict[str, Any] = {}
        for face, data in base_geo["faces"].items():
            vector = tuple(int(v) for v in _FACE_NORMALS[face])
            rotated = tuple(int(round(v)) for v in mat_apply(matrix, vector))
            target = next(name for name, normal in _FACE_NORMALS.items() if tuple(int(v) for v in normal) == rotated)
            faces[target] = copy.deepcopy(data)
        result["faces"] = faces
    voxel_faces = []
    for entry in base_geo.get("voxel_faces", []):
        voxel = [int(round(v)) for v in mat_apply(matrix, entry["voxel"])]
        normal = tuple(int(round(v)) for v in mat_apply(matrix, _FACE_NORMALS[entry["face"]]))
        face = next(name for name, vec in _FACE_NORMALS.items() if tuple(int(v) for v in vec) == normal)
        voxel_faces.append({**copy.deepcopy(entry), "voxel": voxel, "face": face})
    result["voxel_faces"] = voxel_faces
    for entry in result.get("sloped_normals", []):
        entry["normal"] = [round(v, 4) for v in mat_apply(matrix, entry["normal"])]
        entry["direction_label"] = _direction_label(entry["normal"])
    attach_by_name = base_geo.get("attach_directions", {})
    attach_vectors = rotated_attach_faces(attach_by_name, blr)
    result["attach_directions"] = {
        _ATTACH_NAMES[vec]: bool(value) for vec, value in attach_vectors.items()
    }
    low = [-int(v) for v in base_geo.get("size_neg", (0, 0, 0))]
    high = [int(v) for v in base_geo.get("size_pos", (0, 0, 0))]
    corners = [mat_apply(matrix, (x, y, z)) for x in (low[0], high[0]) for y in (low[1], high[1]) for z in (low[2], high[2])]
    result["rotated_min"] = [int(round(min(p[i] for p in corners))) for i in range(3)]
    result["rotated_max"] = [int(round(max(p[i] for p in corners))) for i in range(3)]
    result["extents"] = [float(result["rotated_max"][i] - result["rotated_min"][i] + 1) for i in range(3)]
    result["rotation_index"] = blr
    return result


def _parse_slope(value: Any) -> tuple[str, tuple[float, float, float]] | None:
    """Parse a slope label or strict finite, non-zero three-component vector."""
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip().upper().replace(" ", "")
        if not cleaned:
            raise ValueError("slope_facing must be a direction label or 3-vector")
        axis_map = {"X": 0, "Y": 1, "Z": 2}
        vector = [0.0, 0.0, 0.0]
        index = 0
        while index < len(cleaned):
            sign = 1.0 if cleaned[index] == "+" else -1.0 if cleaned[index] == "-" else 0.0
            if sign == 0 or index + 1 >= len(cleaned) or cleaned[index + 1] not in axis_map:
                raise ValueError("invalid slope direction label")
            axis = axis_map[cleaned[index + 1]]
            if vector[axis] != 0.0:
                raise ValueError("duplicate slope direction axis")
            vector[axis] = sign
            index += 2
        return "label", (vector[0], vector[1], vector[2])
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)) or len(value) != 3:
        raise ValueError("slope_facing must be a direction label or 3-vector")
    if any(isinstance(component, bool) for component in value):
        raise ValueError("slope vector components cannot be bool")
    try:
        vec = tuple(float(component) for component in value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("slope vector components must be finite numbers") from exc
    if not all(math.isfinite(component) for component in vec) or sum(v * v for v in vec) <= 1e-24:
        raise ValueError("slope vector must be finite and non-zero")
    return "vector", vec


def solve_block_rotation(
    item_or_guid: CatalogItem | str, catalog: Catalog, *, full_faces: Sequence[str] | None = None,
    open_faces: Sequence[str] | None = None, partial_faces: Sequence[str] | None = None,
    slope_facing: Any = None, long_axis: str | None = None, attach_faces: Sequence[str] | None = None,
    check_mirror_twin: bool = True,
) -> dict[str, Any]:
    """Find deterministic BLR orientations satisfying requested geometry constraints."""
    item = catalog.items.get(item_or_guid) if isinstance(item_or_guid, str) else item_or_guid
    if item is None or item.guid not in catalog.items:
        raise ValueError("item GUID was not found in catalog")
    parsed_slope = _parse_slope(slope_facing)
    slope_kind = parsed_slope[0] if parsed_slope is not None else None
    slope = parsed_slope[1] if parsed_slope is not None else None
    groups = (("full", full_faces), ("empty", open_faces), ("partial", partial_faces))
    wanted: list[tuple[str, str]] = []
    for kind, names in groups:
        if names is None:
            continue
        for face in names:
            if face not in _FACES:
                raise ValueError(f"invalid face: {face!r}")
            wanted.append((kind, face))
    if long_axis is not None and long_axis not in ("x", "y", "z"):
        raise ValueError("long_axis must be x, y, or z")
    if attach_faces is not None and any(face not in _FACES for face in attach_faces):
        raise ValueError("attach_faces must contain cardinal face labels")

    def evaluate(candidate: CatalogItem) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
        base = analyze_item_geometry(candidate, catalog)
        lacking = bool(wanted and base.get("faces") is None) or bool(slope is not None and base.get("geometry_source") != "obj_mesh")
        matches: list[dict[str, Any]] = []
        rejects: list[dict[str, Any]] = []
        for blr in range(24):
            projected = project_geometry_at_blr(base, blr)
            reasons = []
            for classification, face in wanted:
                if projected.get("faces") is None:
                    reasons.append(f"face geometry unavailable for {face}")
                elif projected["faces"][face]["classification"] != classification:
                    reasons.append(f"{face} is {projected['faces'][face]['classification']}, expected {classification}")
            attach_map = projected.get("attach_directions", {})
            attach_key_map = {
                "+X": "right",
                "-X": "left",
                "+Y": "up",
                "-Y": "down",
                "+Z": "forwards",
                "-Z": "back",
            }
            for face in attach_faces or ():
                if not attach_map.get(attach_key_map[face], False):
                    reasons.append(f"attach constraint failed for {face}")
            if long_axis is not None:
                axis_idx = "xyz".index(long_axis)
                extents = projected.get("extents") or [1.0, 1.0, 1.0]
                if extents[axis_idx] < max(extents) - 1e-6:
                    reasons.append(f"long_axis {long_axis} is not maximal (extents={extents})")
            cosines: list[float] = []
            best_any_cosine: float | None = None
            if slope is not None:
                if base.get("geometry_source") != "obj_mesh":
                    reasons.append("slope geometry unavailable (metadata_only)")
                else:
                    target_norm = math.sqrt(sum(v * v for v in slope))
                    target = [v / target_norm for v in slope]
                    for entry in projected.get("sloped_normals", []):
                        normal = entry["normal"]
                        dot_val = sum(normal[i] * target[i] for i in range(3))
                        if best_any_cosine is None or dot_val > best_any_cosine:
                            best_any_cosine = dot_val
                        if slope_kind == "label":
                            matches_signs = all(
                                (abs(slope[i]) <= 0.05 and abs(normal[i]) <= 0.05)
                                or (slope[i] * normal[i] > 0.0 and abs(normal[i]) > 0.05)
                                for i in range(3)
                            )
                            if matches_signs:
                                cosines.append(dot_val)
                        else:
                            if dot_val >= 0.90:
                                cosines.append(dot_val)
                    if not cosines:
                        reasons.append("requested slope_facing did not match any sloped normal")
            cosine = max(cosines) if cosines else (best_any_cosine if best_any_cosine is not None else 0.0)
            record = {"blr": blr, "slope_cosine": round(cosine, 8), "reasons": reasons}
            (rejects if reasons else matches).append(record)
        matches.sort(key=lambda record: (-record["slope_cosine"], record["blr"]))
        rejects.sort(key=lambda record: (len(record["reasons"]), -record["slope_cosine"], record["blr"]))
        return matches, rejects[:3], lacking

    own_matches, own_rejects, own_unavailable = evaluate(item)
    winner = item
    used_twin = False
    selected_matches, selected_rejects = own_matches, own_rejects
    if not own_matches and check_mirror_twin:
        for twin_guid in dict.fromkeys((item.mirror_lateral_guid, item.mirror_vertical_guid)):
            if not twin_guid or twin_guid == item.guid or twin_guid not in catalog.items:
                continue
            twin = catalog.items[twin_guid]
            twin_matches, twin_rejects, _ = evaluate(twin)
            if twin_matches:
                winner, selected_matches, selected_rejects = twin, twin_matches, twin_rejects
                used_twin = True
                break
    recommended = selected_matches[0]["blr"] if selected_matches else None
    resolved = project_geometry_at_blr(analyze_item_geometry(winner, catalog), recommended) if recommended is not None else None
    if resolved is not None:
        resolved["guid"] = winner.guid
    geometry_source = resolved.get("geometry_source") if resolved else analyze_item_geometry(winner, catalog).get("geometry_source")
    geometry_unavailable = bool(own_unavailable if not used_twin else (
        bool(wanted and resolved and resolved.get("faces") is None) or bool(slope is not None and geometry_source != "obj_mesh")
    ))
    return {
        "guid": item.guid, "recommended_guid": winner.guid if recommended is not None else None,
        "recommended_blr": recommended, "matching_blrs": [entry["blr"] for entry in selected_matches],
        "matches": selected_matches, "used_mirror_twin": used_twin,
        "mirror_note": f"Using mirror twin {winner.guid}." if used_twin else None,
        "resolved_geometry": resolved, "closest_candidates": selected_rejects if recommended is None else [],
        "geometry_source": geometry_source, "geometry_unavailable": geometry_unavailable,
        "geometry_note": "Requested geometry constraints were unavailable." if geometry_unavailable else None,
    }
