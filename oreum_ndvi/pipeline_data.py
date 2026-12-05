"""Shared file contracts for the three NDVI stages."""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from shapely.geometry import MultiPolygon, Polygon, shape

DEFAULT_AOIS = Path(__file__).resolve().parents[1] / "data" / "oreum_aois.candidates.geojson"
BOUNDARY_STATUSES = {"candidate", "reference"}


@dataclass(frozen=True)
class Area:
    oreum_id: str
    aoi_version: str
    boundary_status: str
    geometry: Polygon | MultiPolygon


def read_areas(path):
    raw = path.read_bytes()
    document = json.loads(raw)
    if document["type"] != "FeatureCollection":
        raise ValueError("Supply a WGS84 GeoJSON FeatureCollection.")
    areas = []
    seen = set()
    for feature in document["features"]:
        props = feature["properties"]
        oreum_id = props["oreum_id"]
        version = props["aoi_version"]
        status = props["boundary_status"]
        geometry = shape(feature["geometry"])
        if not (
            isinstance(oreum_id, str) and oreum_id.strip() and oreum_id not in seen
            and isinstance(version, str) and version.strip()
            and status in BOUNDARY_STATUSES
            and isinstance(geometry, (Polygon, MultiPolygon))
            and not geometry.is_empty and geometry.is_valid
        ):
            raise ValueError(f"Invalid or duplicate oreum boundary: {oreum_id!r}")
        west, south, east, north = geometry.bounds
        if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
            raise ValueError(f"Expected longitude/latitude in {oreum_id}")
        seen.add(oreum_id)
        areas.append(Area(oreum_id, version, status, geometry))
    if not areas:
        raise ValueError("The GeoJSON contains no oreum boundaries.")
    return areas, hashlib.sha256(raw).hexdigest()


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def report(heading, *lines):
    message = "\n".join([f"## {heading}", "", *(f"- {line}" for line in lines), ""])
    print(message, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as stream:
            stream.write(message + "\n")
