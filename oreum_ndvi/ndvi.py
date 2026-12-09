"""Measure area-weighted NDVI from aligned HLS v2 observations."""

import argparse
import json
import math
import os
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

import earthaccess
import numpy as np
import rasterio
from affine import Affine
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.warp import Resampling, reproject
from rasterio.windows import Window, from_bounds, transform as window_transform
from shapely import transform
from shapely.geometry import box

from .catalog import BANDS, GRANULE_PATTERN, observed_time, valid_asset_url
from .pipeline_data import DEFAULT_AOIS, read_areas, report, write_json

PIXEL_M = 30
PIXEL_AREA_M2 = PIXEL_M ** 2
SUBDIVISIONS = 6
SUBPIXEL_AREA_M2 = (PIXEL_M // SUBDIVISIONS) ** 2
PIXEL_TARGET_THRESHOLD = 0.50
OBSERVATION_VALID_THRESHOLD = 0.424
REFLECTANCE_SCALE = 0.0001
REFLECTANCE_FILL = -9999
FMASK_FILL = 255
LAND_CLASSES = (10, 20, 30, 40, 50, 60, 70, 90, 95, 100)
VEGETATION_CLASSES = (10, 20, 30, 90, 95, 100)


def clear_fmask(qa):
    # HLS v2 bits 1–5: cloud, cloud adjacency, shadow, snow/ice, water.
    # Bits 6–7 both set means high aerosol. Bit 0 is reserved.
    return (qa != FMASK_FILL) & ((qa & 0b00111110) == 0) & ((qa & 0b11000000) != 0b11000000)


def measure(weights, ndvi, valid_spectrum):
    eligible = weights >= (PIXEL_AREA_M2 * PIXEL_TARGET_THRESHOLD)
    valid = eligible & valid_spectrum
    target_area = int(weights[eligible].sum())
    valid_area = int(weights[valid].sum())
    fraction = valid_area / target_area if target_area else 0.0
    value = None
    if not target_area:
        status = "no_target_area"
    elif fraction < OBSERVATION_VALID_THRESHOLD:
        status = "insufficient_valid_area"
    else:
        status = "ok"
        value = float(np.average(ndvi[valid], weights=weights[valid]))
    return {
        "ndvi": value, "target_area_m2": target_area, "valid_area_m2": valid_area,
        "valid_fraction": fraction, "valid_pixels": int(valid.sum()), "quality_status": status,
    }


def full_window(geometry, grid):
    window = from_bounds(*geometry.bounds, transform=grid)
    left = math.floor(window.col_off)
    top = math.floor(window.row_off)
    return Window(
        left, top,
        math.ceil(window.col_off + window.width) - left,
        math.ceil(window.row_off + window.height) - top,
    )


def target_weights(geometry, window, hls, land_cover):
    height, width = int(window.height), int(window.width)
    fine_shape = (height * SUBDIVISIONS, width * SUBDIVISIONS)
    coarse_transform = window_transform(window, hls.transform)
    fine_transform = coarse_transform @ Affine.scale(1 / SUBDIVISIONS, 1 / SUBDIVISIONS)
    inside = rasterize(
        [(geometry, 1)], out_shape=fine_shape, transform=fine_transform, dtype="uint8",
    ).astype(bool)
    cover = np.zeros(fine_shape, dtype="uint8")
    reproject(
        rasterio.band(land_cover, 1), cover, dst_transform=fine_transform, dst_crs=hls.crs,
        dst_nodata=0, resampling=Resampling.nearest,
    )
    for scope, classes in (("all_land", LAND_CLASSES), ("mapped_vegetation", VEGETATION_CLASSES)):
        mask = inside & np.isin(cover, classes)
        counts = mask.reshape(height, SUBDIVISIONS, width, SUBDIVISIONS).sum(axis=(1, 3))
        yield scope, counts * SUBPIXEL_AREA_M2


def read_spectrum(red, nir, fmask, window):
    a = red.read(1, window=window, boundless=True, fill_value=REFLECTANCE_FILL).astype("float32")
    b = nir.read(1, window=window, boundless=True, fill_value=REFLECTANCE_FILL).astype("float32")
    qa = fmask.read(1, window=window, boundless=True, fill_value=FMASK_FILL)
    a *= REFLECTANCE_SCALE
    b *= REFLECTANCE_SCALE
    total = a + b
    valid = clear_fmask(qa) & np.isfinite(a) & np.isfinite(b) & (a >= 0) & (b >= 0) & (total > 0)
    ndvi = np.zeros(a.shape, dtype="float32")
    np.divide(b - a, total, out=ndvi, where=valid)
    return ndvi, valid


def validate_grid(red, nir, fmask):
    projection = red.crs
    affine = red.transform
    if not projection or not projection.is_projected or (
        affine.a != PIXEL_M or affine.e != -PIXEL_M or affine.b or affine.d
    ):
        raise ValueError("Expected the projected native HLS 30 m raster grid.")
    for band in (nir, fmask):
        if band.crs != projection or band.transform != affine or band.shape != red.shape:
            raise ValueError("HLS red, NIR and Fmask COGs must share the same grid.")


def measure_granule(granule, paths, areas, land_cover, land_cover_version):
    with (
        rasterio.open(paths["red"]) as red,
        rasterio.open(paths["nir"]) as nir,
        rasterio.open(paths["fmask"]) as fmask,
    ):
        validate_grid(red, nir, fmask)
        to_hls = Transformer.from_crs("EPSG:4326", red.crs, always_xy=True)
        tile = box(*red.bounds)
        for area in areas:
            geometry = transform(area.geometry, to_hls.transform, interleaved=False)
            if geometry.intersection(tile).area == 0:
                continue
            # The full AOI sets the denominator even when the tile misses part of it.
            window = full_window(geometry, red.transform)
            ndvi, valid = read_spectrum(red, nir, fmask, window)
            for scope, weights in target_weights(geometry, window, red, land_cover):
                yield {
                    "oreum_id": area.oreum_id, "granule_id": granule["granule_id"],
                    "aoi_version": area.aoi_version, "metric_scope": scope,
                    "observed_at": observed_time(granule["observed_at"]).isoformat(),
                    "boundary_status": area.boundary_status, "collection": granule["collection"],
                    "tile_id": granule["tile_id"], "land_cover_version": land_cover_version,
                    **measure(weights, ndvi, valid),
                }


def download_granule(session, granule, directory):
    granule_id = granule["granule_id"]
    identity = GRANULE_PATTERN.fullmatch(granule_id)
    if identity is None or f"HLS{identity[1]}" != granule["collection"] or identity[2] != granule["tile_id"]:
        raise ValueError(f"Inconsistent HLS granule metadata for {granule_id}")
    bands = BANDS[granule["collection"]]
    assets = granule["assets"]
    if assets.keys() != bands.keys() or any(
        not valid_asset_url(assets[kind], granule_id, band) for kind, band in bands.items()
    ):
        raise ValueError(f"Invalid NASA HLS band URLs for {granule_id}")
    paths = {}
    for kind, url in assets.items():
        path = directory / f"{kind}.tif"
        with session.get(url, stream=True, timeout=(20, 120)) as response:
            response.raise_for_status()
            with path.open("wb") as stream:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    stream.write(chunk)
        paths[kind] = path
    return paths


def earthdata_session():
    if not (
        os.environ.get("EARTHDATA_TOKEN")
        or (os.environ.get("EARTHDATA_USERNAME") and os.environ.get("EARTHDATA_PASSWORD"))
    ):
        raise RuntimeError("Set EARTHDATA_TOKEN or EARTHDATA_USERNAME and EARTHDATA_PASSWORD to download HLS.")
    if not earthaccess.login(strategy="environment").authenticated:
        raise RuntimeError("Earthdata Login did not authenticate.")
    return earthaccess.get_requests_https_session()


def run(args):
    catalog = json.loads(args.catalog.read_text(encoding="utf-8"))
    areas, digest = read_areas(args.aois)
    if catalog["aoi_sha256"] != digest:
        raise ValueError("The GeoJSON changed after HLS collection. Collect again with the same GeoJSON.")
    records = []
    if catalog["granules"]:
        with earthdata_session() as session, rasterio.open(args.land_cover) as land_cover:
            for granule in catalog["granules"]:
                with TemporaryDirectory(prefix="finder-hls-") as scratch:
                    paths = download_granule(session, granule, Path(scratch))
                    records.extend(measure_granule(granule, paths, areas, land_cover, args.land_cover_version))
                print(f"Measured HLS acquisition {granule['granule_id']}", flush=True)
    write_json(args.output, {
        "aoi_sha256": digest, "land_cover_version": args.land_cover_version,
        "start_date_kst": catalog["start_date_kst"], "end_date_kst": catalog["end_date_kst"],
        "records": records,
    })
    counts = Counter(row["quality_status"] for row in records)
    report("2. 오름 NDVI 계산",
           f"육상 전체·식생 구역별 기록 {len(records)}건",
           f"대상 픽셀 {PIXEL_TARGET_THRESHOLD:.0%} · 관측 유효 면적 {OBSERVATION_VALID_THRESHOLD:.1%}",
           f"통과 {counts['ok']}건 · 유효 면적 미달 {counts['insufficient_valid_area']}건 · 대상 면적 없음 {counts['no_target_area']}건")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--aois", type=Path, default=DEFAULT_AOIS)
    parser.add_argument("--land-cover", type=Path, required=True)
    parser.add_argument("--land-cover-version", required=True)
    parser.add_argument("--output", type=Path, required=True)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
