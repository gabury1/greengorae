# 2026-06-06 manual_controls 리모컨형 수동제어 흐름 정리

## 맥락

Greengorae MVP DB 설계에서 `manual_controls` 후보를 사용자와 맞추고 있다. 앞선 논의에서 `comfort_feedback`은 단순 체감 로그로 확정했다. `manual_controls`는 자동제어 중지와 수동 온도 설정을 함께 다뤄야 한다는 방향까지 확인했다.

## 사용자 설명

사용자는 다음을 명확히 말했다.

- 사용자가 자동제어 금지를 요청하면 그때부터 앱은 거의 리모컨처럼 동작한다.
- 사용자가 입력한 온도를 바로 장치로 쏴줘야 한다.
- 당연히 그 기록도 남아야 한다.

## 설계상 의미

`manual_controls`는 단순히 "자동제어가 꺼져 있음"을 나타내는 상태 테이블만으로는 부족하다. 실제 제품 흐름은 다음과 같다.

1. 사용자가 자동제어 중지를 요청한다.
2. 서버는 해당 기간 동안 자동제어 루프보다 사용자 입력을 우선한다.
3. 사용자가 앱에서 온도를 입력한다.
4. 서버는 그 온도를 실제 장치 명령으로 즉시 발행한다.
5. 수동제어 상태와 실제 명령 발행/ACK/실패 이력이 모두 남아야 한다.

## 현재 판단

역할 분리는 다음이 맞다.

- `manual_controls`: 자동제어 중지/수동제어 세션과 사용자가 선택한 현재 목표 온도 기록
- `device_commands`: 실제 허브/노드/에어컨으로 발행한 명령과 ACK/실패 이력

이 둘은 연결되어야 한다. 사용자가 수동제어 중 온도를 여러 번 바꾸면 `manual_controls`는 현재 세션 상태를 나타내고, `device_commands`에는 각 온도 변경마다 실제 발행된 명령이 쌓인다.

## 접은 대안

`manual_controls`만으로 모든 기록을 끝내는 방식은 접는다. 이 방식은 "사용자가 몇 도를 입력했는지"는 남길 수 있지만, 실제 장치로 명령이 발행됐는지, ACK가 왔는지, 실패했는지를 알 수 없다.

반대로 `device_commands`만으로 수동제어 상태를 추론하는 방식도 접는다. 이 방식은 실제 명령 로그는 남지만, "현재 자동제어가 언제까지 금지되어 있는지"와 "현재 수동제어 세션의 기준 온도"를 매번 로그에서 계산해야 해서 서버 제어 로직이 불안정해진다.

## 다음 단계

사용자에게 `device_commands.manual_control_id`를 추가해 두 테이블을 연결하는 방향을 제안한다.

확정 후보:

- `manual_controls`: `id`, `store_id`, `member_id`, `target_temperature`, `starts_at`, `ends_at`, `created_at`
- `device_commands`: nullable `manual_control_id` FK 추가. `source = MANUAL`이고 수동제어 세션에서 발행된 온도 명령이면 연결

아직 확인할 점:

- 수동제어가 매장 전체 기준인지 특정 에어컨 기준인지
- 특정 에어컨 기준이면 `manual_controls.aircon_id`가 필요하다
- 매장 전체 기준이면 `manual_controls`는 store-level 세션이고, 실제 각 에어컨 명령은 여러 `device_commands` row로 남긴다
