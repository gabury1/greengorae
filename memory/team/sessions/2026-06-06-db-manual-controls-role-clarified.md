# 2026-06-06 manual_controls 역할 재정의 로그

## 맥락

Greengorae MVP DB 설계에서 `comfort_feedback`은 최소 로그 테이블로 확정했다. 다음 단계로 `manual_controls`를 논의하고 있다.

처음에는 `manual_controls`를 "자동제어 잠시 중지 상태만 저장하는 테이블"로 단순화할 수 있다고 봤다. 하지만 사용자가 앱 흐름을 더 정확히 설명했다.

## 사용자 설명

사용자는 다음을 말했다.

- 앱에서 사용자가 자동제어 중지를 클릭한다.
- 자동제어가 중지되면 사용자가 수동제어를 할 수 있다.
- 수동제어로 온도 설정을 할 수 있다.

즉 `manual_controls`는 단순 pause flag가 아니라, 자동제어가 멈춘 동안 사용자가 직접 설정한 수동 제어 상태를 담아야 한다.

## 설계상 의미

`manual_controls`는 다음 두 역할을 함께 가진다.

1. 자동제어 중지 구간
2. 그 구간에서 사용자가 설정한 수동 목표 온도

다만 실제 하드웨어로 발행된 IR/MQTT 명령 로그까지 이 테이블에 넣으면 안 된다. 개별 장치 명령의 발행/ACK/실패 기록은 기존 `device_commands`가 맡는다. `manual_controls`는 앱/서버가 현재 자동제어보다 사용자 수동 설정을 우선해야 하는 기간과 값을 판단하는 원천 상태다.

## 접은 대안

접은 대안은 `manual_controls`를 `id`, `store_id`, `member_id`, `starts_at`, `ends_at`, `created_at`만 가진 pause-only 테이블로 두는 방식이다. 사용자가 자동제어 중지 후 온도 설정까지 할 수 있다고 설명했으므로 이 방식은 제품 흐름을 충분히 담지 못한다.

또 다른 대안은 모든 수동 온도 변경을 `device_commands`만으로 표현하는 것이다. 이 경우 현재 active 수동제어 상태와 종료 시각을 알기 어렵고, 자동제어 알고리즘이 "지금 수동제어가 우선인가"를 매번 command log에서 추론해야 하므로 부적절하다.

## 다음 단계

사용자에게 다음 컬럼안을 제시하고 확인받는다.

- `id`
- `store_id`
- `member_id`
- `target_temperature`
- `starts_at`
- `ends_at`
- `created_at`

추가로 확인할 점:

- 수동제어가 매장 단위인지, 특정 에어컨 단위인지. 앱 UX가 매장 전체라면 `aircon_id`는 빼고, 특정 에어컨을 고르는 UI가 있으면 `aircon_id`가 필요하다.
- 상태 컬럼이 필요한지. active 여부는 `starts_at <= now < ends_at`로 계산할 수 있으므로 MVP에서는 `status` 없이 시작할 수 있다.
- 사용자가 온도를 여러 번 바꾸면 row를 새로 만들지, 같은 active row를 업데이트할지. 이력 보존이 중요하면 새 row를 만들고 `created_at`으로 추적한다. 단순 현재 상태가 중요하면 active row update가 낫다.
