# HLS에서 Supabase까지 자동화 설계

## 실행 흐름

1. GitHub Actions에서 시작일과 종료일을 입력해 수동 검증을 실행한다. 날짜는 한국시간의 달력 날짜로 받고, Earthdata 검색 범위는 해당 날짜의 UTC 구간으로 변환한다. 버전이 고정된 GeoJSON과 토지피복을 읽는다. 경계가 검수 단계인 후보는 실행 결과에 후보 상태를 함께 남긴다.
2. `earthaccess`로 HLS v2의 `HLSL30`과 `HLSS30`을 조회한다. 타일과 관측 ID를 유지하고, 경계에 걸리는 관측의 적색·근적외선·Fmask COG만 읽는다. L30은 B04/B05, S30은 B04/B8A를 사용한다. [earthaccess 인증](https://earthaccess.readthedocs.io/en/stable/user/howto/authenticate-with-environment-variables/) · [NASA HLS 밴드 사용 예제](https://github.com/nasa/HLS-Data-Resources/blob/main/r/HLS_Tutorial.Rmd)
3. 원래 30m 격자에서 대상 육상 범위가 픽셀의 50% 이상인 픽셀을 평가한다. Fmask와 반사율 결측으로 구름·인접 영역·그림자·눈·수역 등 영향을 받은 픽셀을 걸러낸다. 적색과 근적외선 표면반사율로 NDVI를 계산하고 경계 안 교차 면적으로 가중 평균한다. 대상 면적 대비 유효 면적 60% 미만이면 NDVI는 결측으로 기록한다. 육상 전체와 토지피복지도에서 선택한 식생 구역을 별도 집계 유형으로 제공한다. [NASA HLS 품질 마스크](https://hls.gsfc.nasa.gov/algorithms/)
4. 검증 실행에서 관측 건수와 제외 사유를 Actions 로그와 결과 파일로 확인한다. Supabase 저장을 선택한 실행은 합성 키로 upsert한다. 산출값과 함께 유효 면적과 출처를 보존해 날짜나 경계 버전별로 다시 조회할 수 있게 한다. [Supabase Python upsert](https://supabase.com/docs/reference/python/upsert)

## Supabase에 기록할 항목

| 항목 | 의미 |
|---|---|
| `oreum_id` | 오름 기준표의 ID |
| `granule_id` | HLS 관측 ID. 제품 버전과 타일 정보 포함 |
| `aoi_version` | 사용한 경계의 버전 |
| `metric_scope` | 육상 전체 또는 식생 구역 |
| `observed_at` | UTC 관측 시각 |
| `ndvi` | 면적 가중 평균. 품질 미달은 결측 |
| `target_area_m2`, `valid_area_m2`, `valid_fraction`, `valid_pixels` | 유효 비율의 분모와 분자, 사용 픽셀 수 |
| `quality_status`, `boundary_status` | 결과 품질과 경계의 검수 상태 |

`oreum_id`, `granule_id`, `aoi_version`, `metric_scope`를 중복 방지 키로 쓴다. 같은 날이라도 센서나 타일이 다른 관측은 각각의 원천 식별자로 조회할 수 있다. 동일 입력을 재실행하면 동일 키로 갱신한다.

## 확인할 운영 설정

- Earthdata 인증과 Supabase 서버용 키는 GitHub Actions Secrets에 등록한다. Supabase의 기존 스키마가 있으면 테이블명·키·정책을 비교한 다음 연결한다. [Supabase API 키](https://supabase.com/docs/guides/api/api-keys)
- 배치의 날짜 범위, 정기 실행 시간, 조회 API의 공개 여부는 운영 설정으로 확정한다. 초기 수동 실행에서 실제 HLS의 유효 비율과 최소 9픽셀 상당 면적 조건을 비교한다. [GitHub Actions 실행 이벤트](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)
