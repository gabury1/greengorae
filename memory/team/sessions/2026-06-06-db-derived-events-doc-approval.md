# 2026-06-06 DB derived recent events 문서화 승인 세션

## 맥락

- 작업 위치: `/Users/junhyeong/Documents/greengorae/be`
- 관련 문서: `docs/database/web-app-db-design.md`
- 직전 세션에서 사용자는 문서 수정을 한 번에 하지 말고, 수정 범위를 먼저 제안하고 컨펌받은 뒤 진행하라고 했다.
- 제안한 1차 수정 범위는 "Recent Events 파생 생성 구현" 섹션만 추가하는 것이었다.
- 제외 범위는 `manual_controls` 테이블 추가, `comfort_feedback` 테이블 추가, Coverage Review 전체 정리, 절감 추정 문구 수정, PIN/zone 관련 누락 항목 정리였다.

## 사용자 승인

- 사용자가 "진행해"라고 답했다.
- 따라서 이번 작업은 1차 수정 범위만 수행한다.

## 작업 원칙

- `docs/database/web-app-db-design.md`에 Recent Events 파생 생성 구현 섹션만 추가한다.
- 다른 테이블 정의나 기존 coverage review 문구는 이번 턴에서 수정하지 않는다.
- 목적은 `control_events` 같은 별도 이벤트 저장 테이블 없이 MVP에서 Recent Events API를 구현하는 방법을 문서화하는 것이다.

## 반영할 내용

- MVP에서는 별도 `control_events` 테이블 없이 시작할 수 있다.
- API service layer에서 여러 원천 테이블을 읽어 공통 `RecentEvent` DTO로 변환한다.
- 원천 후보:
  - `control_decisions`: 자동제어 판단
  - `device_commands`: 명령 발행/ACK/실패/만료
  - `comfort_feedback`: 너무 더워요/너무 추워요
  - `manual_controls`: 자동제어 잠시 중지
  - `control_policies`: 목표 온도 범위 변경
  - `stores.business_hours`: 영업시간/휴무일 변경
- 구현 방식:
  - 각 source row를 `source_type`, `source_id`, `event_type`, `title`, `body`, `source`, `zone_name`, `detail_rows`, `created_at` 형태로 변환한다.
  - source별 query window를 같은 cursor 기준으로 넉넉히 가져온다.
  - 메모리에서 `created_at desc`, stable tie-breaker로 merge sort한다.
  - `source_type:source_id`를 event id로 사용한다.
  - next cursor는 마지막 item의 `(created_at, source_type, source_id)` 기반으로 만든다.
- 한계:
  - 이벤트 문구가 코드 변경에 따라 과거 이벤트까지 바뀔 수 있다.
  - 여러 테이블을 읽어야 하므로 query 최적화가 필요하다.
  - 감사/알림/운영 워크플로가 커지면 별도 event table이 더 낫다.
- 전환 기준:
  - 앱/대시보드가 같은 이벤트 id를 오래 참조해야 할 때
  - 이벤트 문구와 payload를 당시 상태 그대로 보존해야 할 때
  - Slack/알림/운영 검토 상태까지 붙을 때
  - 이벤트 pagination 성능이 문제될 때

## 검토했다 접은 대안

- 바로 `control_events` 테이블 추가:
  - 장점은 API 구현과 pagination이 단순해진다는 점이다.
  - 단점은 MVP 초기에 이벤트 중복 저장과 schema 확정 부담이 커진다는 점이다.
  - 이번 사용자 요청은 파생 구현 방식 문서화이므로 보류한다.
- 기존 Coverage Review까지 함께 수정:
  - 사용자가 한 번에 다 수정하지 말라고 했고, 이번 컨펌 범위가 1차 수정으로 제한되어 있어 보류한다.

## 다음 단계

1. `docs/database/web-app-db-design.md`에 `Recent Events Derived Read Model` 섹션을 추가한다.
2. `git diff --check`로 문서 포맷 문제를 확인한다.
3. 사용자에게 수정 위치와 다음 컨펌 후보를 보고한다.
