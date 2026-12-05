# HLS에서 Supabase까지 자동화

[Oreum NDVI 워크플로](../.github/workflows/oreum-ndvi.yml)를 수동으로 실행해 시작일과 종료일을 한국시간 날짜로 입력합니다. GitHub의 수동 실행 메뉴는 워크플로가 기본 브랜치에 반영된 뒤 사용할 수 있습니다. 기본 실행은 저장 미리보기이며, `publish`를 선택한 실행이 Supabase에 기록합니다. [GitHub Actions 수동 실행 이벤트](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)

## 세 실행 단계

1. **수집합니다.** `oreum_ndvi.catalog`는 한국시간 날짜 범위를 UTC로 변환해 `earthaccess`로 HLS v2의 `HLSL30`과 `HLSS30`을 조회합니다. 오름 경계를 포함하는 범위의 관측 ID와 관측 시각, 타일을 기록합니다. L30은 B04/B05, S30은 B04/B8A와 Fmask의 HTTPS 주소를 남깁니다. [earthaccess 인증](https://earthaccess.readthedocs.io/en/stable/user/howto/authenticate-with-environment-variables/) · [NASA HLS 밴드 사용 예제](https://github.com/nasa/HLS-Data-Resources/blob/main/r/HLS_Tutorial.Rmd)
2. **계산합니다.** `oreum_ndvi.ndvi`는 관측별 세 COG를 임시 다운로드하고, HLS의 원래 30m 격자에서 계산합니다. ESA WorldCover 2021 v200을 기준으로 산체의 육상 전체와 지도상 식생 구역을 각각 집계합니다. 5m 단위로 근사한 교차 면적이 픽셀 면적의 50% 이상인 픽셀을 대상으로 삼습니다. Fmask의 구름·인접·그림자·눈·수역·높은 에어로졸과 결측 반사율을 걸러냅니다. 픽셀별 NDVI를 해당 교차 면적으로 가중 평균합니다. 대상 면적 대비 유효 면적이 60% 미만이면 NDVI를 결측으로 기록합니다. 타일 밖의 대상 면적도 분모에 포함합니다. [NASA HLS 품질 마스크](https://hls.gsfc.nasa.gov/algorithms/) · [ESA WorldCover 데이터](https://esa-worldcover.org/en/data-access)
3. **저장합니다.** `oreum_ndvi.publish`는 관측 레코드와 중복 방지 키를 검사합니다. 저장을 선택하면 Supabase Data API에서 동일 키로 upsert하고, 기본 미리보기는 결과 파일을 Actions 아티팩트로 보관합니다. 각 단계의 처리 건수는 Actions 실행 요약에서 확인할 수 있습니다. 미리보기 파일에는 관측 목록과 계산 결과가 들어가며 이 저장소의 아티팩트 접근 권한을 따릅니다. [Supabase upsert](https://supabase.com/docs/reference/python/upsert)

## 실행 설정

- 계산에는 `EARTHDATA_TOKEN` 또는 `EARTHDATA_USERNAME`과 `EARTHDATA_PASSWORD`를 Actions Secrets로 설정합니다.
- 저장을 선택할 때는 `SUPABASE_URL`과 `SUPABASE_SECRET_KEY`가 필요합니다. 기존 프로젝트에서는 `SUPABASE_SERVICE_ROLE_KEY`로도 연결할 수 있습니다. Supabase SQL Editor에서 [관측·실행 이력 테이블 생성 SQL](../supabase/migrations/20261206000100_add_oreum_ndvi_runs.sql) 전체를 실행합니다. 기존 관측 테이블이 있다면 해당 데이터도 사용할 수 있습니다. [Supabase API 키](https://supabase.com/docs/guides/api/api-keys)
- 초기 운영 방식은 날짜를 지정한 수동 실행입니다. 정기 실행일과 조회 API 공개 범위가 정해지면 해당 설정을 추가합니다. 최소 9픽셀 상당 면적 기준은 실제 HLS 관측에서 비교할 항목입니다.

## 조회할 데이터

`public.oreum_ndvi_observations`에 관측별 레코드를 저장합니다. 같은 날이라도 원천 관측 ID가 다른 자료는 각각 유지합니다.

| 필드 | 의미 |
|---|---|
| `oreum_id`, `granule_id`, `aoi_version`, `metric_scope` | 동일 작업 재실행 때 사용할 합성 키 |
| `observed_at`, `collection`, `tile_id` | UTC 관측 시각, HLS 제품과 타일 |
| `ndvi`, `quality_status` | NDVI 면적 가중 평균과 품질 상태 |
| `target_area_m2`, `valid_area_m2`, `valid_fraction`, `valid_pixels` | 대상 면적, 유효 면적, 유효 비율과 픽셀 수 |
| `boundary_status`, `land_cover_version` | 경계의 후보·참조 상태와 토지피복 버전 |

조회는 서버에서 `GET /rest/v1/oreum_ndvi_observations?oreum_id=eq.abu&order=observed_at.desc` 형태로 접근합니다. 마이그레이션은 RLS를 켜고 저장·조회 권한을 서비스 역할에 부여합니다. 브라우저에서 쓰는 공개 조회 권한은 운영 범위를 정한 뒤 정책에 추가합니다.

## 실행별 결과 관리

`oreum_ndvi_runs`는 `GITHUB_RUN_ID`와 `GITHUB_RUN_ATTEMPT`를 하이픈으로 연결한 `run_id`로 각 실행을 식별합니다. 한국시간 조회 기간, 시작·종료 시각, 상태, 레코드 수를 기록하는 테이블입니다. `oreum_ndvi_run_results`는 `run_id`와 기존 관측 키를 함께 사용해 각 실행의 NDVI와 품질 정보를 보관합니다.

워크플로에 실행 이력 저장을 연결하면 Supabase에서 `oreum_ndvi_run_results`를 `run_id`로 필터링하여 각 회차의 결과를 조회할 수 있습니다. 현재 워크플로의 저장 대상은 `oreum_ndvi_observations`입니다.
