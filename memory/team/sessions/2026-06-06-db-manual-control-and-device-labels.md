# 2026-06-06 DB manual control 명명과 장치 위치 필드 검토

## 맥락

- 작업 위치: `/Users/junhyeong/Documents/greengorae/be`
- 관련 문서: `docs/database/web-app-db-design.md`
- 직전 흐름:
  - `../web-dashboard`, `../mobile-app` 문서 전체를 기준으로 현재 DB 설계가 기능을 담는지 검토했다.
  - 처음에는 `manual_overrides`, `comfort_feedback`, `control_events`, `savings_events`, `savings_estimates`, `store_zones`, PIN 등을 누락으로 봤다.
  - 사용자가 MVP 기준을 다시 정리했다. PIN은 소셜 로그인 + invite code로 덮어씌우므로 제외, `1 AC = 1 zone`은 강제 아님, 절감 추정은 현재 DB로도 계산 가능, 장치 등록은 현재 `hubs`/`nodes`/`aircons` 구조로 처리 가능하다는 기준이다.
  - 재검토 결과, 현재 DB로 MVP 기능 상당수는 가능하되 하드웨어 노드 위치 식별 이름은 부족하다고 판단했다.

## 이번 사용자 요청

사용자는 다음을 물었다.

1. `manual_overrides` 대신 `manual_control`로 이름을 바꾸는 것이 어떤지.
2. `control_events` 같은 별도 이벤트 테이블 없이 파생 생성하면 어떤 식으로 구현해야 하는지.
3. 지금 DB로도 충분히 구현 가능한지.
4. `nodes.name`, `nodes.install_location`, `nodes.install_note`를 추가하고, `hubs`에도 `name`을 추가하자.

## 현재 판단

### manual_control 명명

- `manual_control`은 사용자에게 더 직관적인 이름이다.
- 하지만 DB 테이블명으로는 단수형보다 복수형 `manual_controls`가 일반적이다.
- 기능 의미가 "수동 명령 1건"인지 "자동제어를 일정 기간 중지하는 상태"인지에 따라 이름이 갈린다.
  - 수동 명령 1건이면 이미 `device_commands.source = MANUAL` 또는 dashboard/user source로 표현 가능하다.
  - 자동제어를 일정 시간 멈추고 설정 온도를 유지하는 상태라면 `manual_controls` 또는 `manual_control_sessions`가 더 적합하다.
- `manual_overrides`는 기술적으로는 정확하지만, 사용자와 팀 대화에서는 `override`보다 `manual_control`이 이해하기 쉽다.
- 추천은 DB 테이블명 `manual_controls`, API/앱 용어 `manual control` 또는 한국어 `자동제어 잠시 중지`다.

### 파생 이벤트 생성

- 별도 `control_events` 테이블 없이도 API 응답 시점에 여러 원천 테이블을 읽어 user-facing recent events를 만들 수 있다.
- 원천 후보:
  - `control_decisions`: 자동제어 판단, 판단 이유, action
  - `device_commands`: 실제 명령 발행, ACK/실패/만료
  - `comfort_feedback`: 너무 더워요/추워요
  - `manual_controls`: 자동제어 잠시 중지 시작/종료
  - `control_policies`: 목표 온도 범위 변경
  - `stores.business_hours`: 영업시간 변경
- 구현 방식은 service layer에서 각 원천을 공통 `RecentEvent` DTO로 변환하고, `created_at` 기준 merge sort/pagination하는 것이다.
- 단점은 cursor pagination과 문구 안정성이 복잡해지고, 이벤트 문구 변경 시 과거 이벤트 표현도 바뀔 수 있다는 점이다.
- 장점은 테이블 수가 줄고, 원천 데이터 중복 저장이 줄어든다는 점이다.

### 지금 DB로 충분한지

- "현재 설계 문서 그대로"라면 `manual_controls`와 `comfort_feedback`이 없어서 모바일 quick action 두 개는 충분하지 않다.
- 하지만 사용자가 요청한 위치 필드 추가와 `manual_controls`, `comfort_feedback` 최소 추가 또는 대체 설계를 하면 MVP 구현은 가능하다.
- 절감 추정은 저장형 테이블 없이 계산형 API로 시작할 수 있다.
- Recent Events도 별도 이벤트 테이블 없이 파생형으로 시작할 수 있다.

## 검토했다 접은 대안

- `comfort_feedback` 하나에 manual control까지 넣는 통합 테이블:
  - 테이블 수는 줄지만 active manual control 제약과 종료 시각/온도 필드가 feedback과 맞지 않아 접었다.
- `control_events`를 무조건 추가:
  - API 구현은 쉬워지지만 MVP 초기에 이벤트 중복 저장과 문구 고정 부담이 있어, 파생형으로 시작하는 대안도 가능하다고 본다.
- `manual_overrides` 유지:
  - 기술적으로는 정확하나 팀 커뮤니케이션과 product wording에서는 `manual_control`이 더 이해하기 쉬워 이름 변경을 긍정적으로 본다.

## 막힌 점

- 사용자가 `nodes`/`hubs` 필드 추가는 명확히 지시했지만, `manual_control(s)` 테이블 자체를 문서에 추가할지까지는 아직 최종 지시가 애매하다.
- 따라서 문서 수정 시 장치 위치 필드는 바로 반영 가능하지만, manual control 테이블은 사용자 확인 또는 명확한 진행 지시가 있으면 반영하는 것이 안전하다.

## 다음 단계

1. 사용자에게 `manual_control` 명명은 좋지만 DB 테이블은 `manual_controls`를 추천한다고 답한다.
2. 파생 recent events 구현 방식을 service layer DTO merge 방식으로 설명한다.
3. 현재 DB로 가능한 범위와 부족한 최소 보강을 명확히 답한다.
4. 사용자가 명시한 장치 위치 필드는 `docs/database/web-app-db-design.md`에 반영한다.
