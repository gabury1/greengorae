# 2026-06-06 device_commands manual_control_id 제거

## 맥락

Greengorae MVP DB 설계 문서에서 `device_commands.manual_control_id`가 남아 있었다. 이 필드는 `manual_controls`를 수동 온도 변경 요청 로그로 설계하던 중 내가 추가한 것이다.

이후 사용자는 에어컨 온도 직접 제어 기능은 MVP에서 필요 없고, `comfort_feedback`에 "덥다/춥다/자동제어 중지" 요청을 누가 언제 눌렀는지만 기록하면 된다고 결정했다. 또한 `device_commands`를 건드리지 말고 `manual_controls` 관련 범위만 다뤄야 한다고 지적했다.

## 사용자 요청

사용자는 `manual_control_id` 라인이 내가 넣은 것인지 확인했고, 내가 넣은 것임을 인정한 뒤 "쳐 빼라"라고 요청했다.

## 작업 범위

이번 작업은 오직 내가 추가한 `device_commands.manual_control_id` 관련 변경만 제거한다.

제거 대상:

- `device_commands` 컬럼 표의 `manual_control_id`
- constraints의 "수동 온도 변경 요청에서 발행한 명령이면 `manual_control_id`가 있어야 한다" 문장

건드리지 않을 대상:

- `device_commands`의 나머지 컬럼과 제약
- `comfort_feedback`의 `PAUSE_AUTOMATION` 확장
- 테이블 수/마이그레이션/coverage 등 현재 결정과 맞춰 이미 바뀐 문구

## 이유

`manual_control_id`는 온도 직접 제어 기능을 전제로 한 연결 필드다. 지금 MVP 결정에서는 온도 직접 제어를 빼고, 자동제어 중지는 단순 사용자 요청으로만 기록한다. 따라서 이 필드는 현재 설계와 맞지 않고, 내가 임의로 넓힌 범위라 제거해야 한다.

## 다음 단계

제거 후 `rg`로 `manual_control_id`가 남지 않았는지 확인하고, `git diff --check`로 문서 형식을 검증한다.
