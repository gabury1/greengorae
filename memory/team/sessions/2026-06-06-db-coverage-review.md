# 2026-06-06 DB coverage review session

## Context
- 사용자는 Greengorae 백엔드 레포에서 DB 설계가 거의 완료된 상태라고 보고, `web-dashboard`와 `mobile-app` 문서를 다시 읽어 현재 DB가 모든 기능을 담을 수 있는지 검토해 달라고 요청했다.
- 직전까지의 결정은 `comfort_feedback`만으로 앱의 빠른 체감 피드백과 자동제어 중지 요청을 기록하고, 앱 직접 온도 제어와 `manual_controls`는 MVP 범위에서 제거하는 방향이었다.
- `device_commands`는 실제 장치 명령 로그 역할을 유지하며, 수동 제어용 FK나 `manual_control_id` 같은 확장은 제거된 상태여야 한다.

## Decisions and rationale to preserve
- 자동제어 중지 요청은 에어컨 온도 변경 기능이 아니라 사용자 요청 로그이므로 `comfort_feedback.feedback_type = PAUSE_AUTOMATION`으로만 기록한다.
- 너무 덥다/춥다 역시 특정 에어컨이나 센서에 직접 묶지 않고 매장 단위 체감 요청으로 남긴다. 이유는 앱 빠른 액션의 입력 의미가 "어느 장치를 조작했다"가 아니라 "이 매장에서 사용자가 불편을 느꼈다"이기 때문이다.
- 사용자 직접 온도 제어는 현재 제품 기능에서 빠졌으므로 `manual_controls` 테이블과 `device_commands.manual_control_id`는 만들지 않는다.
- 대시보드/앱 문서 대비 DB 커버리지를 검토할 때도 위 결정을 기준으로, 빠진 기능인지 의도적으로 제외한 기능인지 구분해서 보고해야 한다.

## Alternatives rejected
- `comfort_feedback`에 `aircon_id`, `sensor_id`, `status`를 넣는 안은 빠른 피드백 로그가 장치 제어/처리 상태 테이블처럼 커져서 제외했다.
- `manual_controls`를 별도 테이블로 두고 장치 명령과 연결하는 안은 앱 리모컨 기능을 MVP에서 제거하면서 제외했다.
- `device_commands`에 수동 제어 출처 FK를 넣는 안은 장치 명령 테이블의 현재 역할을 넓히는 변경이라 사용자 지시에 따라 제거했다.

## Next step
- `web-dashboard`와 `mobile-app` 쪽 문서를 실제로 읽고, 현재 `docs/database/web-app-db-design.md`의 15개 테이블이 기능별 데이터를 수용하는지 read-only로 검토한다.
- 검토 결과는 "담을 수 있음", "의도적으로 저장하지 않음", "추가 설계 필요"로 나누고, 파일 근거를 함께 제시한다.
