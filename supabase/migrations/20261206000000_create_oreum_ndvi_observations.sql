create table public.oreum_ndvi_observations (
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

create index oreum_ndvi_observations_by_oreum_time
    on public.oreum_ndvi_observations (oreum_id, observed_at desc);

alter table public.oreum_ndvi_observations enable row level security;
revoke all on table public.oreum_ndvi_observations from public, anon, authenticated;
grant select, insert, update on table public.oreum_ndvi_observations to service_role;
