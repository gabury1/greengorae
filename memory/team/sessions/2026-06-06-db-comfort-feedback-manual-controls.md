# 2026-06-06 comfort_feedback 및 manual_controls 추가 세션

## 맥락

- 작업 위치: `/Users/junhyeong/Documents/greengorae/be`
- 관련 문서: `docs/database/web-app-db-design.md`
- 직전 사용자는 Recent Events 파생 생성 구현 문서화를 승인했지만, 해당 턴은 중단되어 실제 DB 문서에는 아직 derived events 섹션을 추가하지 않았다.
- 최신 사용자 요청은 `comfort_feedback`, `manual_controls`를 만들자는 것이다.
- 이전 대화에서 `comfort_feedback` 하나에 너무 더워요/너무 추워요와 자동제어 잠시 중지를 모두 넣는 대안도 검토했지만, 감각 피드백과 상태성 수동 제어는 제약이 다르므로 분리하는 것이 좋다고 판단했다.

## 사용자 결정

- `comfort_feedback` 테이블을 만든다.
- `manual_controls` 테이블을 만든다.
- `manual_controls`는 기존에 논의한 `manual_overrides`보다 사용자가 이해하기 쉬운 이름으로 채택한다.

## 결정 근거

### comfort_feedback

- 목적은 매장 사용자가 `너무 더워요`, `너무 추워요`를 눌렀을 때 현장 불편을 저장하는 것이다.
- 이 기능은 즉시 AC 명령을 발행하지 않고, 운영팀 검토와 자동제어 개선의 입력으로 쓴다.
- 필요한 필드는 피드백 유형, 당시 온습도, 선택 메시지, 누가/어느 매장에서 보냈는지, 생성 시각이다.

### manual_controls

- 목적은 매장 사용자가 자동제어를 일정 시간 동안 잠시 멈추고, 중지 중 사용할 희망 설정 온도를 저장하는 것이다.
- 이 기능은 `duration_mode`, `duration_min`, `override_temperature_c`, `starts_at`, `ends_at`, `status` 같은 상태 필드가 필요하다.
- active manual control은 매장 또는 에어컨 기준으로 중복되면 안 된다.
- DB 테이블명은 복수형 `manual_controls`로 두는 것이 일반적이다.

## 반영해야 할 문서 변경

- 현재 설계 범위 테이블 수를 14개에서 16개로 늘린다.
- top-level table list에 `comfort_feedback`, `manual_controls`를 추가한다.
- Tables 섹션에 두 테이블 정의를 추가한다.
- Coverage Review에서 모바일 앱 요구 중 피드백과 수동 제어가 반영됐다고 수정한다.
- "현재 설계가 담지 않는 것"에서 피드백/수동 오버라이드를 제거하거나 표현을 바꾼다.
- Follow-up Decisions에서 수동 오버라이드 관련 미결정을 제거하거나 `manual_controls` active scope 결정으로 좁힌다.
- Initial Migration Order에 두 테이블을 추가한다.

## 검토했다 접은 대안

- `comfort_feedback`에 manual control까지 넣는 통합 테이블:
  - 테이블 수는 줄지만 nullable 필드와 상태 제약이 복잡해져 보류했다.
- `manual_overrides` 명명 유지:
  - HVAC/제어 도메인에서는 정확하지만 팀 커뮤니케이션과 앱 기능명에는 `manual_controls`가 더 적합해서 보류했다.
- `control_events`를 먼저 추가:
  - latest request가 `comfort_feedback`, `manual_controls` 생성으로 바뀌었으므로 이번 턴에서는 두 테이블 추가를 우선한다.

## 막힌 점

- `manual_controls`의 active 중복 제약을 store 기준으로 둘지 aircon 기준으로 둘지는 아직 명확히 확정되지 않았다.
- 현재 앱 문서는 매장 단위 자동제어 잠시 중지에 가깝지만, 에어컨별 제어 모델이 있으므로 후속 구현에서 scope를 더 세밀하게 정해야 한다.
- 이번 문서에는 MVP 기본값으로 store 기준 active 1개를 제안하고, `aircon_id`는 nullable로 둘 수 있다.

## 다음 단계

1. `docs/database/web-app-db-design.md`에 `comfort_feedback`, `manual_controls`를 추가한다.
2. 문서 범위, Coverage Review, Follow-up Decisions, Migration Order를 두 테이블 기준으로 맞춘다.
3. `git diff --check`로 문서 포맷을 검증한다.
4. 사용자에게 변경 내용과 남은 결정인 manual control scope를 보고한다.
