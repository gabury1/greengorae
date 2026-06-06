# 2026-06-06 manual_controls 제거 및 feedback 통합 결정

## 맥락

Greengorae MVP DB 설계에서 `comfort_feedback`과 `manual_controls`를 논의했다. `comfort_feedback`은 처음에 덥다/춥다 체감 신호만 저장하는 최소 로그로 확정했다. 이후 앱에서 자동제어 중지 후 수동 온도 설정까지 가능하다는 흐름을 전제로 `manual_controls`와 `device_commands.manual_control_id`를 문서에 추가했다.

하지만 사용자가 근본적으로 "에어컨 온도 컨트롤 기능을 지금 왜 넣어야 하지"라고 재검토했고, MVP에서는 앱 리모컨 기능이 핵심이 아니라는 방향으로 다시 판단했다.

## 사용자 최종 결정

사용자는 다음을 명확히 결정했다.

- 앱에서 에어컨 온도 컨트롤 기능은 필요 없다.
- `manual_controls`는 빼야 한다.
- 별도 수동제어 테이블을 만들지 않는다.
- `comfort_feedback`에 다음 요청만 기록하면 된다.
  - 덥다
  - 춥다
  - 자동제어 중지
- 필요한 기록은 "누가 언제 어떤 요청을 눌렀는지"다.

## 왜 이렇게 결정했는가

MVP의 핵심은 앱을 리모컨으로 만드는 것이 아니라 자동제어가 쾌적성과 절감 효과를 만들 수 있는지 검증하는 것이다. 앱에서 직접 온도를 설정하고 장치로 명령을 쏘는 기능을 넣으면 제품 범위가 갑자기 커진다.

온도 직접 제어를 넣으면 다음 문제가 생긴다.

- 사용자가 입력한 온도를 매장 전체 에어컨에 fan-out해야 한다.
- 장치별 성공/실패/ACK를 처리해야 한다.
- 자동제어 성능 검증과 사용자의 직접 조작 영향이 섞인다.
- 앱이 자동제어 제품이 아니라 리모컨 앱처럼 보일 수 있다.
- 권한, 실패 처리, UI 상태, 재시도, 부분 성공 같은 설계가 추가된다.

반대로 지금 필요한 것은 사용자의 불편/개입 의사를 단순히 남기는 것이다. "덥다", "춥다", "자동제어 중지"는 모두 사용자의 요청 신호이며, 이 신호를 남겨 자동제어 알고리즘이나 운영 판단이 참고하면 충분하다.

## 접은 대안

접은 대안은 다음과 같다.

- `manual_controls`를 수동제어 세션 테이블로 두는 방식
- `manual_controls`를 온도 변경 요청마다 쌓는 append-only 로그로 두는 방식
- `device_commands.manual_control_id`로 수동 온도 요청과 실제 장치 명령을 연결하는 방식
- 앱에서 직접 온도 설정을 받고 장치로 바로 쏘는 리모컨형 흐름

이 대안들은 MVP 범위를 넘어선다.

## 다음 단계

`docs/database/web-app-db-design.md`를 다음처럼 수정한다.

- `manual_controls` 테이블 제거
- `device_commands.manual_control_id` 제거
- 테이블 수를 16개에서 15개로 되돌림
- `comfort_feedback.feedback_type`을 `TOO_HOT`, `TOO_COLD`, `PAUSE_AUTOMATION`으로 확장
- `comfort_feedback` 설명을 체감 피드백만이 아니라 앱 quick action 요청 로그로 수정
- Recent Events, Coverage, Migration Order를 새 결정에 맞게 갱신
