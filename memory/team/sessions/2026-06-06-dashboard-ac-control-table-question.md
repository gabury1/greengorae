# 2026-06-06 dashboard AC control table question

## Context
- 사용자는 대시보드 명령 감사는 MVP 이후로 미뤄도 되는지 확인한 뒤, 대시보드에서 에어컨을 조작하는 요청을 별도 테이블 하나로 모아도 되는지 물었다.
- 현재 DB 설계에서는 실제 장치 명령 로그를 `device_commands`가 담당한다. `device_commands`는 `aircon_id`, `node_id`, `hub_id`, `member_id`, `command_type`, `payload`, `source`, `status`, `sent_at`, `acked_at`, `expires_at`, `error_message`를 가진다.
- 직전 사용자 지시에서 앱의 수동 온도 제어는 MVP에서 제거했고, `manual_controls`와 `device_commands.manual_control_id`는 만들지 않는 것으로 정리했다. 따라서 이번 질문은 앱 수동제어가 아니라 내부 web-dashboard 에어컨 조작에 한정해서 판단해야 한다.

## Reasoning
- 대시보드에서 에어컨 조작을 별도 테이블로 만들 수는 있지만, 실제 MQTT/IR 명령 상태와 ACK는 결국 `device_commands`에 남아야 한다.
- 별도 테이블을 만든다면 역할은 "사람이 대시보드에서 누른 고수준 조작 요청"이고, `device_commands`는 "그 요청이 변환되어 장치로 나간 저수준 명령과 ACK"가 된다.
- 이 구조는 사용자가 걱정한 명령 감사와 대시보드 조작 이력을 분리하기 좋지만, MVP에서는 테이블이 늘고 request-command 매핑 로직이 생긴다.
- 반대로 별도 테이블 없이 `device_commands.source = MANUAL` + `member_id` + payload로만 시작하면 구현이 단순하다. 단, 대시보드의 확인 모달 입력값, 요청 IP/user agent/request id, 실패 전 검증 단계 같은 감사 정보를 풍부하게 남기기는 어렵다.

## Recommendation to answer
- 가능은 하다.
- 다만 이름은 `manual_controls`보다 `dashboard_control_requests` 또는 `dashboard_ac_control_requests`가 더 명확하다. 앱 수동제어와 섞이지 않기 때문이다.
- MVP에서는 `device_commands`만으로 시작해도 충분하고, 파일럿 전에 감사/요청 이력을 강화할 때 별도 테이블을 추가하는 흐름이 안전하다.
- 지금 당장 별도 테이블을 넣는다면 반드시 `device_commands`를 대체하지 말고 상위 요청 테이블로 두어야 한다.
