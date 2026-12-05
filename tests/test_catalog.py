import unittest
from datetime import date, datetime, timezone

from shapely.geometry import box

from oreum_ndvi.catalog import ASSET_HOST, BANDS, collect, utc_window
from oreum_ndvi.pipeline_data import Area


class Granule(dict):
    def __init__(self, collection, granule_id, time):
        super().__init__(umm={
            "GranuleUR": granule_id,
            "TemporalExtent": {"RangeDateTime": {"BeginningDateTime": time}},
        })
        self.links = [
            f"https://{ASSET_HOST}/lp-prod-protected/{granule_id}/{granule_id}.{band}.tif"
            for band in (*BANDS[collection].values(), "B09")
        ]

    def data_links(self, access):
        assert access == "external"
        return self.links


class CatalogTests(unittest.TestCase):
    def test_kst_dates_use_exclusive_midnight_end(self):
        start, end = utc_window(date(2024, 5, 16), date(2024, 5, 16))
        self.assertEqual(start, datetime(2024, 5, 15, 15, tzinfo=timezone.utc))
        self.assertEqual(end, datetime(2024, 5, 16, 15, tzinfo=timezone.utc))

    def test_catalog_keeps_only_needed_bands_and_distinct_observations(self):
        aoi = Area("abu", "version", "candidate", box(126.76, 33.43, 126.8, 33.47))
        l30 = Granule("HLSL30", "HLS.L30.T52SBC.2024137T021358.v2.0", "2024-05-16T02:14:08Z")
        s30 = Granule("HLSS30", "HLS.S30.T52SBC.2024137T021521.v2.0", "2024-05-16T02:28:07Z")
        acquired_next_day = Granule("HLSS30", "HLS.S30.T52SBC.2024137T150000.v2.0", "2024-05-16T15:00:00Z")

        def search(**parameters):
            self.assertEqual(parameters["version"], "2.0")
            self.assertEqual(parameters["bounding_box"], aoi.geometry.bounds)
            return [l30, l30] if parameters["short_name"] == "HLSL30" else [s30, acquired_next_day]

        result = collect([aoi], "digest", date(2024, 5, 16), date(2024, 5, 16), search)
        first, second = result["granules"]
        self.assertTrue(first["assets"]["nir"].endswith(".B05.tif"))
        self.assertTrue(second["assets"]["nir"].endswith(".B8A.tif"))
        self.assertEqual(set(second["assets"]), {"red", "nir", "fmask"})
