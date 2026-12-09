import tempfile
import unittest
from pathlib import Path

import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely import transform
from shapely.geometry import box

from oreum_ndvi.ndvi import clear_fmask, measure, measure_granule
from oreum_ndvi.pipeline_data import Area

CRS = "EPSG:32652"
ORIGIN_X, ORIGIN_Y = 300000, 3700000
GRID = from_origin(ORIGIN_X, ORIGIN_Y, 30, 30)
GRANULE = {
    "granule_id": "HLS.L30.T52SBC.2024137T021358.v2.0",
    "observed_at": "2024-05-16T02:14:08Z",
    "collection": "HLSL30", "tile_id": "52SBC",
}


class NdviTests(unittest.TestCase):
    def calculate(self, red, nir, qa, cover, length=150):
        with tempfile.TemporaryDirectory() as directory:
            paths = {}
            for role, data in (("red", red), ("nir", nir), ("fmask", qa), ("cover", cover)):
                path = Path(directory) / f"{role}.tif"
                dtype = "uint8" if role in ("fmask", "cover") else "int16"
                with rasterio.open(
                    path, "w", driver="GTiff", width=len(data), height=1, count=1,
                    dtype=dtype, transform=GRID, crs=CRS,
                ) as output:
                    output.write(np.array([data], dtype=dtype), 1)
                paths[role] = path
            reference = box(ORIGIN_X, ORIGIN_Y - 30, ORIGIN_X + length, ORIGIN_Y)
            reproject = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
            area = Area("abu", "tested", "candidate", transform(reference, reproject.transform, interleaved=False))
            with rasterio.open(paths["cover"]) as crop:
                records = list(measure_granule(GRANULE, paths, [area], crop, "fixture"))
        return {row["metric_scope"]: row for row in records}

    def test_mask_excludes_cloud_water_and_high_aerosol(self):
        keys = np.array([0, 1, 2, 4, 8, 16, 32, 64, 128, 192, 255], dtype="uint8")
        np.testing.assert_array_equal(
            clear_fmask(keys), [True, True, False, False, False, False, False, True, True, False, False],
        )

    def test_target_scope_and_quality_threshold(self):
        values = self.calculate(
            [2000, 1000, 2000, 2000, 2000], [6000, 5000, 3000, 6000, 6000],
            [0, 0, 0, 2, 192], [10, 40, 10, 10, 10],
        )
        land = values["all_land"]
        self.assertEqual((land["target_area_m2"], land["valid_area_m2"], land["valid_pixels"]), (4500, 2700, 3))
        self.assertAlmostEqual(land["valid_fraction"], 0.6)
        self.assertAlmostEqual(land["ndvi"], (0.5 + 2 / 3 + 0.2) / 3)
        veg = values["mapped_vegetation"]
        self.assertEqual(veg["valid_fraction"], 0.5)
        self.assertEqual(veg["quality_status"], "ok")
        self.assertAlmostEqual(veg["ndvi"], 0.35)

    def test_accepts_ndvi_at_42_point_4_percent_coverage(self):
        weights = np.full(250, 900)
        ndvi = np.full(250, 0.5)
        record = measure(weights, ndvi, np.arange(250) < 106)
        self.assertEqual(record["valid_fraction"], 0.424)
        self.assertEqual(record["quality_status"], "ok")
        self.assertEqual(record["ndvi"], 0.5)

    def test_half_pixel_is_weighted_by_intersection_area(self):
        record = self.calculate(
            [2000, 2000, 2000], [6000, 6000, 2000], [0, 0, 0], [10, 10, 10], length=75
        )["all_land"]
        self.assertEqual((record["target_area_m2"], record["valid_area_m2"]), (2250, 2250))
        self.assertAlmostEqual(record["ndvi"], 0.4)

    def test_partial_tile_counts_missing_area_as_missing(self):
        record = self.calculate(
            [2000, 2000], [6000, 6000], [0, 0], [10, 10, 10, 10, 10],
        )["all_land"]
        self.assertEqual(record["target_area_m2"], 4500)
        self.assertEqual(record["valid_area_m2"], 1800)
        self.assertEqual(record["valid_fraction"], 0.4)
        self.assertIsNone(record["ndvi"])
