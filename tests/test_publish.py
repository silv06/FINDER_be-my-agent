import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from oreum_ndvi.publish import IDENTITY, main, upsert_records, validate_records


OBSERVATION = {
    "oreum_id": "abu", "granule_id": "HLS.L30.T52SBC.2024137T021358.v2.0",
    "aoi_version": "tested", "metric_scope": "all_land", "observed_at": "2024-05-16T02:14:08+00:00",
    "boundary_status": "candidate", "collection": "HLSL30", "tile_id": "52SBC",
    "land_cover_version": "test", "ndvi": 0.5, "target_area_m2": 4500,
    "valid_area_m2": 2700, "valid_fraction": 0.6, "valid_pixels": 3, "quality_status": "ok",
}


class PublishTests(unittest.TestCase):
    def test_repeat_uses_identical_upsert_key_and_secret_header(self):
        session = Mock()
        session.post.return_value.status_code = 201
        for _ in range(2):
            upsert_records(session, "https://finder-test.supabase.co", "sb_secret_test_only", [OBSERVATION])
        first, second = session.post.call_args_list
        self.assertEqual(first, second)
        self.assertEqual(first.args[0], "https://finder-test.supabase.co/rest/v1/oreum_ndvi_observations")
        self.assertEqual(first.kwargs["params"], {"on_conflict": ",".join(IDENTITY)})
        self.assertIn("resolution=merge-duplicates", first.kwargs["headers"]["Prefer"])
        self.assertNotIn("Authorization", first.kwargs["headers"])
        self.assertFalse(first.kwargs["allow_redirects"])

    def test_legacy_service_role_uses_both_headers(self):
        session = Mock()
        session.post.return_value.status_code = 201
        upsert_records(session, "https://finder-test.supabase.co", "eyJ-test-only", [OBSERVATION])
        self.assertEqual(session.post.call_args.kwargs["headers"]["Authorization"], "Bearer eyJ-test-only")

    def test_preview_never_creates_an_http_session(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "observations.json"
            path.write_text(json.dumps({"records": [OBSERVATION]}))
            with patch("sys.argv", ["publish", "--observations", str(path)]), patch(
                "oreum_ndvi.publish.requests.Session"
            ) as session:
                main()
                session.assert_not_called()

    def test_duplicate_input_is_rejected_before_upload(self):
        with self.assertRaisesRegex(ValueError, "duplicate observation identity"):
            validate_records({"records": [OBSERVATION, OBSERVATION]})
