# 2026-06-06 DB 문서 수정 컨펌 계획 세션

## 맥락

- 작업 위치: `/Users/junhyeong/Documents/greengorae/be`
- 관련 문서: `docs/database/web-app-db-design.md`
- 직전 작업:
  - `hubs.name`을 추가했다. 목적은 대시보드에서 허브를 `카운터 허브`, `1층 메인 허브`처럼 사람이 이해할 수 있는 이름으로 표시하기 위함이다.
  - `nodes.name`, `nodes.install_location`, `nodes.install_note`를 추가했다. 목적은 센서 노드와 IR 노드가 어느 위치에 설치됐는지, 어떤 에어컨과 연결됐는지 운영자가 대시보드에서 확인할 수 있게 하기 위함이다.
  - `manual_overrides` 대신 `manual_controls` 명명을 추천했다. 이유는 사용자-facing 기능명이 `자동제어 잠시 중지`이고, 팀원이 `override`보다 `manual control`을 더 쉽게 이해할 수 있기 때문이다.
  - `control_events` 테이블 없이 recent events를 파생 생성하는 방식이 가능하다고 설명했다. 원천 테이블은 `control_decisions`, `device_commands`, `comfort_feedback`, `manual_controls`, `control_policies`, `stores.business_hours` 등이다.

## 이번 사용자 요청

- 사용자는 "2. 해당기능 어떻게 구현해야하는지 문서화 해놔라"라고 요청했다.
- 여기서 `2`는 직전 대화의 "파생 생성 방식"을 가리킨다.
- 즉, `control_events` 같은 별도 이벤트 저장 테이블 없이 Recent Events를 API 응답 시점에 파생 생성하는 구현 방식을 문서화해야 한다.
- 또한 사용자는 지금까지 본인이 말한 내용을 반영해 수정해야 할 것들을 수정하되, 한 번에 다 수정하지 말고 사용자 컨펌을 받은 뒤 수정하라고 했다.

## 반영해야 할 결정

1. PIN 흐름은 MVP DB 누락으로 보지 않는다. 최신 기준은 소셜 로그인 + invite code membership이다.
2. `1 AC = 1 zone`은 강제가 아니다. `store_zones`는 MVP 필수 테이블로 두지 않는다.
3. 절감 추정은 현재 DB로도 계산형 API 구현이 가능하다. 저장형 `savings_events`, `savings_estimates`는 후속 안정화/감사용 후보로 둔다.
4. 대시보드 장치 등록은 현재 `hubs`, `nodes`, `aircons` 구조로 가능하다. 다만 표시명과 설치 위치 필드는 보강했다.
5. `manual_controls`는 `manual_overrides`보다 팀 커뮤니케이션에 적합한 이름이다.
6. `comfort_feedback`과 `manual_controls`는 통합 가능하지만 권장하지 않는다. 감각 피드백과 상태성 수동 제어는 제약이 다르기 때문이다.
7. Recent Events는 별도 이벤트 테이블 없이 파생 생성으로 시작할 수 있다.

## 수정 후보

사용자 컨펌을 받은 뒤 단계별로 반영한다.

### 1차 수정 후보

- `docs/database/web-app-db-design.md`에 "Recent Events 파생 생성 구현" 섹션을 추가한다.
- 내용:
  - 별도 `control_events` 테이블 없이 시작하는 MVP 전략
  - 원천 테이블별 event mapping
  - `RecentEvent` DTO 형태
  - merge sort와 cursor pagination 방식
  - 장점/한계
  - 나중에 `control_events`를 추가해야 하는 기준

### 2차 수정 후보

- Coverage Review의 누락 항목을 사용자 결정에 맞게 수정한다.
- PIN, `store_zones` 강제, 절감 추정 불가능처럼 읽힐 수 있는 표현을 제거하거나 완화한다.
- 절감 추정은 "계산 가능, 저장형은 후속"으로 바꾼다.

### 3차 수정 후보

- `manual_controls` 테이블을 추가할지 사용자에게 확인한다.
- 추가한다면 `id`, `store_id`, `member_id`, `aircon_id?`, `reason`, `duration_mode`, `duration_min`, `override_temperature_c`, `starts_at`, `ends_at`, `status`, `created_at` 정도를 후보로 둔다.

### 4차 수정 후보

- `comfort_feedback` 테이블을 추가할지 사용자에게 확인한다.
- 추가한다면 `id`, `store_id`, `member_id`, `feedback_type`, `current_temperature`, `current_humidity`, `message`, `created_at` 정도를 후보로 둔다.

## 검토했다 접은 대안

- 한 번에 전체 문서를 고치는 대안:
  - 사용자가 "한 번에 다 수정하지 말고 컨펌받고 수정"하라고 했으므로 보류한다.
- 바로 `manual_controls`와 `comfort_feedback`을 테이블로 추가하는 대안:
  - 기능상 필요성이 크지만, 사용자가 단계별 컨펌을 요청했으므로 먼저 파생 recent events 문서화 범위만 제안한다.
- `control_events`를 즉시 추가하는 대안:
  - MVP에서는 파생 생성으로 시작할 수 있고 사용자가 해당 구현 방식을 문서화하라고 했으므로 보류한다.

## 막힌 점

- 문서 수정은 사용자 컨펌 전에는 진행하지 않는다.
- 이미 직전 턴에서 `hubs.name`, `nodes.name`, `nodes.install_location`, `nodes.install_note`는 사용자의 직접 지시를 근거로 반영된 상태다.

## 다음 단계

1. 사용자에게 1차 수정 범위를 제안하고 컨펌을 받는다.
2. 컨펌을 받으면 `docs/database/web-app-db-design.md`에 "Recent Events 파생 생성 구현" 섹션만 추가한다.
3. 이후 2차, 3차, 4차 수정은 각각 별도 컨펌을 받고 진행한다.
