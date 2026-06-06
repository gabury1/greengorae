# 2026-06-06 DB design finish commit/push

## Context
- 사용자가 DB 관련 문서 설계를 완료했다고 보고, 이제 commit/push를 요청했다.
- 현재 핵심 산출물은 `docs/database/web-app-db-design.md`이며, 최종 DB 범위는 16개 테이블이다.
- 마지막으로 추가된 결정은 내부 웹 대시보드에서 에어컨을 조작할 때 `dashboard_ac_control_requests`에 최소 감사 정보를 남기는 것이다.

## Final DB decisions captured
- 앱 빠른 피드백은 `comfort_feedback` 하나로 처리한다.
  - `TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION`만 저장한다.
  - 특정 에어컨, 센서, status는 붙이지 않는다.
- 앱 직접 온도 제어는 MVP에서 제외한다.
  - `manual_controls`, `manual_control_id`, `manual_overrides`는 DB 설계에 넣지 않는다.
- 실제 장치 명령과 ACK/실패 추적은 `device_commands`가 담당한다.
- 대시보드 에어컨 조작 요청은 `dashboard_ac_control_requests`로 별도 기록한다.
  - 최소 필드는 `id`, `store_id`, `aircon_id`, `member_id`, `payload`, `created_at`이다.
  - IP, user agent, request id 같은 보안 감사 확장은 파일럿 전 후속 결정으로 남긴다.
- `hubs.name`, `nodes.name`, `nodes.install_location`, `nodes.install_note`를 포함해 하드웨어 설치 위치 식별 문제를 반영했다.
- `1 AC = 1 zone`은 강제하지 않고, MVP는 `aircons.name`, `aircons.install_location`, `nodes.name`으로 표시한다.
- Recent Events는 MVP에서 저장형 이벤트 테이블 없이 파생 read model로 시작한다.
- 절감 추정은 현재 DB로 계산형 API를 시작할 수 있고, 저장형 추정/근거 테이블은 감사와 재현성이 필요할 때 추가한다.

## Commit/push approach
- 먼저 git 상태와 diff를 확인해 DB 문서 변경과 세션 로그 외의 unrelated 변경이 섞였는지 확인한다.
- 사용자가 명시적으로 DB 문서 완료를 커밋하라고 했으므로, 관련 문서와 팀 세션 로그만 커밋 대상으로 잡는다.
- `AGENTS.md` 같은 작업 지시/환경성 파일이 untracked로 남아 있으면 커밋하지 않는다.
- 커밋 전 `git diff --check`로 공백 오류를 확인하고, 커밋 후 현재 브랜치로 push한다.

## Risks
- 작업 중 생성된 session log가 많기 때문에, 커밋 범위를 잘못 잡으면 unrelated 파일이 포함될 수 있다.
- `device_commands`에 사용자가 원치 않았던 `manual_control_id`가 다시 들어가지 않았는지 최종 확인해야 한다.
