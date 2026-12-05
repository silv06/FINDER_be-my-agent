"""Build reproducible oreum boundary candidates and review measurements."""

import argparse
import csv
import hashlib
import json
import math
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from scipy.ndimage import gaussian_filter, map_coordinates, median_filter
from shapely import transform
from shapely.geometry import MultiPolygon, Point, Polygon, mapping, shape

DATA = Path(__file__).resolve().parents[1] / "data"
GEOGRAPHIC_CRS = "EPSG:4326"
METRIC_CRS = "EPSG:32652"
TO_METRIC = Transformer.from_crs(GEOGRAPHIC_CRS, METRIC_CRS, always_xy=True)
TO_GEOGRAPHIC = Transformer.from_crs(METRIC_CRS, GEOGRAPHIC_CRS, always_xy=True)
SEARCH_RADIUS_M = 1000
DEM_CELL_M = 30
PROFILE_STEP_M = 15
PROFILE_WINDOW_M = 60
DIRECTIONS = np.radians(np.arange(0, 360, 10))
DISTANCES = np.arange(0, SEARCH_RADIUS_M + PROFILE_WINDOW_M + PROFILE_STEP_M, PROFILE_STEP_M)


@dataclass(frozen=True)
class Site:
    oreum_id: str
    name: str
    source_point: tuple[float, float]
    center: Point
    reference_area_m2: float
    area_source: str

    @property
    def reference_radius_m(self):
        return math.sqrt(self.reference_area_m2 / math.pi)


def index_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream, strict=True))
    indexed = {row["oreum_id"]: row for row in rows}
    if not indexed or len(indexed) != len(rows) or any(not key or not key.strip() for key in indexed):
        raise ValueError(f"Missing or duplicate oreum IDs in {path}")
    return indexed


def read_sites(catalog, area_reference):
    locations = index_csv(catalog)
    areas = index_csv(area_reference)
    if locations.keys() != areas.keys():
        raise ValueError("The location catalog and area references must have the same oreum IDs.")
    sites = {}
    for oreum_id, row in locations.items():
        lon, lat = float(row["longitude"]), float(row["latitude"])
        area = float(areas[oreum_id]["reference_area_m2"])
        if not (126 <= lon < 132 and 0 < lat < 84 and math.isfinite(area) and area > 0):
            raise ValueError(f"Invalid coordinates or reference area for {oreum_id}")
        sites[oreum_id] = Site(
            oreum_id, row["name_ko"], (lon, lat), Point(TO_METRIC.transform(lon, lat)),
            area, areas[oreum_id]["source_url"],
        )
    return sites


def read_reference_boundaries(path, sites):
    if path is None:
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    if document["type"] != "FeatureCollection":
        raise ValueError("Reference boundaries must be a WGS84 GeoJSON FeatureCollection.")
    boundaries = {}
    for feature in document["features"]:
        properties = feature["properties"]
        oreum_id = properties["oreum_id"]
        if oreum_id not in sites or oreum_id in boundaries:
            raise ValueError(f"Unknown or duplicate reference boundary ID: {oreum_id}")
        geometry = shape(feature["geometry"])
        west, south, east, north = geometry.bounds
        if not (
            isinstance(geometry, (Polygon, MultiPolygon))
            and geometry.is_valid and not geometry.is_empty
            and 126 <= west < east < 132 and 0 < south < north < 84
        ):
            raise ValueError(f"Invalid WGS84 polygon for {oreum_id}")
        source_url = properties.get("source_url", "")
        if not isinstance(source_url, str) or not source_url.startswith(("https://", "http://")):
            raise ValueError(f"Reference boundary needs a source URL: {oreum_id}")
        boundaries[oreum_id] = (transform(geometry, TO_METRIC.transform, interleaved=False), source_url)
    return boundaries


def elevation_grid(path, sites):
    padding = float(DISTANCES[-1] + 3 * DEM_CELL_M)
    west = math.floor((min(s.center.x for s in sites) - padding) / DEM_CELL_M) * DEM_CELL_M
    south = math.floor((min(s.center.y for s in sites) - padding) / DEM_CELL_M) * DEM_CELL_M
    east = math.ceil((max(s.center.x for s in sites) + padding) / DEM_CELL_M) * DEM_CELL_M
    north = math.ceil((max(s.center.y for s in sites) + padding) / DEM_CELL_M) * DEM_CELL_M
    grid_transform = from_origin(west, north, DEM_CELL_M, DEM_CELL_M)
    elevation = np.full(((north - south) // DEM_CELL_M, (east - west) // DEM_CELL_M), np.nan, dtype="float32")
    with rasterio.open(path) as dem:
        reproject(
            rasterio.band(dem, 1), elevation,
            dst_transform=grid_transform, dst_crs=METRIC_CRS, dst_nodata=np.nan,
            resampling=Resampling.bilinear,
        )
    if not np.isfinite(elevation).all():
        raise ValueError("DEM must cover the padded search grid, including coastal cells.")
    return gaussian_filter(elevation, sigma=0.65), grid_transform


def sample_profiles(site, dem, grid_transform):
    x = site.center.x + np.cos(DIRECTIONS[:, None]) * DISTANCES
    y = site.center.y + np.sin(DIRECTIONS[:, None]) * DISTANCES
    col = (x - grid_transform.c) / DEM_CELL_M - 0.5
    row = (grid_transform.f - y) / DEM_CELL_M - 0.5
    return map_coordinates(dem, [row, col], order=1)


def terrain_polygon(site, profiles, outer_slope_degrees):
    radius = site.reference_radius_m
    lower = max(60, 0.32 * radius)
    upper = min(SEARCH_RADIUS_M, max(210, 2.3 * radius))
    count = PROFILE_WINDOW_M // PROFILE_STEP_M
    distances = DISTANCES[count:-count]
    radii = []
    supported = 0
    for z in profiles:
        crest_limit = max(75, min(270, 0.65 * radius))
        crest = np.argmax(z[:int(crest_limit / PROFILE_STEP_M) + 1])
        inner = np.degrees(np.arctan((z[:-2 * count] - z[count:-count]) / PROFILE_WINDOW_M))
        outer = np.degrees(np.arctan((z[count:-count] - z[2 * count:]) / PROFILE_WINDOW_M))
        drop = inner - outer
        eligible = (
            (distances >= max(lower, DISTANCES[crest] + 3 * PROFILE_STEP_M))
            & (distances <= upper)
            & (inner >= 6)
            & (drop >= 3)
            & (np.abs(outer) <= outer_slope_degrees)
            & ((z[crest] - z[count:-count]) >= 3)
        )
        if eligible.any():
            score = drop - 2 * np.abs(np.log(distances / radius))
            selected = np.argmax(np.where(eligible, score, -np.inf))
            radii.append(distances[selected])
            supported += 1
        else:
            radii.append(min(radius, SEARCH_RADIUS_M))
    smoothed = median_filter(radii, size=3, mode="wrap")
    polygon = Polygon(zip(
        site.center.x + smoothed * np.cos(DIRECTIONS),
        site.center.y + smoothed * np.sin(DIRECTIONS),
    ))
    if not polygon.is_valid or polygon.is_empty:
        raise ValueError(f"Invalid terrain candidate for {site.oreum_id}")
    return polygon, supported, round(float(np.max(smoothed)), 2)


def build_collection(sites, reference_boundaries, dem_path):
    pending = [site for key, site in sites.items() if key not in reference_boundaries]
    if pending and dem_path is None:
        raise ValueError("Supply --dem for oreums without reference boundaries.")
    dem, grid_transform = elevation_grid(dem_path, pending) if pending else (None, None)
    polygons = {}
    features = {}
    for key, site in sites.items():
        if key in reference_boundaries:
            polygon, source_url = reference_boundaries[key]
            properties = {"boundary_status": "reference", "boundary_source_url": source_url}
        else:
            profiles = sample_profiles(site, dem, grid_transform)
            polygon, rays_5, max_radius = terrain_polygon(site, profiles, 5)
            alternate, rays_8, _ = terrain_polygon(site, profiles, 8)
            properties = {
                "boundary_status": "candidate",
                "boundary_source": "DEM slope-break profile",
                "supported_rays_5_degrees": rays_5,
                "supported_rays_8_degrees": rays_8,
                "total_rays": len(DIRECTIONS),
                "alternate_iou": round(polygon.intersection(alternate).area / polygon.union(alternate).area, 6),
                "max_radius_m": max_radius,
                "reaches_search_edge": max_radius >= SEARCH_RADIUS_M - DEM_CELL_M,
            }
        polygons[key] = polygon
        geometry = mapping(transform(polygon, TO_GEOGRAPHIC.transform, interleaved=False))
        version = hashlib.sha256(json.dumps(geometry, separators=(",", ":"), sort_keys=True).encode()).hexdigest()[:16]
        features[key] = {
            "type": "Feature",
            "geometry": geometry,
            "properties": {
                "oreum_id": key, "name_ko": site.name, "aoi_version": version,
                "registered_point": list(site.source_point),
                "registered_point_inside": polygon.covers(site.center),
                "area_m2": round(polygon.area, 2),
                "reference_area_m2": site.reference_area_m2,
                "reference_area_source_url": site.area_source,
                "area_ratio": round(polygon.area / site.reference_area_m2, 6),
                "overlaps": [],
                **properties,
            },
        }
    for a, b in combinations(polygons, 2):
        if not polygons[a].intersects(polygons[b]):
            continue
        shared = polygons[a].intersection(polygons[b]).area
        if shared > 0:
            for key, neighbor in ((a, b), (b, a)):
                features[key]["properties"]["overlaps"].append({
                    "oreum_id": neighbor,
                    "shared_m2": round(shared, 2),
                    "share_of_aoi": round(shared / polygons[key].area, 6),
                })
    metadata = {"search_radius_m": SEARCH_RADIUS_M, "dem_grid_m": DEM_CELL_M}
    if pending:
        with dem_path.open("rb") as stream:
            metadata["dem_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "type": "FeatureCollection",
        "metadata": metadata,
        "features": list(features.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=DATA / "oreum_locations.csv")
    parser.add_argument("--area-reference", type=Path, default=DATA / "oreum_area_reference.csv")
    parser.add_argument("--dem", type=Path, help="Elevation raster covering all candidate areas.")
    parser.add_argument("--reference-boundaries", type=Path, help="WGS84 GeoJSON with oreum_id and source_url.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        sites = read_sites(args.catalog, args.area_reference)
        references = read_reference_boundaries(args.reference_boundaries, sites)
        collection = build_collection(sites, references, args.dem)
    except (KeyError, ValueError, OSError, rasterio.errors.RasterioError) as error:
        parser.error(str(error))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=args.output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(collection, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
            stream.close()
            temporary.replace(args.output)
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
