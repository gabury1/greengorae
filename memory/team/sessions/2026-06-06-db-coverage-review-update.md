# 2026-06-06 DB Coverage Review 문구 수정 승인 세션

## 맥락

- 작업 위치: `/Users/junhyeong/Documents/greengorae/be`
- 관련 문서: `docs/database/web-app-db-design.md`
- 직전 1차 수정:
  - `Recent Events Derived Read Model` 섹션을 추가했다.
  - 목적은 별도 `control_events` 테이블 없이 MVP에서 recent events API를 파생 생성하는 방법을 문서화하는 것이었다.
  - `git diff --check` 통과를 확인했다.

## 이번 사용자 승인

- 다음 컨펌 후보로 Coverage Review 정리를 제안했다.
- 제안 내용:
  - PIN 누락 제거
  - `1 AC = 1 zone` 강제 표현 완화
  - 절감 추정은 "현재 DB로 계산 가능, 저장형은 후속"으로 바꾸기
- 사용자가 "진행해"라고 승인했다.

## 작업 범위

- `docs/database/web-app-db-design.md`의 Coverage Review와 Follow-up Decisions 주변 문구만 수정한다.
- 테이블 구조 자체는 이번 단계에서 추가하지 않는다.
- `manual_controls`, `comfort_feedback` 테이블 추가는 다음 단계 컨펌 대상으로 남긴다.

## 반영할 사용자 결정

1. PIN 흐름은 최신 MVP에서 제거된 것으로 본다.
   - 소셜 로그인 + invite code membership으로 덮어쓴다.
   - 따라서 PIN credential/session 테이블은 현재 MVP 누락으로 적지 않는다.
2. `1 AC = 1 zone`은 강제가 아니다.
   - 모바일 디자인에서 zone card 표현이 있지만 DB에서 `store_zones`를 MVP 필수로 강제하지 않는다.
   - `aircons.name`, `aircons.install_location`, `nodes.name` 등으로 시작 가능하다.
3. 절감 추정은 현재 DB로 계산 가능하다.
   - `aircons.rated_kw`, `stores.aircon_count` 또는 active `aircons` 개수, `device_commands`, `control_decisions`, `control_policies`, `stores.business_hours`로 계산형 API를 만들 수 있다.
   - 저장형 `savings_events`, `savings_estimates`는 숫자 재현성/감사/근거 고정이 필요할 때 추가한다.
4. 대시보드 장치 등록은 현재 `hubs`, `nodes`, `aircons` 구조로 가능하다.
   - 이미 `hubs.name`, `nodes.name`, `nodes.install_location`, `nodes.install_note`를 추가했다.
5. Recent Events는 파생 read model로 시작 가능하다.
   - 별도 event table은 후속 전환 기준에 따라 추가한다.

## 수정 대상

- "부분 충돌 또는 문서 동기화 필요" 표:
  - PIN flow 항목을 legacy draft 기준으로 완화하거나 제거한다.
  - Zone/AC profile 항목을 "후속 검증"으로 완화한다.
- "현재 설계가 담지 않는 것" 표:
  - `구역/AC 타일`, `절감 추정 입력값`, `절감 추정 결과`, `절감 근거 이벤트`, `PIN 로그인` 문구를 수정한다.
  - PIN은 삭제한다.
  - 절감 추정은 "현재 계산 가능, 저장형 테이블은 후속"으로 변경한다.
  - `store_zones`는 MVP 필수 누락이 아니라 후속 후보로 낮춘다.
- Follow-up Decisions:
  - PIN flow 결정 항목 삭제.
  - `store_zones` 결정 항목을 "필수 도입 여부"가 아니라 "후속 필요성 검증"으로 표현한다.

## 검토했다 접은 대안

- Coverage Review 전체를 새로 쓰는 대안:
  - 문서가 커지고 이전 맥락을 과도하게 바꿀 수 있어, 승인된 항목 위주로 좁게 수정한다.
- 절감 저장형 테이블을 바로 추가하는 대안:
  - 이번 범위는 Coverage Review 문구 수정이므로 보류한다.
- `store_zones`를 완전히 삭제하는 대안:
  - 후속 확장 후보로는 여전히 의미가 있으므로 "MVP 필수 아님"으로 완화한다.

## 다음 단계

1. Coverage Review와 Follow-up Decisions 문구를 수정한다.
2. `git diff --check`로 검증한다.
3. 사용자에게 변경 요약과 다음 컨펌 후보를 보고한다.
