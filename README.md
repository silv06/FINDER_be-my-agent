# FINDER · 제주 오름 식생 관측 API

FINDER는 **제주 오름 90곳의 식생을 위성영상으로 관측하고, 오름별 NDVI를 API로 제공**하는 Be My Agent 대회 프로젝트의 핵심 알고리즘입니다. NDVI는 적색과 근적외선 반사율을 이용해 식생의 녹색도를 비교하는 지표입니다.

**이틀마다 오전 9시 17분(한국시간)**에 최근 7일의 NASA HLS 목록을 확인하고, 제주에서 조회되는 최신 관측일 **하루치**를 계산해 업데이트합니다.

## 한눈에 보기

| 단계 | 하는 일 |
| --- | --- |
| **1. 수집** | `earthaccess`로 제주 오름을 덮는 NASA HLS v2 관측을 찾습니다. Landsat과 Sentinel-2의 적색·근적외선 밴드와 품질 마스크를 사용합니다. |
| **2. 계산** | 오름 경계 안의 30m 픽셀에서 구름, 그림자, 결측 등을 걸러냅니다. 육상 전체와 지도상 식생 구역의 NDVI를 교차 면적으로 가중 평균합니다. |
| **3. 저장 및 조회** | Supabase에 관측별 최신 결과를 갱신하고 `run_id`별 실행 상태와 계산 결과를 보관합니다. 읽기 전용 API로 오름과 관측일을 지정해 조회할 수 있습니다. |

분석 구역이 픽셀 면적의 **50% 이상**을 차지하는 픽셀을 사용합니다. 유효 면적이 전체 분석 구역의 **42.4% 미만**이면 `ndvi`를 `null`로 저장하고 `quality_status`에 상태를 기록합니다.

## API로 조회

배포한 `/functions/v1/oreum-ndvi`의 전체 주소를 `NDVI_API_URL`, 발급받은 조회 키를 `NDVI_READ_API_KEY`로 설정합니다. `GET` 요청에 `X-API-Key` 헤더를 넣어 호출합니다. [API 배포 및 키 설정](docs/ndvi-automation.md#api-키를-사용하는-조회-엔드포인트)

```bash
curl --fail --get "$NDVI_API_URL" \
  --header "X-API-Key: $NDVI_READ_API_KEY" \
  --data-urlencode 'date=2026-12-02'
```

`date`는 한국시간 관측일입니다. `oreum_id`나 `metric_scope`를 추가해 조회 범위를 좁힐 수 있습니다. 응답은 오름 ID, 관측 시각, NDVI, 유효 면적 비율, 품질 상태, 실행 ID가 담긴 JSON 배열입니다.

오름별 최신 유효 식생 NDVI는 `?latest_valid=true&metric_scope=mapped_vegetation`으로 조회합니다. 각 값의 실측일과 유효 면적 비율은 `observed_at`과 `valid_fraction`에 들어 있습니다.

## GitHub Actions로 실행

1. **Actions → Oreum NDVI → Run workflow**에서 한국시간 시작일과 종료일을 입력합니다. 두 날짜를 비우면 최신 관측일 하루를 선택합니다. [워크플로 열기](https://github.com/silv06/FINDER_be-my-agent/actions/workflows/oreum-ndvi.yml)
2. 기본 **미리보기**에서 실행 요약의 단계별 건수와 `oreum-ndvi-preview` 아티팩트의 관측 목록·계산 결과를 확인합니다.
3. `publish`를 선택하면 Supabase에 저장하고, 최신 관측과 회차별 결과를 다시 읽어 적재를 검증합니다.

프로젝트를 처음 설정할 때는 Actions Secrets에 HLS 다운로드용 `EARTHDATA_TOKEN` 또는 `EARTHDATA_USERNAME`과 `EARTHDATA_PASSWORD`를 등록합니다. 적재용으로는 `SUPABASE_URL`과 `SUPABASE_SECRET_KEY` 또는 기존 `SUPABASE_SERVICE_ROLE_KEY`를 등록하고, 대상 프로젝트에서 테이블 생성 SQL과 유효 면적 기준 변경 SQL을 순서대로 적용합니다. [Actions Secrets 설정](https://github.com/silv06/FINDER_be-my-agent/settings/secrets/actions) · [테이블 생성 SQL](supabase/migrations/20261206000100_add_oreum_ndvi_runs.sql) · [최신 유효 관측 SQL](supabase/migrations/20261210000000_accept_latest_oreum_ndvi.sql)

[오름 경계 후보 GeoJSON](data/oreum_aois.candidates.geojson) · [수집·계산 방법과 저장 필드](docs/ndvi-automation.md)

<details>
<summary>오름 경계의 생성 방법, 검수 결과와 출처</summary>

## 제주 오름 산체 경계

`data/oreum_locations.csv`의 90개 등록점과 제주도 오름탐방의 표기 면적을 연결했습니다. `data/oreum_aois.candidates.geojson`에는 반경 1km 안에서 추정한 산체별 검수 후보가 들어 있습니다. 등록점은 지형 탐색의 기준이며, 폴리곤마다 면적, 지도에서 사용할 경계 버전, 36개 방향 중 경사 전환점이 확인된 수, 인접 후보와 겹친 면적을 제공합니다.

### 재생성

Python 3.12와 구역 전체를 덮는 DEM GeoTIFF를 사용합니다.

```bash
python -m pip install -r requirements-aoi.txt
curl -fL   https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N33_00_E126_00_DEM/Copernicus_DSM_COG_10_N33_00_E126_00_DEM.tif   -o /tmp/finder-jeju-dem.tif
python -m oreum_ndvi.aois --dem /tmp/finder-jeju-dem.tif --output data/oreum_aois.candidates.geojson
```

공식 경계를 확보한 오름은 해당 GeoJSON을 `--reference-boundaries`에 전달합니다. WGS84의 Polygon 또는 MultiPolygon과 `properties.oreum_id`, `properties.source_url`이 필요합니다. 해당 ID에 제공된 경계를 채택하며 나머지 오름은 DEM 후보를 계산합니다.

### 검수 기준

등록점 주변의 36방향 표고 단면에서 외사면의 경사가 완만해지는 구간을 추적합니다. 5° 후보를 출력하고 8° 후보와의 IoU를 계산합니다. 경사 전환점을 찾기 어려운 방향의 반경은 표기 면적의 등가반경을 참고해 보완합니다. 면적 비율, 경계 탐색선에 닿는 경우, 겹친 산체를 지형 지도에서 확인합니다. [경사·곡률을 이용한 화산체 경계 연구](https://www.sciencedirect.com/science/article/pii/S0169555X14002451)

이번 결과의 90개 폴리곤은 등록 ID와 일치하고, 동일한 DEM으로 재생성됩니다. 후보 5쌍이 겹쳤습니다. 군산은 1km 탐색선에 닿았으며, 걸리오름·지미봉·늡서리·수산봉(물메)은 36방향 중 절반 미만에서 경사 전환점이 잡혔습니다. 이 오름은 지형 검수에서 우선 확인합니다.

위치 입력은 [공공데이터포털 제주오름요약설명](https://www.data.go.kr/data/15096996/fileData.do), 면적 대조값은 [제주도 오름탐방](https://www.jeju.go.kr/is/oreum/info/jejuoreum/list.wp?menuId=MENU000000000000261)에서 가져왔습니다.

Produced using Copernicus WorldDEM-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved. [Copernicus DEM GLO-30 라이선스](https://documentation.dataspace.copernicus.eu/APIs/SentinelHub/Data/DEM/resources/license/License-COPDEM-30.pdf)

</details>
