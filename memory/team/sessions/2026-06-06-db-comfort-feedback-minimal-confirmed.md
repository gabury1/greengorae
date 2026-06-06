# 2026-06-06 comfort_feedback 최소 스키마 확정 로그

## 맥락

Greengorae MVP DB 설계 문서에서 `comfort_feedback`과 `manual_controls` 후보를 사용자와 단계적으로 설계하고 있다. 이전에 세부 테이블을 임의로 확정했다가 되돌렸고, 이후 `comfort_feedback`부터 대화로 맞추기로 했다.

## 사용자 피드백

사용자는 `comfort_feedback`에 대해 다음을 명확히 말했다.

- 이 기능은 단순히 체감만 보내는 것이므로 `aircon_id`는 필요 없다.
- `sensor_reading_id`, 온습도 스냅샷 등은 이해가 안 되며 과하다.
- 최소 컬럼은 `id`, `store_id`, `member_id`, `feedback_type`, `created_at`이면 충분하다.
- `status`는 빼야 한다.

## 결정

`comfort_feedback`은 운영 workflow나 센서 스냅샷이 붙은 복잡한 피드백 시스템이 아니라, 앱 quick action에서 매장 사용자 체감 신호를 남기는 최소 로그 테이블로 설계한다.

확정 컬럼:

- `id`
- `store_id`
- `member_id`
- `feedback_type`
- `created_at`

확정 제외:

- `aircon_id`
- `sensor_reading_id`
- `temperature_snapshot`
- `humidity_snapshot`
- `status`
- `note`

## 근거

사용자 액션은 "특정 장치에 대한 정밀 complaint"가 아니라 "현재 매장이 덥다/춥다"는 체감 신호다. 따라서 에어컨, 노드, 센서 측정값과 강하게 묶으면 UX보다 DB가 앞서 나가는 구조가 된다.

이 테이블은 나중에 자동제어 알고리즘이 참고할 수 있지만, 지금 단계에서는 자동제어/명령과 직접 연결하지 않는다. 필요하면 `control_decisions.reasoning`이 최근 피드백을 참고했다는 집계/요약만 남길 수 있다.

## 다음 단계

`docs/database/web-app-db-design.md`에 `comfort_feedback`만 확정 테이블로 추가한다. 테이블 수는 14개에서 15개로 바꾸고, 누락 목록에서는 "너무 더워요/추워요" 항목을 제거한다. `manual_controls`는 아직 후보로 유지한다.
