# Mobile Development Test Seed

작성일: 2026-06-07

## 목적

모바일 앱에서 `/api/v1/auth/*`와 `/api/v1/mobile/*` 전체 흐름을 로컬에서 바로 확인할 수 있게 하는 개발 전용 seed 기준이다.

## 사용 방법

로컬 `.env`에서 dev-token을 켠다.

```bash
TEMPIO_ENABLE_DEV_AUTH_TOKEN=true
```

서버 실행 후 아래 endpoint를 호출한다.

```http
POST /api/v1/auth/dev-token
X-API-Key: <TEMPIO_API_KEY>
Content-Type: application/json

{}
```

빈 body `{}`는 deterministic dev member/store/membership과 모바일 화면 테스트 데이터를 생성 또는 갱신한 뒤 access/refresh token을 반환한다.

## Seed Data

`POST /api/v1/auth/dev-token` 빈 body는 다음 데이터를 준비한다.

- active dev member
- active dev store
- active owner membership
- store `business_hours`
- active store-level `control_policies`
- aircon 1개
- hub 1개
- sensor node 1개
- IR node 1개
- fresh `sensor_readings`
- hot/cold/pause `comfort_feedback`
- ACKED `device_commands` IR_SEND event
- `settings_update_events` target temperature event
- savings estimate용 `control_decisions`

## Expected Checks

발급된 bearer token으로 아래 endpoint가 모두 200이어야 한다.

- `GET /api/v1/auth/me`
- `GET /api/v1/mobile/home`
- `GET /api/v1/mobile/settings`
- `GET /api/v1/mobile/recent-events`
- `POST /api/v1/mobile/feedback`
- `PUT /api/v1/mobile/settings/temperature-range`
- `PUT /api/v1/mobile/settings/business-hours`

## Safety

이 경로는 개발 테스트 전용이다.

- `TEMPIO_ENABLE_DEV_AUTH_TOKEN=true`가 아니면 거부한다.
- `X-API-Key`가 없거나 틀리면 거부한다.
- 운영 로그인 flow가 아니다.
- 토큰과 API key는 로그나 문서에 저장하지 않는다.
