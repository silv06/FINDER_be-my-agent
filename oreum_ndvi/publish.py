"""Validate NDVI records and optionally upsert them through the Supabase Data API."""

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import requests

from .pipeline_data import report

TABLE = "oreum_ndvi_observations"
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


def upsert_records(session, project_url, api_key, records):
    parsed = urlsplit(project_url)
    if (
        parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
        or parsed.query or parsed.fragment or parsed.path not in ("", "/")
    ):
        raise ValueError("SUPABASE_URL must be the HTTPS project URL.")
    headers = {"apikey": api_key, "Prefer": "resolution=merge-duplicates,return=minimal"}
    if api_key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {api_key}"
    elif not api_key.startswith("sb_secret_"):
        raise ValueError("Provide a Supabase server secret or legacy service_role key.")

    for offset in range(0, len(records), BATCH_SIZE):
        response = session.post(
            f"{project_url.rstrip('/')}/rest/v1/{TABLE}",
            params={"on_conflict": ",".join(IDENTITY)},
            headers=headers, json=records[offset:offset + BATCH_SIZE],
            timeout=(15, 60), allow_redirects=False,
        )
        if not 200 <= response.status_code < 300:
            raise RuntimeError(
                f"Supabase upsert failed with HTTP {response.status_code} after {offset} rows. "
                "Check the project URL, server key and table migration."
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--publish", action="store_true", help="Write to Supabase.")
    args = parser.parse_args()
    records = validate_records(json.loads(args.observations.read_text(encoding="utf-8")))
    if args.publish and records:
        project_url = os.environ.get("SUPABASE_URL", "").strip()
        key = (os.environ.get("SUPABASE_SECRET_KEY") or os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
        if not project_url or not key:
            raise RuntimeError("Set SUPABASE_URL and SUPABASE_SECRET_KEY (or SUPABASE_SERVICE_ROLE_KEY).")
        with requests.Session() as session:
            upsert_records(session, project_url, key, records)
    mode = "Supabase upsert" if args.publish else "저장 미리보기"
    report("3. Supabase 저장", f"{mode} · 레코드 {len(records)}건",
           f"중복 방지 키 {', '.join(IDENTITY)}")


if __name__ == "__main__":
    main()
