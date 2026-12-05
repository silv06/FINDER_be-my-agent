# FINDER_be-my-agent

Be My Agent 대회에서 제주도 오름 특화 agent 'FINDER' 구축

**제주 오름 90곳의 식생을 NASA HLS 위성영상으로 관측합니다.** NDVI는 위성영상에서 녹색 식생의 반응을 비교하는 지표입니다.

## 한눈에 보기

| 단계 | 하는 일 |
| --- | --- |
| **1. 수집** | 한국시간으로 지정한 기간의 Landsat·Sentinel-2 HLS 관측을 찾습니다. |
| **2. 계산** | 오름 경계 안의 30m 픽셀을 품질 검사한 뒤, 육상 전체와 식생 구역의 NDVI를 면적 가중 평균합니다. |
| **3. 저장** | 저장을 선택하면 Supabase에 회차별 결과를 보관하고, FINDER API에서 읽는 관측 레코드를 갱신합니다. |

픽셀에서 대상 범위가 차지하는 비율은 **50% 이상**, 관측에서 유효한 면적 비율은 **60% 이상**을 기준으로 삼습니다. 유효 면적이 기준에 못 미치면 NDVI를 결측으로 기록합니다.

## GitHub Actions로 실행

**이틀마다 오전 9시 17분(KST)**에 제주 HLS의 최신 관측일 하루치가 자동 계산·적재됩니다. Supabase에 적재된 결과는 기존 FINDER API에서 조회할 수 있습니다.

먼저 실행 모드에 필요한 인증 정보를 등록합니다. [Actions Secrets 설정](https://github.com/silv06/FINDER_be-my-agent/settings/secrets/actions)

| 실행 | 필요한 설정 |
| --- | --- |
| **미리보기** | `EARTHDATA_TOKEN` 또는 `EARTHDATA_USERNAME`과 `EARTHDATA_PASSWORD`를 등록합니다. |
| **Supabase 저장** | `SUPABASE_URL`과 `SUPABASE_SECRET_KEY` 또는 기존 `SUPABASE_SERVICE_ROLE_KEY`를 등록하고, Supabase SQL Editor에서 [관측·실행 이력 테이블 생성 SQL](supabase/migrations/20261206000100_add_oreum_ndvi_runs.sql) 전체를 실행합니다. |

1. 수동 실행은 **Actions → Oreum NDVI → Run workflow**에서 한국시간 시작일과 종료일을 입력합니다. 두 날짜를 비우면 최신 관측일 하루를 선택합니다. [워크플로 열기](https://github.com/silv06/FINDER_be-my-agent/actions/workflows/oreum-ndvi.yml)
2. 기본 미리보기로 실행하면 **실행 요약**에서 단계별 처리 건수를, **Artifacts**에서 관측 목록과 계산 결과를 확인할 수 있습니다.
3. Supabase 설정을 마친 뒤 `publish`를 선택해 저장합니다.

[90개 오름 경계 후보 지도](data/oreum_aois.candidates.geojson) · [자동화와 저장 필드 상세](docs/ndvi-automation.md) · [API 키로 조회하는 Edge Function 배포](docs/ndvi-automation.md#api-키를-사용하는-조회-엔드포인트)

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
