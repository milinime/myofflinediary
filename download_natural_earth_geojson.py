from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
from urllib.parse import quote
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent
USER_AGENT = "Mozilla/5.0"
GITHUB_API = "https://api.github.com"
TARGET_SCALES = ("50m", "110m")
SOURCE_DIR = BASE_DIR / "geojson10m"
TARGET_DIRS = {
    "50m": BASE_DIR / "geojson50m",
    "110m": BASE_DIR / "geojson110m",
}
ROAD_SOURCE_FILES = (
    BASE_DIR / "ne_10m_roads.json",
    SOURCE_DIR / "ne_10m_roads.json",
)
ROAD_TARGETS = {
    "50m": (TARGET_DIRS["50m"] / "ne_50m_roads.geojson", 0.04),
    "110m": (TARGET_DIRS["110m"] / "ne_110m_roads.geojson", 0.08),
}
SOURCE_PREFIX = "ne_10m_"
SOURCE_SUFFIX = ".geojson"
SOURCE_REPO = "martynafford/natural-earth-geojson"
ALIASES = {
    "geography_regions_polygons": ("geography_regions_polys",),
    "geography_regions_polys": ("geography_regions_polygons",),
}
SKIP_STEMS = {
    "bathymetry_L_0",
}


@dataclass(frozen=True)
class Repository:
    full_name: str
    default_branch: str
    html_url: str


@dataclass(frozen=True)
class RepoIndex:
    repository: Repository
    basename_to_path: Dict[str, str]


def github_get_json(url: str) -> object:
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
        },
    )
    with urlopen(request, timeout=60) as response:
        payload = response.read().decode("utf-8", errors="replace")
    return json.loads(payload)


def github_get_bytes(url: str) -> bytes:
    request = Request(
        url,
        headers={"User-Agent": USER_AGENT},
    )
    with urlopen(request, timeout=120) as response:
        return response.read()


def discover_local_geojson_files() -> List[Path]:
    if SOURCE_DIR.exists():
        files = sorted(SOURCE_DIR.glob("ne_10m_*.geojson"))
        if files:
            return files
    return sorted(BASE_DIR.glob("ne_10m_*.geojson"))


def build_targets(local_files: Sequence[Path]) -> List[Tuple[Path, str, str]]:
    targets: List[Tuple[Path, str, str]] = []
    for source_file in local_files:
        if not source_file.name.startswith(SOURCE_PREFIX) or not source_file.name.endswith(SOURCE_SUFFIX):
            continue
        source_stem = source_file.name[len(SOURCE_PREFIX) : -len(SOURCE_SUFFIX)]
        if source_stem in SKIP_STEMS:
            continue
        for scale in TARGET_SCALES:
            target_name = source_file.name.replace("ne_10m_", f"ne_{scale}_", 1)
            target_path = TARGET_DIRS[scale] / target_name
            targets.append((target_path, scale, source_stem))
    return targets


def get_repository_metadata(repo_name: str) -> Optional[Repository]:
    url = f"{GITHUB_API}/repos/{repo_name}"
    try:
        payload = github_get_json(url)
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None

    full_name = payload.get("full_name") or repo_name
    default_branch = payload.get("default_branch") or "master"
    html_url = payload.get("html_url") or f"https://github.com/{repo_name}"
    return Repository(full_name=full_name, default_branch=default_branch, html_url=html_url)


def discover_repositories() -> List[Repository]:
    repository = get_repository_metadata(SOURCE_REPO)
    if repository is None:
        return [Repository(SOURCE_REPO, "master", f"https://github.com/{SOURCE_REPO}")]
    return [repository]


def load_repo_index(repository: Repository) -> RepoIndex:
    basename_to_path: Dict[str, str] = {}
    branch_candidates = [repository.default_branch]
    for fallback_branch in ("master", "main"):
        if fallback_branch not in branch_candidates:
            branch_candidates.append(fallback_branch)

    payload = None
    used_branch = repository.default_branch
    for branch in branch_candidates:
        tree_url = f"{GITHUB_API}/repos/{repository.full_name}/git/trees/{branch}?recursive=1"
        try:
            payload = github_get_json(tree_url)
            used_branch = branch
            break
        except Exception:
            continue

    if not isinstance(payload, dict):
        return RepoIndex(repository=Repository(repository.full_name, used_branch, repository.html_url), basename_to_path=basename_to_path)

    tree_entries = payload.get("tree", [])
    if not isinstance(tree_entries, list):
        return RepoIndex(repository=Repository(repository.full_name, used_branch, repository.html_url), basename_to_path=basename_to_path)

    for entry in tree_entries:
        if not isinstance(entry, dict) or entry.get("type") != "blob":
            continue
        path = entry.get("path")
        if not isinstance(path, str):
            continue
        basename = Path(path).name.lower()
        basename_to_path.setdefault(basename, path)

    return RepoIndex(repository=Repository(repository.full_name, used_branch, repository.html_url), basename_to_path=basename_to_path)


def candidate_source_names(scale: str, source_stem: str) -> List[str]:
    stems = [source_stem]
    stems.extend(ALIASES.get(source_stem, ()))

    names: List[str] = []
    for stem in stems:
        names.append(f"ne_{scale}_{stem}.json")
        names.append(f"ne_{scale}_{stem}.geojson")
    return names


def resolve_remote_path(index: RepoIndex, scale: str, source_stem: str) -> Optional[str]:
    for candidate_name in candidate_source_names(scale, source_stem):
        match = index.basename_to_path.get(candidate_name.lower())
        if match:
            return match
    return None


def raw_download_url(repository: Repository, path: str) -> str:
    escaped_path = quote(path, safe="/")
    return f"https://raw.githubusercontent.com/{repository.full_name}/{repository.default_branch}/{escaped_path}"


def ensure_parent_directory(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def download_file(url: str, destination: Path) -> None:
    ensure_parent_directory(destination)
    temp_path = destination.with_suffix(destination.suffix + ".download")
    data = github_get_bytes(url)
    if not data:
        raise RuntimeError(f"Empty payload from {url}")
    temp_path.write_bytes(data)
    temp_path.replace(destination)


def is_valid_geojson(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return False
    try:
        with path.open("r", encoding="utf-8") as handle:
            json.load(handle)
        return True
    except Exception:
        return False


def find_road_source_file() -> Optional[Path]:
    for candidate in ROAD_SOURCE_FILES:
        if candidate.exists():
            return candidate
    return None


def _perpendicular_distance(point: Sequence[float], start: Sequence[float], end: Sequence[float]) -> float:
    if start[0] == end[0] and start[1] == end[1]:
        return ((point[0] - start[0]) ** 2 + (point[1] - start[1]) ** 2) ** 0.5

    numerator = abs(
        (end[1] - start[1]) * point[0]
        - (end[0] - start[0]) * point[1]
        + end[0] * start[1]
        - end[1] * start[0]
    )
    denominator = ((end[1] - start[1]) ** 2 + (end[0] - start[0]) ** 2) ** 0.5
    return numerator / denominator


def _rdp(points: Sequence[Sequence[float]], tolerance: float) -> List[List[float]]:
    if len(points) <= 2:
        return [list(point) for point in points]

    max_distance = -1.0
    index = 0
    start = points[0]
    end = points[-1]

    for position in range(1, len(points) - 1):
        distance = _perpendicular_distance(points[position], start, end)
        if distance > max_distance:
            max_distance = distance
            index = position

    if max_distance > tolerance:
        left = _rdp(points[: index + 1], tolerance)
        right = _rdp(points[index:], tolerance)
        return left[:-1] + right

    return [list(start), list(end)]


def _simplify_line(points: Sequence[Sequence[float]], tolerance: float) -> List[List[float]]:
    if len(points) < 2:
        return [list(point) for point in points]
    simplified = _rdp(points, tolerance)
    if len(simplified) < 2:
        return [list(points[0]), list(points[-1])]
    return simplified


def _simplify_ring(points: Sequence[Sequence[float]], tolerance: float) -> List[List[float]]:
    if len(points) < 4:
        return [list(point) for point in points]

    closed = points[0] == points[-1]
    working = points[:-1] if closed else points
    simplified = _rdp(working, tolerance)

    if len(simplified) < 3:
        simplified = [list(point) for point in working[:3]]

    if simplified[0] != simplified[-1]:
        simplified.append(list(simplified[0]))

    return simplified


def _simplify_geometry(geometry: object, tolerance: float) -> object:
    if not isinstance(geometry, dict):
        return geometry

    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")

    if geometry_type == "LineString" and isinstance(coordinates, list):
        return {"type": geometry_type, "coordinates": _simplify_line(coordinates, tolerance)}

    if geometry_type == "MultiLineString" and isinstance(coordinates, list):
        simplified_parts = [_simplify_line(part, tolerance) for part in coordinates if isinstance(part, list) and len(part) >= 2]
        return {"type": geometry_type, "coordinates": simplified_parts}

    if geometry_type == "Polygon" and isinstance(coordinates, list):
        simplified_rings = [_simplify_ring(ring, tolerance) for ring in coordinates if isinstance(ring, list) and len(ring) >= 4]
        return {"type": geometry_type, "coordinates": simplified_rings}

    if geometry_type == "MultiPolygon" and isinstance(coordinates, list):
        simplified_polygons = []
        for polygon in coordinates:
            if not isinstance(polygon, list):
                continue
            rings = [_simplify_ring(ring, tolerance) for ring in polygon if isinstance(ring, list) and len(ring) >= 4]
            simplified_polygons.append(rings)
        return {"type": geometry_type, "coordinates": simplified_polygons}

    if geometry_type == "GeometryCollection":
        geometries = geometry.get("geometries")
        if isinstance(geometries, list):
            return {
                "type": geometry_type,
                "geometries": [_simplify_geometry(item, tolerance) for item in geometries],
            }

    return geometry


def generate_simplified_roads() -> List[Path]:
    generated_paths: List[Path] = []
    road_source_file = find_road_source_file()
    if road_source_file is None:
        return generated_paths

    with road_source_file.open("r", encoding="utf-8") as handle:
        source_payload = json.load(handle)

    if not isinstance(source_payload, dict) or source_payload.get("type") != "FeatureCollection":
        return generated_paths

    features = source_payload.get("features")
    if not isinstance(features, list):
        return generated_paths

    for scale, (target_path, tolerance) in ROAD_TARGETS.items():
        if is_valid_geojson(target_path):
            generated_paths.append(target_path)
            continue

        simplified_features = []
        for feature in features:
            if not isinstance(feature, dict):
                continue
            geometry = feature.get("geometry")
            simplified_geometry = _simplify_geometry(geometry, tolerance)
            simplified_feature = dict(feature)
            simplified_feature["geometry"] = simplified_geometry
            simplified_features.append(simplified_feature)

        payload = dict(source_payload)
        payload["features"] = simplified_features

        ensure_parent_directory(target_path)
        temp_path = target_path.with_suffix(target_path.suffix + ".download")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp_path.replace(target_path)
        print(f"[genere] {target_path.name} <- {road_source_file.name} (tol={tolerance})")
        generated_paths.append(target_path)

    return generated_paths


def verify_targets(targets: Sequence[Tuple[Path, str, str]]) -> List[Path]:
    missing = []
    for target_path, _, _ in targets:
        if not is_valid_geojson(target_path):
            missing.append(target_path)
    return missing


def download_targets(targets: Sequence[Tuple[Path, str, str]], repositories: Sequence[Repository]) -> None:
    repo_indexes: List[RepoIndex] = []
    for repository in repositories:
        try:
            repo_indexes.append(load_repo_index(repository))
            print(f"[github] index charge: {repository.full_name}")
        except Exception as exc:
            print(f"[github] index impossible: {repository.full_name} ({exc})")

    for target_path, scale, source_stem in targets:
        if is_valid_geojson(target_path):
            continue

        resolved = None
        resolved_repo = None
        resolved_source = None

        for repo_index in repo_indexes:
            remote_path = resolve_remote_path(repo_index, scale, source_stem)
            if remote_path:
                resolved = raw_download_url(repo_index.repository, remote_path)
                resolved_repo = repo_index.repository.full_name
                resolved_source = remote_path
                break

        if not resolved:
            print(f"[manquant] {target_path.name}: source introuvable sur GitHub")
            continue

        print(f"[telechargement] {target_path.name} <- {resolved_repo}/{resolved_source}")
        try:
            download_file(resolved, target_path)
        except Exception as exc:
            print(f"[erreur] {target_path.name}: {exc}")


def collect_targets_by_status(local_files: Sequence[Path]) -> List[Tuple[Path, str, str]]:
    targets = build_targets(local_files)
    for target_path, _, _ in targets:
        ensure_parent_directory(target_path)
    return targets


def main() -> int:
    local_files = discover_local_geojson_files()
    if not local_files:
        print("Aucun fichier ne_10m_*.geojson trouve dans geojson10m ou le dossier courant.")
        return 1

    print("GeoJSON source detectes:")
    for local_file in local_files:
        print(f"- {local_file.name}")

    targets = collect_targets_by_status(local_files)
    repositories = discover_repositories()
    generate_simplified_roads()

    print("Depots GitHub utilises:")
    for repository in repositories:
        print(f"- {repository.full_name}")

    round_number = 0
    while True:
        round_number += 1
        print(f"\n=== Passe {round_number} ===")
        download_targets(targets, repositories)
        missing = verify_targets(targets)
        if not missing:
            print("Tous les fichiers GeoJSON attendus sont presents et valides.")
            return 0

        print("Fichiers encore manquants ou invalides:")
        for path in missing:
            print(f"- {path}")
        print("Nouvelle tentative de telechargement des fichiers manquants...")
        time.sleep(2)


if __name__ == "__main__":
    raise SystemExit(main())
