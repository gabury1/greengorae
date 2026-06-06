# 2026-06-06 DB 설계 현재 상태 요약 로그

## 맥락

Greengorae MVP DB 설계 문서 `docs/database/web-app-db-design.md`를 사용자와 여러 차례 조정했다. 핵심 논점은 앱 quick action과 수동제어 기능을 DB에 어떻게 반영할지였다.

초기에는 `comfort_feedback`과 `manual_controls`를 별도 테이블로 만들고, `manual_controls`를 실제 수동 온도 제어와 연결하는 방향까지 갔다. 하지만 사용자는 협업 방식상 테이블을 임의로 정의하지 말고 대화하면서 만들어야 한다고 지적했다. 이후 단계별로 다시 논의했다.

## 최종 결정

현재 최종 정리는 다음이다.

1. `comfort_feedback`은 확정 테이블이다.

앱에서 사용자가 누른 다음 요청만 기록한다.

- 너무 더워요
- 너무 추워요
- 자동제어 중지

저장 목적은 "누가 언제 어떤 요청을 눌렀는지"다.

2. `manual_controls`는 제거했다.

앱에서 직접 에어컨 온도를 조작하는 기능은 MVP에 넣지 않기로 했다. 따라서 수동 온도 변경 세션/로그 테이블은 필요 없다.

3. `device_commands`는 건드리지 않는 방향으로 정리했다.

내가 추가했던 `device_commands.manual_control_id`는 제거했다. 현재 `device_commands`는 기존 역할인 실제 장치 명령과 ACK/실패 기록만 맡는다.

4. 에어컨 온도 직접 제어는 MVP에서 제외했다.

자동제어 제품의 핵심 검증은 앱 리모컨 기능이 아니라 자동제어가 쾌적성과 절감 효과를 만들 수 있는지다. 직접 온도 제어를 넣으면 fan-out, ACK/실패 처리, 권한, 수동 조작 영향 등으로 범위가 커지고 자동제어 성능 검증이 흐려진다.

## 접은 대안

다음 대안은 현재 제외됐다.

- `manual_controls`를 자동제어 중지 세션 테이블로 두는 방식
- `manual_controls`를 수동 온도 변경 요청마다 append-only 로그로 두는 방식
- `device_commands.manual_control_id`로 수동 온도 요청과 실제 장치 명령을 연결하는 방식
- 앱을 매장 전체 리모컨처럼 동작시키는 직접 온도 설정 기능

## 현재 문서 상태

문서의 확정 테이블 수는 15개다.

`comfort_feedback` 필드는 다음 5개다.

- `id`
- `store_id`
- `member_id`
- `feedback_type`
- `created_at`

`feedback_type` enum은 다음 3개다.

- `TOO_HOT`
- `TOO_COLD`
- `PAUSE_AUTOMATION`

`manual_controls`, `manual_control_id`, `수동 온도 변경` 문구는 제거 확인했다. `git diff --check`도 통과했다.

## 다음 단계

사용자에게 현재 상태를 간결하게 보고한다. 필요하면 이후 작업은 `comfort_feedback`을 실제 migration/API에 반영하는 단계로 넘어갈 수 있다. 단, 지금 요청은 "어떻게 정리됐는지 대답"이므로 추가 수정은 하지 않는다.
