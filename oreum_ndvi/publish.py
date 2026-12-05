"""Validate NDVI records and optionally upsert them through the Supabase Data API."""

import argparse
import json
import os
import re
from datetime import date, datetime, timezone
from math import isclose
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .pipeline_data import report

TABLE = "oreum_ndvi_observations"
RUNS = "oreum_ndvi_runs"
RUN_RESULTS = "oreum_ndvi_run_results"
IDENTITY = ("oreum_id", "granule_id", "aoi_version", "metric_scope")
COLUMNS = {
    *IDENTITY, "observed_at", "boundary_status", "collection", "tile_id",
    "land_cover_version", "ndvi", "target_area_m2", "valid_area_m2",
    "valid_fraction", "valid_pixels", "quality_status",
}
BATCH_SIZE = 250


def validate_records(document):
    records = document.get("records")
    if not isinstance(records, list):
        raise ValueError("Expected an observations JSON document with a records list.")
    seen = set()
    for row in records:
        if not isinstance(row, dict) or row.keys() != COLUMNS:
            raise ValueError("Observation columns do not match the Supabase migration.")
        key = tuple(row[column] for column in IDENTITY)
        if any(not isinstance(value, str) or not value.strip() for value in key) or key in seen:
            raise ValueError(f"Invalid or duplicate observation identity: {key!r}")
        seen.add(key)
    return records


class SupabaseDataAPI:
    def __init__(self, session, project_url, api_key):
        parsed = urlsplit(project_url)
        if (
            parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")
        ):
            raise ValueError("SUPABASE_URL must be the HTTPS project URL.")
        self.session = session
        self.base_url = f"{project_url.rstrip('/')}/rest/v1"
        self.headers = {"apikey": api_key}
        if api_key.startswith("eyJ"):
            self.headers["Authorization"] = f"Bearer {api_key}"
        elif not api_key.startswith("sb_secret_"):
            raise ValueError("Provide a Supabase server secret or legacy service_role key.")

    def request(self, send, table, *, prefer=None, **options):
        headers = self.headers.copy()
        if prefer:
            headers["Prefer"] = prefer
        try:
            response = send(
                f"{self.base_url}/{table}", headers=headers,
                timeout=(15, 60), allow_redirects=False, **options,
            )
        except requests.RequestException as error:
            raise RuntimeError(f"Supabase {table} request failed ({type(error).__name__}).") from None
        if not 200 <= response.status_code < 300:
            detail = ""
            try:
                code = response.json().get("code")
                if isinstance(code, str) and re.fullmatch(r"(?:[A-Z0-9]{5}|PGRST[0-9]{3})", code):
                    detail = f" ({code})"
            except (ValueError, AttributeError):
                pass
            raise RuntimeError(
                f"Supabase {table} returned HTTP {response.status_code}{detail}. "
                "Check the project URL, server key and table migration."
            )
        return response

    def write_rows(self, table, identity, records, *, resolution="merge-duplicates"):
        for offset in range(0, len(records), BATCH_SIZE):
            self.request(
                self.session.post, table, params={"on_conflict": ",".join(identity)},
                prefer=f"resolution={resolution},return=minimal", json=records[offset:offset + BATCH_SIZE],
            )


def upsert_records(session, project_url, api_key, records):
    SupabaseDataAPI(session, project_url, api_key).write_rows(TABLE, IDENTITY, records)


def parse_run_id(value):
    if not re.fullmatch(r"[1-9][0-9]*-[1-9][0-9]*", value):
        raise argparse.ArgumentTypeError("Use the Actions run ID and attempt joined with a hyphen.")
    return value


def start_run(api, run_id, start, end):
    api.write_rows(RUNS, ("run_id",), [{
        "run_id": run_id, "start_date_kst": start.isoformat(), "end_date_kst": end.isoformat(),
    }], resolution="ignore-duplicates")
    report("Supabase 실행 시작", f"실행 ID {run_id}", f"조회 기간 {start} ~ {end} KST")


def finish_run(api, run_id, *, status, record_count=None):
    response = api.request(
        api.session.patch, RUNS, prefer="return=representation",
        params={"run_id": f"eq.{run_id}", "status": "eq.running", "select": "run_id,status,record_count"},
        json={"status": status, "finished_at": datetime.now(timezone.utc).isoformat(), "record_count": record_count},
    )
    updated = response.json()
    if status == "succeeded" and updated != [{"run_id": run_id, "status": status, "record_count": record_count}]:
        raise RuntimeError("Supabase did not confirm completion of the NDVI run.")
    if updated:
        report("Supabase 실행 상태", f"실행 ID {run_id} · 상태 {status}")


def verify_run_rows(api, table, run_id, records):
    remaining = {tuple(row[column] for column in IDENTITY): row for row in records}
    params = {
        "run_id": f"eq.{run_id}", "select": ",".join((*IDENTITY, "ndvi", "quality_status")),
        "order": ",".join(IDENTITY), "limit": BATCH_SIZE,
    }
    offset = 0
    while True:
        rows = api.request(api.session.get, table, params={**params, "offset": offset}).json()
        if not rows:
            break
        for row in rows:
            expected = remaining.pop(tuple(row[column] for column in IDENTITY), None)
            if expected is None or expected["quality_status"] != row["quality_status"]:
                raise RuntimeError(f"Supabase {table} returned a different observation for the run.")
            expected_ndvi, actual_ndvi = expected["ndvi"], row["ndvi"]
            if expected_ndvi is None or actual_ndvi is None:
                matches = expected_ndvi is actual_ndvi
            else:
                matches = isclose(expected_ndvi, actual_ndvi, rel_tol=0, abs_tol=1e-12)
            if not matches:
                raise RuntimeError(f"Supabase {table} returned a different NDVI value for the run.")
        offset += len(rows)
    if remaining:
        raise RuntimeError(f"Supabase {table} is missing {len(remaining)} observations for the run.")


def publish_run(api, run_id, document, records):
    expected_run = {
        "run_id": run_id, "status": "running", "start_date_kst": document["start_date_kst"],
        "end_date_kst": document["end_date_kst"],
    }
    runs = api.request(
        api.session.get, RUNS, params={"run_id": f"eq.{run_id}", "select": ",".join(expected_run)},
    ).json()
    if runs != [expected_run]:
        raise RuntimeError("Start a matching NDVI run before publishing its observations.")

    tracked_records = [{**row, "run_id": run_id} for row in records]
    api.write_rows(RUN_RESULTS, ("run_id", *IDENTITY), tracked_records, resolution="ignore-duplicates")
    verify_run_rows(api, RUN_RESULTS, run_id, tracked_records)
    api.write_rows(TABLE, IDENTITY, tracked_records)
    verify_run_rows(api, TABLE, run_id, tracked_records)
    finish_run(api, run_id, status="succeeded", record_count=len(records))
    report(
        "3. Supabase 저장", f"실행 ID {run_id}",
        f"회차별 결과 조회 {len(records)}건 · 최신 관측 조회 {len(records)}건",
    )


def supabase_credentials():
    project_url = os.environ.get("SUPABASE_URL", "").strip()
    key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not project_url or not key:
        raise RuntimeError("Set SUPABASE_URL and SUPABASE_SECRET_KEY (or SUPABASE_SERVICE_ROLE_KEY).")
    return project_url, key


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--observations", type=Path)
    operation.add_argument("--start-run", type=date.fromisoformat, nargs=2, metavar=("START_DATE", "END_DATE"))
    operation.add_argument("--fail-run", action="store_true")
    parser.add_argument("--publish", action="store_true", help="Write to Supabase.")
    parser.add_argument("--run-id", type=parse_run_id)
    args = parser.parse_args()
    if args.start_run or args.fail_run:
        if not args.run_id:
            parser.error("Use --run-id to start or finish an Actions run.")
        if args.start_run and args.start_run[0] > args.start_run[1]:
            parser.error("End date must be on or after start date.")
        project_url, key = supabase_credentials()
        with requests.Session() as session:
            api = SupabaseDataAPI(session, project_url, key)
            if args.start_run:
                start_run(api, args.run_id, *args.start_run)
            else:
                finish_run(api, args.run_id, status="failed")
        return

    document = json.loads(args.observations.read_text(encoding="utf-8"))
    records = validate_records(document)
    if args.publish and args.run_id:
        project_url, key = supabase_credentials()
        with requests.Session() as session:
            publish_run(SupabaseDataAPI(session, project_url, key), args.run_id, document, records)
        return
    if args.publish and records:
        project_url, key = supabase_credentials()
        with requests.Session() as session:
            upsert_records(session, project_url, key, records)
    mode = "Supabase upsert" if args.publish else "저장 미리보기"
    report("3. Supabase 저장", f"{mode} · 레코드 {len(records)}건",
           f"중복 방지 키 {', '.join(IDENTITY)}")


if __name__ == "__main__":
    main()
