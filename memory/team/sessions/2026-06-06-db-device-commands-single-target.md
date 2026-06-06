# 2026-06-06 device_commands 단일 target 구조 검토

## 맥락

Greengorae backend 레포의 `docs/database/web-app-db-design.md`에서 MVP DB 설계를 검토하던 중, 사용자가 명령 설정/명령 발행 관련 테이블이 너무 복잡해진 것 같다고 질문했다.

현재 문서의 `device_commands`는 서버가 허브/노드/에어컨으로 발행하는 실제 tempio MQTT 명령 로그로 설명되어 있고, 대상 컬럼으로 `aircon_id`, `node_id`, `hub_id`를 모두 nullable로 둔다. 이후 command type별로 `IR_SEND`, `IR_TIMING`은 `aircon_id`, `SET_INTERVAL`, `RESET_NODE`, `TEST`는 `node_id`, `HUB_STATUS`는 `hub_id`가 있어야 한다는 제약을 문장으로 적고 있다.

## 사용자 지적

사용자는 "`device_commands` 테이블이 이상한 것 같다. 1명령은 target이 1개일 텐데"라고 지적했다.

이 지적은 타당하다. 실제 명령 한 건은 하나의 대상에게 보내는 것이 자연스럽다. 현재 설계처럼 `aircon_id`, `node_id`, `hub_id`를 모두 컬럼으로 두면 한 row에서 대상이 셋 중 하나만 있어야 한다는 규칙이 암묵적/문서적 제약으로 남고, DB 구조만 봐서는 단일 대상 모델이 명확히 드러나지 않는다.

## 판단

`device_commands`는 실제 발행 로그로 유지하되, target 표현은 단일화하는 편이 낫다.

추천 방향은 다음과 같다.

- `target_type`: `HUB`, `NODE`, `AIRCON`
- `target_id`: 대상 id

이렇게 하면 한 명령이 하나의 대상만 갖는다는 모델이 컬럼 구조에 직접 드러난다. `command_type`별 대상 검증은 서비스 로직이나 DB check constraint로 보완할 수 있다.

예시:

```text
device_commands
- id
- decision_id nullable
- member_id nullable
- target_type
- target_id
- command_type
- payload
- source
- status
- sent_at
- acked_at
- expires_at
- error_message
- created_at
```

## 검토했다 접은 대안

1. `aircon_id`, `node_id`, `hub_id`를 그대로 두고 "셋 중 정확히 하나만 non-null" check constraint를 추가하는 방식

이 방식은 FK 무결성을 각각 명확히 걸 수 있다는 장점이 있다. 하지만 테이블을 읽는 사람이 계속 세 컬럼을 함께 봐야 하고, 새로운 target 종류가 생기면 컬럼이 늘어난다. MVP 문서와 API 설명도 더 복잡해진다.

2. `device_commands`를 `aircon_commands`, `node_commands`, `hub_commands`로 분리하는 방식

명령 대상별 컬럼은 가장 명확하지만, tempio MQTT 명령 발행/ACK 상태 추적이라는 공통 흐름이 세 테이블로 쪼개진다. recent events, command history, dashboard audit에서 다시 union해야 하므로 현재 MVP에는 과하다.

3. `command_type`별 payload 안에 target을 넣는 방식

테이블 컬럼은 줄지만, target으로 조회하거나 상태를 연결하기 어렵다. ACK/디버깅/운영 로그의 원천 테이블로 쓰기에는 부적절하다.

## 다음 단계

사용자 확인 후 `docs/database/web-app-db-design.md`의 `device_commands` 섹션을 단일 target 구조로 수정하는 것이 좋다.

수정 시 함께 정리할 부분:

- 컬럼 표에서 `aircon_id`, `node_id`, `hub_id`를 제거하고 `target_type`, `target_id`를 추가
- constraints에서 command type별 target 규칙을 `target_type` 기준으로 변경
- payload 예시는 유지하되, target은 payload가 아니라 top-level target 컬럼에 둔다고 명시
- `control_decisions`와 `manual_controls`는 command target 문제가 아니라 "왜 명령이 발생했는지"와 "수동제어 상태"의 문제이므로 분리 유지
