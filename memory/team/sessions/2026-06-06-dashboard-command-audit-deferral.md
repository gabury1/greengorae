# 2026-06-06 dashboard command audit deferral

## Context
- 사용자는 현재 DB 설계가 mobile-app과 web-dashboard 기능을 충분히 담는지 검토한 뒤, 남은 쟁점 중 하나인 "대시보드 명령 감사"를 MVP에서 나중에 해도 되는지 물었다.
- 직전 검토 기준 현재 DB 설계는 15개 테이블이며, `device_commands`에는 실제 명령 로그와 ACK 상태가 들어가지만 IP, user agent, request id 같은 대시보드 보안 감사 필드는 없다.
- web-dashboard 보안 문서는 command audit log에 `created_by_email`, IP, user agent, request id 저장을 P1/파일럿 전 강화 항목으로 언급한다.

## Current reasoning
- MVP 내부 검증 도구 단계에서는 명령이 언제 어떤 장치로 발행됐고 ACK/실패가 어떻게 되었는지를 `device_commands`로 확인할 수 있으면 E2E 검증은 가능하다.
- 다만 운영 환경에서 여러 관리자가 실제 매장 장치를 제어하거나, 장애/오조작 책임 추적이 필요해지면 감사 정보가 필요하다.
- 따라서 "나중에"는 가능하지만, 첫 파일럿이나 외부 노출 전에 빠르게 추가할 수 있도록 후속 결정으로 남겨야 한다.

## Rejected alternative
- 지금 즉시 audit table을 추가하는 안은 현재 사용자가 DB 설계 범위를 최소화하고 기능 우선으로 정리하려는 방향과 맞지 않는다.
- 반대로 감사 요구를 완전히 삭제하는 것도 위험하다. 수동 명령은 실제 장치 상태를 바꾸므로 누가 어떤 세션/요청에서 보냈는지 남길 필요가 생긴다.

## Recommended next step
- 현재 MVP DB에는 `device_commands.member_id`, `created_at`, `payload`, `status`, `sent_at`, `acked_at`, `error_message`까지만 둔다.
- DB 문서의 "현재 설계가 담지 않는 것" 또는 "Follow-up Decisions"에는 대시보드 명령 감사가 파일럿 전 보강 대상임을 유지한다.
