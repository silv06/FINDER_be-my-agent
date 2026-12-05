# FINDER_be-my-agent
Be My Agent 대회에서 제주도 오름 특화 agent 'FINDER' 구축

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

[GitHub Actions와 Supabase 자동화 설계](docs/ndvi-automation.md)
