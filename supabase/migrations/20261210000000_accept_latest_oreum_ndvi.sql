begin;

-- Keep historical missing observations recorded under the original 60% cutoff.
alter table public.oreum_ndvi_observations
    drop constraint oreum_ndvi_quality_matches_value,
    add constraint oreum_ndvi_quality_matches_value check (
        (quality_status = 'ok' and target_area_m2 > 0 and valid_fraction >= 0.424 and ndvi is not null)
        or (quality_status = 'insufficient_valid_area' and target_area_m2 > 0 and valid_fraction < 0.60 and ndvi is null)
        or (quality_status = 'no_target_area' and target_area_m2 = 0 and valid_fraction = 0 and ndvi is null)
    );

alter table public.oreum_ndvi_run_results
    drop constraint oreum_ndvi_quality_matches_value,
    add constraint oreum_ndvi_quality_matches_value check (
        (quality_status = 'ok' and target_area_m2 > 0 and valid_fraction >= 0.424 and ndvi is not null)
        or (quality_status = 'insufficient_valid_area' and target_area_m2 > 0 and valid_fraction < 0.60 and ndvi is null)
        or (quality_status = 'no_target_area' and target_area_m2 = 0 and valid_fraction = 0 and ndvi is null)
    );

create or replace view public.oreum_ndvi_latest_valid
with (security_invoker = true) as
select distinct on (oreum_id, metric_scope) observation.*
from public.oreum_ndvi_observations as observation
where quality_status = 'ok' and ndvi is not null
order by oreum_id, metric_scope, observed_at desc, valid_fraction desc, granule_id, aoi_version;

revoke all on public.oreum_ndvi_latest_valid from public, anon, authenticated;
grant select on public.oreum_ndvi_latest_valid to service_role;

notify pgrst, 'reload schema';

commit;
