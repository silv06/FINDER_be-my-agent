"""Find HLS v2 acquisitions for the specified Korean calendar dates."""

import argparse
import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import earthaccess

from .pipeline_data import DEFAULT_AOIS, read_areas, report, write_json

BANDS = {
    "HLSL30": {"red": "B04", "nir": "B05", "fmask": "Fmask"},
    "HLSS30": {"red": "B04", "nir": "B8A", "fmask": "Fmask"},
}
GRANULE_PATTERN = re.compile(r"HLS\.([LS]30)\.T([0-9]{2}[A-Z]{3})\.[0-9]{7}T[0-9]{6}\.v2\.0")
ASSET_HOST = "data.lpdaac.earthdatacloud.nasa.gov"
SEOUL = ZoneInfo("Asia/Seoul")


def utc_window(start, end):
    if end < start:
        raise ValueError("End date must be on or after start date.")
    return (
        datetime.combine(start, time.min, tzinfo=SEOUL).astimezone(timezone.utc),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=SEOUL).astimezone(timezone.utc),
    )


def observed_time(value):
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("The HLS observation time is missing its time zone.")
    return instant.astimezone(timezone.utc)


def band_filename(granule_id, band):
    return f"{granule_id}.{band}.tif"


def valid_asset_url(url, granule_id, band):
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc == ASSET_HOST
        and not parsed.query and not parsed.fragment
        and PurePosixPath(parsed.path).name == band_filename(granule_id, band)
    )


def collect(areas, digest, start_date, end_date, search=earthaccess.search_data):
    start, end = utc_window(start_date, end_date)
    west, south, east, north = zip(*(area.geometry.bounds for area in areas))
    bbox = min(west), min(south), max(east), max(north)
    records = {}
    for collection, bands in BANDS.items():
        for granule in search(
            short_name=collection, version="2.0", bounding_box=bbox,
            temporal=(start.isoformat(), end.isoformat()),
        ):
            metadata = granule["umm"]
            granule_id = metadata["GranuleUR"]
            identity = GRANULE_PATTERN.fullmatch(granule_id)
            if identity is None or f"HLS{identity[1]}" != collection:
                raise ValueError(f"Unexpected HLS v2 identifier for {collection}: {granule_id}")
            instant = observed_time(metadata["TemporalExtent"]["RangeDateTime"]["BeginningDateTime"])
            if not start <= instant < end:
                continue
            links = granule.data_links(access="external")
            assets = {}
            for kind, band in bands.items():
                matches = {url for url in links if valid_asset_url(url, granule_id, band)}
                if len(matches) != 1:
                    raise ValueError(f"Expected one HTTPS {band} COG for {granule_id}")
                assets[kind] = matches.pop()
            record = {
                "collection": collection, "granule_id": granule_id, "tile_id": identity[2],
                "observed_at": instant.isoformat(), "assets": assets,
            }
            if granule_id in records and records[granule_id] != record:
                raise ValueError(f"Conflicting CMR records for {granule_id}")
            records[granule_id] = record
    return {
        "aoi_sha256": digest,
        "start_date_kst": start_date.isoformat(), "end_date_kst": end_date.isoformat(),
        "time_start_utc": start.isoformat(), "time_end_exclusive_utc": end.isoformat(),
        "search_bbox": bbox,
        "granules": sorted(records.values(), key=lambda g: (g["observed_at"], g["granule_id"])),
    }


def collect_latest(areas, digest, today, search=earthaccess.search_data):
    catalog = collect(areas, digest, today - timedelta(days=6), today, search)
    dated_granules = [
        (observed_time(granule["observed_at"]).astimezone(SEOUL).date(), granule)
        for granule in catalog["granules"]
    ]
    if not dated_granules:
        return catalog

    latest = max(day for day, _ in dated_granules)
    start, end = utc_window(latest, latest)
    return {
        **catalog,
        "start_date_kst": latest.isoformat(),
        "end_date_kst": latest.isoformat(),
        "time_start_utc": start.isoformat(),
        "time_end_exclusive_utc": end.isoformat(),
        "granules": [granule for day, granule in dated_granules if day == latest],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", type=date.fromisoformat)
    parser.add_argument("--end-date", type=date.fromisoformat)
    parser.add_argument("--latest", action="store_true", help="Select the newest observation day in the past seven KST dates.")
    parser.add_argument("--aois", type=Path, default=DEFAULT_AOIS)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.latest and (args.start_date or args.end_date):
        parser.error("Use --latest or a start and end date.")
    if not args.latest and (not args.start_date or not args.end_date):
        parser.error("Provide both --start-date and --end-date, or use --latest.")

    areas, digest = read_areas(args.aois)
    if args.latest:
        catalog = collect_latest(areas, digest, datetime.now(SEOUL).date())
    else:
        catalog = collect(areas, digest, args.start_date, args.end_date)
    write_json(args.output, catalog)
    counts = Counter(record["collection"] for record in catalog["granules"])
    report("1. HLS 수집 목록",
           f"관측 범위 {catalog['start_date_kst']} ~ {catalog['end_date_kst']} KST",
           f"오름 {len(areas)}개 · Landsat {counts['HLSL30']}건 · Sentinel-2 {counts['HLSS30']}건",
           "관측별 적색·근적외선·Fmask HTTPS 주소 기록")


if __name__ == "__main__":
    main()
