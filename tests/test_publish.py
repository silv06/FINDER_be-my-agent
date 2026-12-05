import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from oreum_ndvi.publish import (
    IDENTITY, RUN_RESULTS, TABLE, SupabaseDataAPI, finish_run, main, publish_run, upsert_records,
    validate_records,
)


OBSERVATION = {
    "oreum_id": "abu", "granule_id": "HLS.L30.T52SBC.2024137T021358.v2.0",
    "aoi_version": "tested", "metric_scope": "all_land", "observed_at": "2024-05-16T02:14:08+00:00",
    "boundary_status": "candidate", "collection": "HLSL30", "tile_id": "52SBC",
    "land_cover_version": "test", "ndvi": 0.5, "target_area_m2": 4500,
    "valid_area_m2": 2700, "valid_fraction": 0.6, "valid_pixels": 3, "quality_status": "ok",
}
DATES = {"start_date_kst": "2024-05-16", "end_date_kst": "2024-05-16"}
RUN_ID = "123456-1"


def response(rows):
    result = Mock(status_code=200)
    result.json.return_value = rows
    return result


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

    def test_publish_verifies_history_before_updating_latest(self):
        session = Mock()
        session.post.return_value.status_code = 201
        session.get.side_effect = [
            response([{"run_id": RUN_ID, "status": "running", **DATES}]),
            response([{**OBSERVATION, "ndvi": 0.5000000000000001}]),
            response([]),
            response([OBSERVATION]),
            response([]),
        ]
        session.patch.return_value = response([{"run_id": RUN_ID, "status": "succeeded", "record_count": 1}])
        api = SupabaseDataAPI(session, "https://finder-test.supabase.co", "sb_secret_test_only")

        publish_run(api, RUN_ID, DATES, [OBSERVATION])

        history, latest = session.post.call_args_list
        self.assertTrue(history.args[0].endswith("/" + RUN_RESULTS))
        self.assertEqual(history.kwargs["params"], {"on_conflict": ",".join(("run_id", *IDENTITY))})
        self.assertIn("resolution=ignore-duplicates", history.kwargs["headers"]["Prefer"])
        self.assertTrue(latest.args[0].endswith("/" + TABLE))
        self.assertEqual(latest.kwargs["params"], {"on_conflict": ",".join(IDENTITY)})
        self.assertEqual(latest.kwargs["json"], [{**OBSERVATION, "run_id": RUN_ID}])
        self.assertEqual(
            [call.kwargs["params"].get("offset") for call in session.get.call_args_list],
            [None, 0, 1, 0, 1],
        )
        self.assertEqual(session.patch.call_args.kwargs["json"]["record_count"], 1)

    def test_missing_history_blocks_the_latest_upsert(self):
        session = Mock()
        session.post.return_value.status_code = 201
        session.get.side_effect = [
            response([{"run_id": RUN_ID, "status": "running", **DATES}]),
            response([]),
        ]
        api = SupabaseDataAPI(session, "https://finder-test.supabase.co", "sb_secret_test_only")

        with self.assertRaisesRegex(RuntimeError, "missing 1 observations"):
            publish_run(api, RUN_ID, DATES, [OBSERVATION])

        session.post.assert_called_once()
        self.assertTrue(session.post.call_args.args[0].endswith("/" + RUN_RESULTS))
        session.patch.assert_not_called()

    def test_failure_update_only_targets_an_in_progress_run(self):
        session = Mock()
        session.patch.return_value = response([])
        api = SupabaseDataAPI(session, "https://finder-test.supabase.co", "sb_secret_test_only")

        finish_run(api, RUN_ID, status="failed")

        self.assertEqual(session.patch.call_args.kwargs["params"]["status"], "eq.running")
