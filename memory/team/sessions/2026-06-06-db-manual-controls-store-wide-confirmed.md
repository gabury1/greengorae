# 2026-06-06 manual_controls 매장 전체 수동제어 확정 로그

## 맥락

Greengorae MVP DB 설계에서 `manual_controls`를 사용자와 단계적으로 확정하고 있다. `comfort_feedback`은 이미 "매장 단위 체감 신호"로 최소 컬럼만 남기는 방향으로 확정했다.

`manual_controls`는 처음에 단순 자동제어 중지 상태로 볼 수 있는지 논의했지만, 사용자는 앱에서 자동제어를 금지하면 앱이 거의 리모컨처럼 동작하고 사용자가 입력한 온도를 즉시 장치로 보내야 한다고 설명했다.

## 사용자 확정

사용자는 수동제어 대상에 대해 다음을 확정했다.

- 특정 에어컨 제어가 아니다.
- 사용자가 설정하는 것은 "매장 온도"다.
- 따라서 매장 전체에 명령을 보낸다.

## 설계 결정

`manual_controls`는 매장 단위 수동제어 세션 테이블로 둔다. 특정 에어컨을 선택하는 UX가 아니므로 `manual_controls.aircon_id`는 넣지 않는다.

역할은 다음과 같이 분리한다.

- `manual_controls`: 사용자가 자동제어를 금지하고 매장 목표 온도를 몇 도로 설정했는지 저장한다.
- `device_commands`: 그 매장 목표 온도를 실제 에어컨/허브/노드로 보낸 개별 명령과 ACK/실패를 저장한다.

즉 사용자가 24도를 입력하면 `manual_controls.target_temperature`가 24도가 되고, 실제 매장 내 에어컨들로 나간 IR/MQTT 명령은 각 `device_commands` row에 남는다.

## 왜 이렇게 하는가

자동제어 금지 후 앱은 매장 전체 리모컨처럼 동작한다. 하지만 "현재 수동제어 세션"과 "장치별 명령 발행 이력"은 다른 책임이다.

`manual_controls`만으로 모든 것을 저장하면 ACK/실패/장치별 명령 이력을 알기 어렵다. 반대로 `device_commands`만으로 수동제어 상태를 추론하면 자동제어 루프가 "지금 언제까지 사용자 수동제어를 우선해야 하는지"를 안정적으로 판단하기 어렵다.

그래서 두 테이블을 연결한다.

- `manual_controls.id`는 수동제어 세션의 원천이다.
- `device_commands.manual_control_id`는 어떤 수동제어 세션에서 발생한 실제 장치 명령인지 연결한다.

## 접은 대안

`manual_controls.aircon_id`를 두는 대안은 접는다. 지금 제품 흐름은 특정 에어컨 리모컨이 아니라 매장 온도 설정이고, 실제 장치별 fan-out은 `device_commands`가 담당하면 된다.

`status` 컬럼을 두는 대안도 MVP에서는 보류한다. active 여부는 `starts_at <= now < ends_at`로 판단할 수 있다. 취소/조기 종료 workflow가 생기면 나중에 `ended_at` 또는 `status`를 추가한다.

## 다음 단계

`docs/database/web-app-db-design.md`에 다음을 반영한다.

- 테이블 수를 15개에서 16개로 갱신
- `manual_controls` 테이블 추가
- `device_commands.manual_control_id` nullable FK 추가
- Recent Events, Coverage, Missing, Migration Order를 16개 테이블 기준으로 갱신
