begin;

create table if not exists public.oreum_ndvi_runs (
    run_id text primary key check (run_id ~ '^[1-9][0-9]*-[1-9][0-9]*$'),
    start_date_kst date not null,
    end_date_kst date not null check (end_date_kst >= start_date_kst),
    started_at timestamptz not null default now(),
    finished_at timestamptz,
    status text not null default 'running',
    record_count integer check (record_count >= 0),
    constraint oreum_ndvi_run_completion check (
        (status = 'running' and finished_at is null)
        or (status in ('succeeded', 'failed') and finished_at is not null and finished_at >= started_at)
    ),
    constraint oreum_ndvi_success_has_record_count check (status <> 'succeeded' or record_count is not null)
);

-- Recreate the original observation table when applying this file directly in the SQL Editor.
create table if not exists public.oreum_ndvi_observations (
    oreum_id text not null,
    granule_id text not null,
    aoi_version text not null,
    metric_scope text not null check (metric_scope in ('all_land', 'mapped_vegetation')),
    observed_at timestamptz not null,
    boundary_status text not null check (boundary_status in ('candidate', 'reference')),
    collection text not null check (collection in ('HLSL30', 'HLSS30')),
    tile_id text not null,
    land_cover_version text not null,
    ndvi double precision check (ndvi between -1 and 1),
    target_area_m2 bigint not null check (target_area_m2 >= 0),
    valid_area_m2 bigint not null check (valid_area_m2 between 0 and target_area_m2),
    valid_fraction double precision not null check (valid_fraction between 0 and 1),
    valid_pixels integer not null check (valid_pixels >= 0),
    quality_status text not null,
    primary key (oreum_id, granule_id, aoi_version, metric_scope),
    constraint oreum_ndvi_quality_matches_value check (
        (quality_status = 'ok' and target_area_m2 > 0 and valid_fraction >= 0.60 and ndvi is not null)
        or (quality_status = 'insufficient_valid_area' and target_area_m2 > 0 and valid_fraction < 0.60 and ndvi is null)
        or (quality_status = 'no_target_area' and target_area_m2 = 0 and valid_fraction = 0 and ndvi is null)
    )
);

-- Legacy observations can have no associated workflow run.
alter table public.oreum_ndvi_observations
    add column if not exists run_id text references public.oreum_ndvi_runs (run_id);

create index if not exists oreum_ndvi_observations_by_oreum_time
    on public.oreum_ndvi_observations (oreum_id, observed_at desc);

create table if not exists public.oreum_ndvi_run_results (
    like public.oreum_ndvi_observations including constraints,
    primary key (run_id, oreum_id, granule_id, aoi_version, metric_scope),
    foreign key (run_id) references public.oreum_ndvi_runs (run_id)
);

comment on column public.oreum_ndvi_runs.run_id is 'GitHub Actions GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT joined with a hyphen.';

alter table public.oreum_ndvi_runs enable row level security;
alter table public.oreum_ndvi_observations enable row level security;
alter table public.oreum_ndvi_run_results enable row level security;

revoke all on table public.oreum_ndvi_runs, public.oreum_ndvi_observations, public.oreum_ndvi_run_results
    from public, anon, authenticated;
grant select, insert, update on table public.oreum_ndvi_runs, public.oreum_ndvi_observations to service_role;
revoke all on table public.oreum_ndvi_run_results from service_role;
grant select, insert on table public.oreum_ndvi_run_results to service_role;

commit;
