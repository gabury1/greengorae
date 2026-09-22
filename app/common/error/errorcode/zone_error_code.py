"""common · Exception — zone 도메인(매장 안의 공간) 실패의 에러코드 카탈로그.

존의 존재·이름 유일성·에어컨 배정·시간표 값·모드 예약처럼 zone 도메인이 소유하는 업무
규칙의 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 모은다. 파일명이 채널(`dashboard`)이 아니라
도메인을 따르는 것은 R4 다 — 같은 존 업무면 어느 채널이 불러도 같은 실패가 난다.

- 매장 존재 판정(`STORE_NOT_FOUND`)은 여기 없다. 존만의 실패가 아니라 여러 호출자가
  공유하므로 `store_error_code.StoreErrorCode` 하나로 모여 있다(`DeviceErrorCode` 와 같은
  자리·같은 근거).
- **이 카탈로그가 서기 전까지 존 갈래는 부재를 값으로 말했다.** 저장소 포트
  (`ports/repositories/zone_repository.py`)가 `None`/`False` 를 돌려주고 아무도 번역하지
  않았는데, 그건 존 전용 어휘가 없어서였다 — 남의 도메인 코드를 빌리면 응답 `code` 에
  매장·장비 어휘가 실려 나간다(`error_handler.py` 가 enum 멤버 이름을 그대로 싣는다).
  이제 그 번역은 **창구(유즈케이스)** 가 진다. 포트는 여전히 값으로 말한다 — 어느 쪽이
  번역을 지는지의 근거는 `application/zone/get_zone_detail_usecase.py` 모듈 docstring.
- `ZONE_NAME_TAKEN` 은 저장 제약 `uq_zones_store_id_name`(`lower(name)` · `ACTIVE` 만)과
  짝이다. 제약의 술어를 손대면 그것을 선판정하는 `ZoneService.is_name_taken` 도 함께 봐야
  한다 — 둘이 갈리면 "여기선 되는데 저장이 거부" 가 원인 없는 실패로 보인다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class ZoneErrorCode(BaseErrorCode):
    # 404: 존 행이 없거나 남의 매장 것이다. 둘을 가르지 않는 것은 의도다 — 가르면 남의
    # 매장 존 id 를 넣어 보는 것만으로 그 id 의 실재 여부가 새어 나간다.
    ZONE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "존을 찾을 수 없습니다")
    # 409: 같은 매장에 같은 이름의 운영 중(ACTIVE) 존이 이미 있다. 접힌 존 이름은
    # 재사용할 수 있다 — 저장 제약이 부분 UNIQUE 라 그것이 정본 술어다.
    ZONE_NAME_TAKEN = (HTTPStatus.CONFLICT, "이미 매장에서 사용 중인 존 이름입니다")
    # 400: 요청 본문이 가리킨 존이 그 매장 소속이 아니다(없는 존도 같은 코드로 접는다 —
    # 가르면 남의 매장 존 id 를 넣어 보는 것만으로 실재 여부가 샌다). 위 `ZONE_NOT_FOUND`
    # 와 가르는 축은 "존이 경로 자원이냐 본문 값이냐" 다: 존 자체를 다루는 창구
    # (`/zones/{zone_id}`)에서는 없는 자원이라 404 지만, 피드백 접수처럼 **다른 것을
    # 만들면서 존을 참조**하는 자리에서는 자원이 아니라 본문이 성립하지 않는 것이라 400 이다
    # (형제 `ZONE_AIRCON_NOT_IN_STORE` 가 같은 자리·같은 등급).
    ZONE_NOT_IN_STORE = (HTTPStatus.BAD_REQUEST, "해당 매장 소속 존이 아닙니다")
    # 400: 배정하려는 에어컨이 그 매장 소속이 아니다(없는 에어컨도 같은 코드로 접는다 —
    # 가르면 남의 매장 에어컨 id 를 넣어 보는 것만으로 실재 여부가 샌다). 판정 재료는
    # `AirconRepository.update` 의 **잠그는 SELECT 술어**(`id AND store_id`)가 0행이라는
    # 사실이고, 그래서 이 거절은 **저장이 일어나기 전에** 나간다. 400 인 것은 그 에어컨이
    # 이 창구에서 경로가 가리키는 자원이 아니라 "이 존에 붙일 대상" 이라서다.
    ZONE_AIRCON_NOT_IN_STORE = (HTTPStatus.BAD_REQUEST, "해당 매장 소속 에어컨이 아닙니다")
    # 404: 배정 해제 대상이 그 존에 붙어 있지 않다. 위(`…_NOT_IN_STORE`)와 가르는 이유는
    # 사람이 할 다음 행동이 달라서다 — 저쪽은 "다른 매장 것을 골랐다", 이쪽은 "이 존의
    # 에어컨이 아니다". 경로 자원(`/zones/{id}/aircons/{aircon_id}`)이 없는 것이라 404 다.
    # 없는 존·없는 에어컨도 이 코드로 접는다: 어느 쪽이든 "그 존에 그 에어컨이 붙어 있다"는
    # 사실이 없는 것이고, 가르면 조회가 한 번 늘면서 그 조회와 UPDATE 사이에 창이 생긴다
    # (`DetachAirconFromZoneUsecase.execute` 의 NOTE).
    ZONE_AIRCON_NOT_ASSIGNED = (HTTPStatus.NOT_FOUND, "그 존에 배정된 에어컨이 아닙니다")
    # 400: 받은 전환점 하나가 값 규칙을 어겼다 — 요일이 1~7 밖이거나 설정 온도가 안전
    # 범위 밖이다. 피드백 유지 시간이 한도·눈금(`ensure_hold_minutes`) 밖일 때도 이 코드다. 규칙의 정본은 `ZoneSchedule` 엔티티이고(D4 — 값을 넣는 채널이 넷이라
    # DTO 에 두면 규칙이 채널 수만큼 갈린다), 이 코드는 그 엔티티가 낸 `ValueError` 를
    # 채널 어휘로 옮긴 것이다. 422 가 아니라 400 인 것은 그 거절이 **본문 모양**이 아니라
    # 값 규칙에서 나왔기 때문이다 — 모양(타입·필드 유무)은 DTO 가 이미 422 로 걸렀다.
    ZONE_SCHEDULE_INVALID = (HTTPStatus.BAD_REQUEST, "존 시간표 값이 올바르지 않습니다")
    # 400: 편집 종류가 요구하지 않는 칸이 실려 왔다 — `DELETE` 가 `to_*` 나 `setpoint_c` 를,
    # `CREATE` 가 `to_*` 를 실은 경우다. 규칙의 정본은 `ZoneScheduleOp.validate_shape` 하나이고
    # (DTO 에 같은 검사를 두면 모양 규칙이 두 벌이 된다), 이 코드는 그 모델이 낸 pydantic
    # 거절을 라우터가 채널 어휘로 옮긴 것이다 — 안 옮기면 포괄 핸들러를 타고 500 이 나간다.
    # 위 `ZONE_SCHEDULE_INVALID` 와 가르는 축은 **값이냐 모양이냐** 다. 저쪽은 실린 값이
    # 범위 밖인 것이라 고칠 것이 숫자고, 이쪽은 값과 무관하게 그 칸이 올 자리가 아닌 것이라
    # 고칠 것이 보낸 칸이다 — 화면이 할 다음 행동이 갈리므로 한 코드로 겸하지 않는다.
    # 422 가 아니라 400 인 것은 이 규칙이 본문의 타입·필드 유무가 아니라 `op` 값에 따라
    # 갈리기 때문이다. 타입·필드 유무는 DTO 가 이미 422 로 걸렀다.
    ZONE_SCHEDULE_OP_SHAPE_INVALID = (
        HTTPStatus.BAD_REQUEST,
        "편집 종류에 맞지 않는 칸이 실렸습니다",
    )
    # 400: 세우거나 옮기려는 좌표에 전환점이 이미 있다. 저장 PK(`pk_zone_schedules`)가
    # 같은 것을 막지만 그쪽은 `IntegrityError` 로 터져 트랜잭션까지 못 쓰게 만들므로,
    # 저장소가 **존 락 안에서** 먼저 재고(`_taken`) 창구가 이 어휘를 싣는다. 전환점 하나가
    # 존재하지 않는 것을 다투는 것이 아니라 **보낸 편집 자체가 성립하지 않는** 것이라
    # 409 가 아니라 400 이다.
    ZONE_SCHEDULE_DUPLICATE = (HTTPStatus.BAD_REQUEST, "같은 시각에 전환점이 둘 이상입니다")
    # 400: 요일 경계(`00:00`) 전환점을 지우거나 그 좌표 밖으로 옮기려 했다. 존마다 이레의
    # 그 칸이 하나씩 반드시 있다는 것이 시간표의 불변식이고(`ZoneSchedule` 모듈 docstring),
    # 그 칸이 사라지면 *"그 요일이 어떤 상태로 시작하나"* 를 아무도 말하지 못해 5분 틱이
    # 자정 직후마다 끄기를 쏜다. **값 바꾸기는 막지 않는다** — 24시간 영업 매장이 그 칸을
    # 켜기로 돌리는 것이 정상 편집이고, 이 코드가 나가는 것은 좌표를 없애는 편집뿐이다.
    # 위 `ZONE_SCHEDULE_SWITCH_NOT_FOUND` 와 가르는 축은 **없어서 못 하나 있는데 안 되나**
    # 다. 404 가 아니라 400 인 것은 그 전환점이 실재하는데 **보낸 편집 자체가 성립하지 않는**
    # 것이기 때문이다(형제 `ZONE_SCHEDULE_DUPLICATE` 와 같은 등급·같은 근거).
    ZONE_SCHEDULE_DAY_START_UNDELETABLE = (
        HTTPStatus.BAD_REQUEST,
        "요일이 시작하는 00:00 전환점은 지우거나 옮길 수 없습니다",
    )
    # 고치거나 지우려는 전환점이 그 좌표에 없다. `ZONE_NOT_FOUND` 와 가르는 이유는 화면이
    # 할 말이 달라서다 — 존이 없으면 목록으로 돌려보내야 하고, 전환점이 없으면 그 편집만
    # 무효다(다른 칸의 편집은 이미 저장됐을 수 있다).
    ZONE_SCHEDULE_SWITCH_NOT_FOUND = (HTTPStatus.NOT_FOUND, "그 시각의 전환점을 찾을 수 없습니다")
    # 409: 손님이 한 번 더 눌렀으나 그 방향으로는 더 갈 곳이 없다 — 조정 후 값이 안전
    # 범위(18~30) 밖이다(그 사이에 그 구간이 꺼져 조정할 값이 없는 것도 같은 코드다). 판정은
    # `ZoneSchedule` 이 진다(필드 검증, 그 모듈 docstring) — 피드백 접수는 존 락 안에서
    # 대입해 보고, 확장은 저장 전에 그 전환점을 미리 만들어 본다. 어느 쪽이든 **이 코드가
    # 나가는 요청은 시간표도 comfort_feedback 도 안 남긴다** — 앞엣것은 경계가 되감아서,
    # 뒤엣것은 쓰기에 닿기 전이라서.
    # 400 이 아니라 409 인 것은 보낸 값이 잘못된 것이 아니라서다 — 손님은 버튼 하나를
    # 눌렀을 뿐이고, 성립하지 않는 것은 **지금 시간표의 상태**다. 그 상태가 바뀌면(운영자나
    # 사장님이 편집 창구로 값을 올리면) 같은 요청이 그대로 성공한다.
    ZONE_SCHEDULE_LIMIT_REACHED = (HTTPStatus.CONFLICT, "더 이상 조절할 수 없는 온도입니다")
    # 429: 직전에 이 존의 시간표를 조정한 뒤로 아직 덜 기다렸다(`ensure_cooldown_passed`).
    # 남은 초는 `detail` 에 실린다 — 그 숫자의 정본은 도메인이고, 여기 메시지에 베끼면
    # 기다림을 옮기는 날 응답이 옛 값을 말한다. 막는 것이 값이 아니라 **빈도**라 4xx 중
    # 유일하게 이 코드가 맞는 자리다.
    ZONE_SCHEDULE_COOLDOWN = (
        HTTPStatus.TOO_MANY_REQUESTS,
        "방금 조절했습니다. 잠시 뒤에 다시 눌러 주세요",
    )
    # 400: 복귀 예약 시각이 이미 지났다. **같은 순간도 접는다** — 모드 판정이 `<=` 로
    # 경계를 포함하므로(`ZoneModeService.resolve_mode`) `now` 와 같은 시각의 복귀는
    # 세워지는 순간 이미 지난 것이고, 그때 같은 `effective_at` 행이 둘이라 어느 것이
    # 뽑히는지를 도메인이 정하지 않는다. 미래 시각을 계산해 채우는 것은 화면 몫이라
    # (프리셋이 절대 시각을 실어 보낸다) 여기 오는 과거 시각은 값이 성립하지 않는 것이고,
    # 그래서 자원 부재(404)가 아니라 400 이다.
    ZONE_OPERATION_MODE_UNTIL_PAST = (HTTPStatus.BAD_REQUEST, "복귀 예약 시각이 이미 지났습니다")
    # 400: 자동으로 돌리면서 복귀 예약을 함께 걸었다. 복귀는 *"수동을 언제 놓나"* 의 약속이라
    # 자동에는 놓을 것이 없다 — 조용히 버리면 사장님이 고른 시각이 응답에는 사라진 채 200 이
    # 나가고, 그대로 저장하면 `AUTO` 다음에 또 `AUTO` 인 행이 쌓여 이력이 거짓말을 한다.
    ZONE_OPERATION_MODE_UNTIL_NOT_ALLOWED = (
        HTTPStatus.BAD_REQUEST,
        "자동 모드에는 복귀 예약을 걸 수 없습니다",
    )
    # 404: 확장할 대상이 없다 — 그 피드백이 없거나 남의 매장 것이거나, 가리킨 이력 묶음이
    # 없다. 셋을 **한 코드로 겸한다**: 가르면 남의 매장 id 를 넣어 보는 것만으로 실재
    # 여부가 새고(형제 `ZONE_NOT_FOUND` 와 같은 근거), 사장님이 할 다음 행동도 셋 다
    # 같다(다시 눌러 새 피드백을 낸다).
    ZONE_SCHEDULE_EXPAND_NOT_FOUND = (HTTPStatus.NOT_FOUND, "확장할 시간표 변경을 찾을 수 없습니다")
    # 409: 확장할 수 있는 상태가 아니다 — 같은 값이던 다른 구간이 하나도 없거나, 그 묶음이
    # 이미 한 번 확장됐거나, 애초에 피드백이 조정한 묶음이 아니거나(운영자·점주 편집), 그 묶음이
    # **그 존의 마지막이 아니다**(그 뒤로 시간표가 또 바뀌었다). 넷을 한 코드로 겸하는 것은
    # 확장 탭이 배우는 거절이 *"지금은 함께 못 바꾼다"* 한 벌이고, 화면이 할 다음 행동
    # (탭을 접고 시간표를 다시 읽는다)도 네 갈래가 같아서다.
    # 400 이 아닌 것은 보낸 값이 잘못된 것이 아니라서다 — 성립하지 않는 것은 **지금
    # 시간표와 이력의 상태**이고, 그 상태가 바뀌면 같은 요청이 그대로 성공한다
    # (형제 `ZONE_SCHEDULE_LIMIT_REACHED` 와 같은 등급·같은 근거). 다투는 것이 값이 아니라
    # 상태라서 409 이고, 어느 갈래였는지는 `detail` 에 실린다.
    ZONE_SCHEDULE_EXPAND_UNAVAILABLE = (HTTPStatus.CONFLICT, "함께 바꿀 시간대가 없습니다")
    # 400: 추적 목록 커서가 손상·위조됐거나 모양이 안 맞는다. 형제 커서 코드들
    # (`INVALID_MOBILE_RECENT_EVENTS_CURSOR` 등)과 같은 자리이며, 채널이 아니라 도메인
    # 카탈로그에 있는 것은 이 커서가 존 이력 조회의 것이기 때문이다(R4).
    INVALID_ZONE_SCHEDULE_CHANGES_CURSOR = (
        HTTPStatus.BAD_REQUEST,
        "유효하지 않은 시간표 변경 이력 커서입니다",
    )
