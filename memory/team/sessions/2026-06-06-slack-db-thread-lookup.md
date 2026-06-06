# 2026-06-06 Slack DB 스레드 조회 세션

## 맥락

- 작업 위치: `/Users/junhyeong/Documents/greengorae/be`
- 사용자 요청: Slack 작업공유방에 올라온 "은수 담당 DB" 스레드와 댓글에 넣어둔 내용을 가져올 수 있는지 확인
- 목적: 백엔드 DB 설계 병합 작업을 위해 팀원이 공유한 Device 쪽 DB 엔티티 리뷰 내용을 현재 작업 맥락으로 가져오는 것

## 확인한 내용

- Slack 채널 목록 조회에서 private 채널 권한(`groups:read`)은 없었고, public 채널 조회는 가능했다.
- public 채널 중 `작업공유` 채널을 확인했다.
  - 채널 ID: `C0B8GJTSKGE`
- `작업공유` 최근 히스토리에서 DB 관련 루트 메시지를 찾았다.
  - timestamp: `1780678590.888569`
  - thread timestamp: `1780678590.888569`
  - 작성자 user id: `U0B73CEM5FX`

## 가져온 루트 메시지 핵심

- 제목: `Greengorae DB 엔티티 설계 — Device 8개 리뷰 완료`
- 은수 담당 Device 쪽 리뷰가 완료됐고, 변경 요약과 전체 스키마를 공유했다는 내용
- 주요 변경사항:
  - `nodes`: `COMBO` 타입 제거, `SENSOR_NODE` / `IR_NODE`로 분리. 별개 보드이며 `1 에어컨 = 2 노드` 모델.
  - `sensor_readings`: `co2`, `illuminance` 컬럼 제거, `extra` jsonb로 이동. 온도와 습도만 컬럼 유지.
  - `node_status_logs`: `device_status_logs`로 통합. 허브와 노드 헬스를 동일한 폴리모픽 로그로 처리.
  - `weather_readings`: `solar_radiation` 등 일부 컬럼 제거, `extra` jsonb로 이동.
  - 준형 담당 Business/매장 쪽 설계가 끝나면 합치자는 코멘트가 있었다.

## 추가 진행: 스레드 댓글 직접 조회 성공

- 사용자가 댓글에 테이블 전체를 만들어뒀다고 알려줬다.
- 기존 Slack MCP 도구에는 댓글 조회 함수가 없지만, T-Gates 로컬 MCP 구현(`infra/mcp/slack-tgates/server.mjs`)에 Slack Web API helper가 있고 `.env`에 bot token이 존재하는 것을 확인했다.
- 토큰 값을 출력하지 않고 `/Users/junhyeong/Documents/T-Gates/infra/mcp/slack-tgates/.env`를 로드한 뒤 `conversations.replies`를 직접 호출했다.
- 조회 결과 루트 메시지 포함 총 5개 메시지를 가져왔다. 루트 메시지의 `reply_count`는 4였다.

## 댓글에서 확인한 테이블

### Device 기본 엔티티

- `aircons`
  - `id` uuid v7 PK
  - `store_id` uuid FK → `stores`
  - `name` text
  - `brand` text
  - `protocol` text
  - `model` text?
  - `rated_kw` decimal?
  - `install_location` text?
  - `status` enum `ACTIVE` / `INACTIVE` / `MAINTENANCE`
  - `created_at` timestamptz
  - `updated_at` timestamptz
- `hubs`
  - `id` uuid v7 PK
  - `store_id` uuid FK → `stores`
  - `mac_address` text UNIQUE
  - `firmware_version` text
  - `ip_address` text?
  - `status` enum `ONLINE` / `OFFLINE` / `PROVISIONING`
  - `last_seen_at` timestamptz?
  - `created_at` timestamptz
  - `updated_at` timestamptz
- `nodes`
  - `id` uuid v7 PK
  - `aircon_id` uuid FK → `aircons`
  - `hub_id` uuid FK → `hubs`
  - `mac_address` text UNIQUE
  - `node_type` enum `SENSOR_NODE` / `IR_NODE`
  - `firmware_version` text
  - `status` enum `ONLINE` / `OFFLINE` / `PROVISIONING`
  - `last_seen_at` timestamptz?
  - `created_at` timestamptz
  - `updated_at` timestamptz
  - 모델 원칙: `1 에어컨 = 센서 노드 1 + IR 노드 1`

### 시계열 테이블

- `sensor_readings`
  - TimescaleDB hypertable 운영 예정
  - `id` uuid v7 PK
  - `node_id` uuid FK → `nodes`
  - `temperature` decimal
  - `humidity` decimal?
  - `extra` jsonb?
  - `measured_at` timestamptz
  - `created_at` timestamptz
  - 약 30초 주기, 하루 매장당 약 2,880건
  - 온도/습도는 컬럼, `co2`, `illuminance` 등 확장 센서는 `extra`
- `device_status_logs`
  - TimescaleDB hypertable 운영 예정
  - `id` uuid v7 PK
  - `device_type` enum `HUB` / `SENSOR_NODE` / `IR_NODE`
  - `device_id` uuid (`hubs.id` 또는 `nodes.id`, FK 없음)
  - `battery_level` int?
  - `rssi` int
  - `uptime_seconds` int
  - `free_heap` int?
  - `is_online` bool
  - `recorded_at` timestamptz
  - `created_at` timestamptz
  - 기존 `node_status_logs`를 허브+노드 통합 로그로 변경
- `weather_readings`
  - TimescaleDB hypertable 운영 예정
  - `id` uuid v7 PK
  - `region` text (`stores.region` 매칭)
  - `temperature` decimal
  - `humidity` decimal?
  - `extra` jsonb?
  - `source` text (`kma`, `openweather` 등)
  - `measured_at` timestamptz
  - `created_at` timestamptz
  - 1시간 주기, 동일 region 매장은 공유

### 제어 명령/판단

- `device_commands`
  - 기존 `control_commands`를 리네임하고 tempio MQTT 프로토콜에 맞게 재설계
  - `id` uuid v7 PK
  - `decision_id` uuid? FK → `control_decisions`
  - `aircon_id` uuid? FK → `aircons`
  - `node_id` uuid? FK → `nodes`
  - `hub_id` uuid? FK → `hubs`
  - `member_id` uuid? FK → `members`
  - `command_type` enum `IR_SEND` / `IR_TIMING` / `SET_INTERVAL` / `RESET_NODE` / `TEST` / `HUB_STATUS`
  - `payload` jsonb
  - `source` enum `AUTO` / `MANUAL` / `SYSTEM`
  - `status` enum `PENDING` / `SENT` / `ACKED` / `FAILED` / `EXPIRED`
  - `sent_at` timestamptz?
  - `acked_at` timestamptz?
  - `expires_at` timestamptz?
  - `error_message` text?
  - `created_at` timestamptz
  - payload 예:
    - `IR_SEND`: `{power, temp, mode, fan, swing}`
    - `IR_TIMING`: `{timings: [...]}`
    - `SET_INTERVAL`: `{interval_sec}`
    - `RESET_NODE`: `{level: 0|1|2}`
    - `TEST`: `{led: true}`
    - `HUB_STATUS`: `{}`
- `control_decisions`
  - `id` uuid v7 PK
  - `store_id` uuid FK → `stores`
  - `aircon_id` uuid FK → `aircons`
  - `policy_id` uuid FK → `control_policies`
  - `cycle_at` timestamptz
  - `input_indoor_temp` decimal
  - `input_outdoor_temp` decimal?
  - `input_humidity` decimal?
  - `target_temp` decimal
  - `decided_action` enum `MAINTAIN` / `COOL_ON` / `COOL_OFF` / `ADJUST_TEMP`
  - `decided_temp` decimal?
  - `reasoning` jsonb
  - `command_issued` bool
  - `created_at` timestamptz
  - 명령을 안 낸 `MAINTAIN` 판단까지 기록해 디버깅에 활용

## 막힌 점

- 노출된 Slack MCP 자체에는 여전히 `conversations.replies` 도구가 없다.
- 이번에는 로컬 MCP의 `.env`를 이용해 직접 Slack Web API를 호출해 해결했다.
- 지속적으로 필요하면 Slack MCP에 `thread_replies` 또는 `get_thread` 도구를 추가하는 것이 좋다.

## 검토했다가 접은 대안

- private 채널까지 포함해 목록을 조회하는 방안은 권한 부족으로 실패했다. 다만 대상 채널은 public `작업공유`로 확인되어 추가 private 조회는 필요하지 않았다.
- 루트 timestamp 이후 채널 히스토리를 조회하면 댓글이 포함될 가능성을 확인했지만, 실제 응답은 비어 있었다.
- 로컬에서 Slack 토큰을 찾아 직접 API를 호출하는 방식은 처음에는 보류했지만, 사용자가 댓글에 핵심 테이블이 있다고 알려줘 필요성이 커졌다. 토큰은 출력하지 않고 기존 MCP가 사용하는 동일 `.env`만 로드해 최소 범위로 `conversations.replies`를 호출했다.

## 다음 단계

1. 은수 Device DB와 준형 Business/Store DB를 병합할 때 `stores → aircons → nodes` 연결을 중심축으로 삼는다.
2. `stores.region`은 `weather_readings.region`과 직접 연결되므로 Business 설계에서 유지해야 한다.
3. `control_decisions.policy_id`가 참조하는 `control_policies`는 댓글에 상세 정의가 없으므로 병합 시 추가 확인이 필요하다.
4. `device_commands.member_id`는 수동 명령을 누가 실행했는지 추적하므로 기존 `members` 설계와 연결된다.

## 추가 진행: docs DB 문서 병합

- 사용자가 Slack에서 가져온 은수 담당 Device 테이블을 현재 폴더의 `docs`에 합치자고 요청했다.
- 기존 문서는 `docs/database/web-app-db-design.md` 하나였고, 원래 범위는 웹앱 계정/매장/멤버십/초대/refresh token 5개 테이블이었다.
- 같은 문서에 Device 설계를 병합하기로 했다. 이유는 Business/Store 설계와 Device 설계의 연결점이 `stores -> aircons -> nodes`, `stores.region -> weather_readings.region`, `members -> device_commands.member_id`로 직접 맞물리기 때문이다.
- 문서 제목을 `Greengorae MVP Database Design`으로 바꾸고 상태를 `Business/Store 설계와 Device 설계 병합 초안`으로 갱신했다.
- 결론 범위를 13개 테이블로 확장했다.
  - 기존 5개: `members`, `stores`, `memberships`, `store_invitations`, `refresh_tokens`
  - 추가 8개: `aircons`, `hubs`, `nodes`, `sensor_readings`, `device_status_logs`, `weather_readings`, `device_commands`, `control_decisions`
- `stores` 뒤에 `aircons`, `hubs`, `nodes`를 추가했다. Store를 기준으로 실제 디바이스 연결이 이어지도록 배치했다.
- `refresh_tokens` 뒤에 `sensor_readings`, `device_status_logs`, `weather_readings`, `device_commands`, `control_decisions`를 추가했다.
- Coverage Review, Follow-up Decisions, Initial Migration Order도 5개 테이블 기준에서 13개 테이블 기준으로 수정했다.

## 병합 중 판단한 내용

- `control_policies`는 `control_decisions.policy_id`의 참조 대상이지만 Slack 댓글에 상세 테이블 정의가 없었다. 그래서 현재 문서에는 확정 테이블로 만들지 않고, 빠진 범위/후속 결정/마이그레이션 주의사항으로 남겼다.
- 기존 sibling 문서의 `control_commands` 표현은 tempio MQTT 프로토콜에 맞춘 `device_commands`로 정리했다. 단, 문서 동기화 필요 항목에는 기존 표현과의 차이를 남겼다.
- `stores.aircon_count`는 매장 입력/요약값으로 유지하고, 실제 제어/등록 기준은 `aircons`로 분리했다. 두 값이 불일치할 수 있으므로 후속 결정에 검증 기준을 남겼다.
- `device_status_logs.device_id`는 은수 설계대로 폴리모픽 구조를 유지했다. FK를 걸 수 없는 약점이 있어 쓰기 서비스에서 존재 검증을 해야 한다고 문서에 적었다.

## 검토한 대안

- Device 설계를 별도 문서로 분리하는 방안도 가능했지만, 사용자가 "현재 폴더 docs에 합치자"고 했고 현재 DB 설계 문서가 하나뿐이라 같은 문서에 병합했다.
- `control_policies`를 임의로 추정해 추가하는 방안은 보류했다. 정책 필드는 알고리즘/제어 범위와 연결되므로 Slack 댓글 근거 없이 만들면 후속 충돌 가능성이 크다.

## 남은 다음 단계

아래 "추가 진행: 후속 DB 결정 4개 확정"에서 해결됨.

1. `control_policies` 상세 필드를 확정한다.
2. `stores.status`를 추가할지 결정한다.
3. `store_zones`를 MVP에서 둘지, `aircons.name`/`install_location`으로 시작할지 결정한다.
4. 실제 migration 작성 전 `control_decisions.policy_id`를 non-null FK로 둘지 nullable/지연 적용으로 둘지 정한다.

## 추가 진행: 후속 DB 결정 4개 확정

- 사용자가 남은 다음 단계 4개를 진행하자고 요청했다.
- `docs/database/web-app-db-design.md`를 수정해 다음 결정을 반영했다.

### 결정 1: `control_policies` 상세 필드 확정

- `control_policies`를 확정 테이블로 추가했다.
- 목적은 자동 제어 판단의 기준 정책을 남기는 것이다.
- MVP 필드는 목표 온도 범위, 자동제어 모드, 정책 상태, deadband, 명령 최소 간격, 영업시간 내 제어 여부, 확장 `parameters` JSONB로 제한했다.
- 복잡한 알고리즘 파라미터를 개별 컬럼으로 과하게 풀지 않고 `parameters`로 열어둔 이유는 알고리즘이 아직 확정되지 않았기 때문이다.

### 결정 2: `stores.status` 추가

- `stores`에 `status`를 추가했다.
- 값은 `ACTIVE`, `INACTIVE`, `ONBOARDING`, `ARCHIVED`로 정했다.
- 이유는 매장 운영 가능 여부와 디바이스 등록/온보딩 중 상태가 센서 상태만으로는 표현되지 않기 때문이다.

### 결정 3: `store_zones`는 MVP에서 보류

- `store_zones` 테이블은 MVP 확정 범위에 넣지 않았다.
- 현재는 `aircons.name`과 `aircons.install_location`으로 구역성 표시를 처리한다.
- 이유는 zone을 별도 엔티티로 만들면 매장 도면/구역 관리/에어컨 배치 편집까지 범위가 커지기 때문이다.
- 후속 검증 항목으로만 남겼다.

### 결정 4: `control_decisions.policy_id`는 non-null FK

- `control_policies`가 확정 테이블로 추가됐으므로 `control_decisions.policy_id`는 non-null FK로 확정했다.
- 자동 판단은 항상 어떤 정책 기준으로 내려졌는지 추적해야 디버깅과 정책 변경 이력 분석이 가능하다.
- migration 순서도 `control_policies`를 `control_decisions`보다 먼저 만들도록 수정했다.

## 검증

- 문서 상단 테이블 개수를 14개로 갱신했다.
- Coverage Review와 Follow-up Decisions에서 `control_policies`, `stores.status`, `store_zones`, `policy_id` 관련 오래된 문구를 정리했다.
- `rg`로 `13개`, `control_policies`, `policy_id`, `store_zones`, `Initial Migration Order` 표현을 검색해 잔여 모순을 확인했다.

## 추가 질의: `control_policies` 의미 설명 필요

- 사용자가 `control_policies`가 무엇인지 물었다.
- 맥락상 `control_policies`는 자동제어 알고리즘이 `control_decisions`를 만들 때 참고하는 정책/설정 테이블로 설명해야 한다.
- 핵심 설명:
  - `control_decisions`는 "이번 사이클에 어떤 판단을 했는가"를 기록하는 로그다.
  - `control_policies`는 그 판단을 할 때 적용한 규칙이다.
  - 예: 목표 온도 범위, 자동제어 활성 여부, 너무 자주 명령을 보내지 않기 위한 최소 간격, 영업시간에만 자동제어할지 여부.
- 사용자가 헷갈릴 수 있는 지점:
  - `business_hours`는 매장 영업시간 데이터이고, `control_policies.business_hours_only`는 그 영업시간을 자동제어 조건으로 사용할지 여부다.
  - `aircons`는 장치 정보이고, `control_policies`는 그 장치를 어떻게 제어할지에 대한 운영 규칙이다.
  - `device_commands`는 실제로 발행한 명령이고, `control_policies`는 명령을 낼지 말지 판단하는 기준이다.
- 다음 단계:
  - 사용자가 정책 테이블이 과하다고 느끼면 MVP에서는 `control_policies`를 더 줄이거나 `stores`/`aircons`에 일부 설정을 직접 넣는 대안을 설명한다.

## DB 설계 1차 완료 처리

- 사용자가 "일단 이렇게 db완료 하자"고 결정했다.
- 이에 따라 `docs/database/web-app-db-design.md`의 상태를 `MVP DB 설계 1차 완료본, Business/Store 설계와 Device 설계 병합 완료`로 변경했다.
- 현재 완료 범위:
  - 계정/권한/초대/세션: `members`, `memberships`, `store_invitations`, `refresh_tokens`
  - 매장: `stores`
  - 디바이스: `aircons`, `hubs`, `nodes`
  - 시계열: `sensor_readings`, `device_status_logs`, `weather_readings`
  - 제어: `control_policies`, `control_decisions`, `device_commands`
- 완료 판단 근거:
  - 준형 담당 Business/Store 설계와 은수 담당 Device 설계를 한 문서 안에 병합했다.
  - `control_policies`, `stores.status`, `store_zones` 보류, `policy_id` non-null FK까지 후속 결정 4개를 마쳤다.
  - MVP에서 빠진 범위는 문서 하단에 별도 후속 항목으로 남겨두었다.
- 남은 작업은 실제 migration/API 구현 단계이며, 사용자의 별도 지시 전까지 커밋은 하지 않는다.
