# 2026-06-06 dashboard AC control request fields confirmed

## Context
- 사용자가 대시보드에서 에어컨을 조작할 때 별도 기록으로 남길 필드를 확정했다.
- 확정된 목적은 복잡한 보안 감사 전체가 아니라, 최소한 "누가, 어디의, 어떤 에어컨을, 어떤 payload로, 언제 조작했는지"를 DB에 남기는 것이다.
- 직전 대화에서는 이 테이블을 `device_commands` 대체가 아니라 상위 대시보드 조작 요청 로그로 두는 방향을 제안했다.

## Decision
- 대시보드 에어컨 조작 요청은 별도 테이블로 둔다.
- 최소 필드는 다음 의미만 담는다.
  - 누가: `member_id`
  - 어디의: `store_id`
  - 어떤 에어컨: `aircon_id`
  - 뭘로 조작했는지: `payload`
  - 언제: `created_at`
- 실제 장치 발행, ACK, 실패 상태는 계속 `device_commands`가 담당한다.

## Why
- `device_commands`는 허브/노드/에어컨으로 실제 발행된 저수준 명령 로그라 ACK 추적에 적합하다.
- 대시보드 사용자가 화면에서 누른 요청은 운영자 행동 로그이므로 별도 요청 테이블로 분리하면 추후 감사/보안 확장이 쉽다.
- 다만 지금은 IP, user agent, request id까지 넣지 않고 사용자가 확정한 최소 필드에 맞춘다. 이전 논의처럼 과도한 필드 추가를 피하기 위해서다.

## Next step
- `docs/database/web-app-db-design.md`에 `dashboard_ac_control_requests` 테이블을 최소 스키마로 반영한다.
- 테이블 수와 coverage/follow-up 문구도 이 결정에 맞게 조정한다.
