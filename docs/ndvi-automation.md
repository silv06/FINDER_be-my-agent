# HLS에서 Supabase까지 자동화

[Oreum NDVI 워크플로](../.github/workflows/oreum-ndvi.yml)는 2026년 12월 6일을 기준으로 **이틀마다 오전 9시 17분(KST)**에 실행합니다. 최근 7일의 NASA HLS 목록을 확인해 제주에서 조회되는 최신 관측일 하루만 계산하고 Supabase에 적재합니다. 조회 가능한 관측이 0건이면 다음 예약까지 대기합니다.

수동 실행에서 한국시간 시작일과 종료일을 지정하거나 두 날짜를 비워 최신 관측일 하루를 선택합니다. 기본값은 저장 미리보기이며, `publish`를 선택하면 Supabase에 기록합니다. [GitHub Actions 수동 실행 이벤트](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)

## 세 실행 단계

1. **수집합니다.** `oreum_ndvi.catalog`는 한국시간 날짜 범위를 UTC로 변환해 `earthaccess`로 HLS v2의 `HLSL30`과 `HLSS30`을 조회합니다. 오름 경계를 포함하는 범위의 관측 ID와 관측 시각, 타일을 기록합니다. L30은 B04/B05, S30은 B04/B8A와 Fmask의 HTTPS 주소를 남깁니다. [earthaccess 인증](https://earthaccess.readthedocs.io/en/stable/user/howto/authenticate-with-environment-variables/) · [NASA HLS 밴드 사용 예제](https://github.com/nasa/HLS-Data-Resources/blob/main/r/HLS_Tutorial.Rmd)
2. **계산합니다.** `oreum_ndvi.ndvi`는 관측별 세 COG를 임시 다운로드하고, HLS의 원래 30m 격자에서 계산합니다. ESA WorldCover 2021 v200을 기준으로 산체의 육상 전체와 지도상 식생 구역을 각각 집계합니다. 5m 단위로 근사한 교차 면적이 픽셀 면적의 50% 이상인 픽셀을 대상으로 삼습니다. Fmask의 구름·인접·그림자·눈·수역·높은 에어로졸과 결측 반사율을 걸러냅니다. 픽셀별 NDVI를 해당 교차 면적으로 가중 평균합니다. 대상 면적 대비 유효 면적이 42.4% 미만이면 NDVI를 결측으로 기록합니다. 타일 밖의 대상 면적도 분모에 포함합니다. [NASA HLS 품질 마스크](https://hls.gsfc.nasa.gov/algorithms/) · [ESA WorldCover 데이터](https://esa-worldcover.org/en/data-access)
3. **저장합니다.** `oreum_ndvi.publish`는 관측 레코드와 중복 방지 키를 검사합니다. 저장을 선택하면 회차별 결과를 보관하고, 최신 관측은 동일 키로 upsert합니다. 두 테이블에서 적재 결과를 조회해 확인하면 실행 상태와 레코드 수를 기록합니다. 기본 미리보기는 관측 목록과 계산 결과를 Actions 아티팩트로 보관합니다. [Supabase upsert](https://supabase.com/docs/reference/python/upsert)

## 실행 설정

- 계산에는 `EARTHDATA_TOKEN` 또는 `EARTHDATA_USERNAME`과 `EARTHDATA_PASSWORD`를 Actions Secrets로 설정합니다.
- 저장을 선택할 때는 `SUPABASE_URL`과 `SUPABASE_SECRET_KEY`가 필요합니다. 기존 프로젝트에서는 `SUPABASE_SERVICE_ROLE_KEY`로도 연결할 수 있습니다. 새 프로젝트에서는 테이블 생성 SQL을 적용한 뒤 최신 유효 관측 SQL을 실행합니다. 기존 프로젝트는 최신 유효 관측 SQL부터 적용합니다. [관측·실행 이력 테이블 생성 SQL](../supabase/migrations/20261206000100_add_oreum_ndvi_runs.sql) · [최신 유효 관측 SQL](../supabase/migrations/20261210000000_accept_latest_oreum_ndvi.sql)
- 최소 9픽셀 상당 면적 기준은 실제 HLS 관측에서 비교할 항목입니다.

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

저장 실행은 수집 전에 `oreum_ndvi_runs`에 `running`으로 등록합니다. `oreum_ndvi_run_results`를 `run_id`로 필터링하면 각 회차의 결과를 조회할 수 있습니다. 실행이 실패하면 `failed`를 기록합니다. 저장이 중간에 끊겼으면 다음 회차에서 같은 관측 키로 갱신할 수 있습니다.

## API 키를 사용하는 조회 엔드포인트

1. 터미널에서 `openssl rand -hex 32`로 조회 키를 생성합니다. Supabase 대시보드 **Edge Functions → Secrets**에서 `NDVI_READ_API_KEY`에 생성한 값을 넣습니다.
2. **Edge Functions → Deploy a new function → Via Editor**에서 함수 이름을 `oreum-ndvi`로 정하고 [함수 코드 전체](../supabase/functions/oreum-ndvi/index.ts)를 붙여넣어 배포합니다.
3. 배포한 함수의 **Details**에서 **Verify JWT**를 끕니다. 함수가 `X-API-Key`를 검증하며, Supabase가 기본 제공하는 서버 키로 `oreum_ndvi_observations`를 조회합니다. [Supabase 대시보드 배포 안내](https://supabase.com/docs/guides/functions/quickstart-dashboard) · [JWT 검증 설정](https://supabase.com/kb/troubleshooting/edge-function-401-error-response)
4. 사용자에게 `/functions/v1/oreum-ndvi`가 붙은 프로젝트 주소와 조회 키를 전달합니다. 호출하는 서버에서 `NDVI_READ_API_KEY`를 환경변수로 설정합니다.

```bash
curl --fail-with-body \
  -H "X-API-Key: $NDVI_READ_API_KEY" \
  'https://<PROJECT_REF>.supabase.co/functions/v1/oreum-ndvi?date=2026-12-02'
```

`date`는 한국시간 관측일입니다. `oreum_id`나 `metric_scope`를 붙이면 해당 관측만 조회합니다. `limit`의 기본값은 500이고, `offset`을 사용해 다음 페이지를 읽을 수 있습니다. 전체 건수는 응답의 `Content-Range` 헤더에 표시됩니다. 결과에는 `ndvi`가 결측인 관측도 `quality_status`와 함께 포함됩니다.

`latest_valid=true`를 사용하면 오름·분석 구역별로 유효한 NDVI 중 가장 최근에 관측된 한 건을 가져옵니다. `metric_scope=mapped_vegetation`을 함께 사용하면 오름별 식생 결과를 조회할 수 있습니다. 이 모드에서는 `date`를 비웁니다. 42.4% 기준은 미리보기에서 두 분석 구역 모두 90곳에 도달한 가장 높은 0.1% 단위 기준입니다. 회차별 이력에는 이전 60% 기준으로 계산한 결과도 보관됩니다.
