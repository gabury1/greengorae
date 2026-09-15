"""common · Exception — 모바일(앱) 채널 전용 실패의 에러코드 카탈로그.

모바일 엔드포인트가 자기 입력 계약으로 거절하는 실패(온도범위·영업시간·커서)와 미구현
스텁, 설정 부재를 (HTTPStatus, 한국어 메시지) 쌍으로 모은다. HTTP 로의 실제 번역은
인바운드 어댑터의 예외 핸들러 몫이다.

- **채널 이름이 붙은 어휘다.** 도메인·저장소가 이 카탈로그를 던지면 안쪽이 바깥 채널을
  아는 셈이 된다 — 같은 업무를 대시보드도 하면 그 실패는 도메인 카탈로그로 간다.
- NOTE **멤버 이름이 곧 응답 `code` 값이다** — `error_handler.py` 가 enum 멤버 이름을 그대로
  싣는다. 개명은 API 계약 변경이다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MobileErrorCode(BaseErrorCode):
    # 이하 400군: 클라이언트 입력 계약 위반(허용값 밖의 타입/범위/시간/커서) → 요청 자체가 잘못됨.
    INVALID_MOBILE_TEMPERATURE_RANGE = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 목표 온도 범위입니다")
    INVALID_MOBILE_BUSINESS_HOURS = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 영업시간입니다")
    INVALID_MOBILE_RECENT_EVENTS_CURSOR = (
        HTTPStatus.BAD_REQUEST,
        "유효하지 않은 모바일 최근 이벤트 커서입니다",
    )
    # 400: 통계 탭이 보낸 조회 창의 끝이 시작보다 앞이거나 같다. 창이 뒤집힌 것이라
    # 표본을 0개로 접어 200 을 내지 않는다 — 빈 그래프는 "그 기간에 잰 값이 없다" 와
    # 글자 하나까지 같은 응답이라, 화면이 자기 요청이 뒤집혔다는 사실을 못 배운다.
    MOBILE_READING_WINDOW_INVALID = (HTTPStatus.BAD_REQUEST, "조회 기간의 끝이 시작보다 뒤여야 합니다")
    # 400: 창을 해상도로 나눈 표본 수가 상한을 넘었다. **상한을 서버가 드는 자리다** —
    # 화면은 하루에서 한 달까지 연속으로 줌하므로 막지 않으면 한 달을 30분 해상도로 물어
    # 표본 천 몇백 개가 한 응답에 실린다. 아래 `…_WINDOW_INVALID` 와 가르는 축은 사람이 할
    # 다음 행동이다 — 저쪽은 시작과 끝을 바꿔 보내야 하고, 이쪽은 기간을 좁히거나 해상도를
    # 낮춰야 한다. 상한 숫자는 메시지에 안 적는다: 정본은 창구이고, 여기 베끼면 옮기는 날
    # 응답이 옛 값을 말한다.
    MOBILE_READING_WINDOW_TOO_WIDE = (
        HTTPStatus.BAD_REQUEST,
        "조회 기간이 너무 넓습니다. 기간을 좁히거나 해상도를 낮춰 주세요",
    )
    # 400: 설정 이력(계단 오버레이) 창이 상한보다 넓다. 바로 위 실측 코드와 **갈라 둔 축은
    # 같다 — 사람이 할 다음 행동**이다: 저쪽은 해상도를 낮추는 길이 남아 있고 이쪽은 계단에
    # 해상도가 없어 기간을 좁히는 길뿐이다. 창이 뒤집힌 경우는 다음 행동이 글자 하나까지
    # 같아서(`시작과 끝을 바꿔 보낸다`) 실측과 `…_READING_WINDOW_INVALID` 를 함께 쓴다.
    # 상한 숫자는 메시지에 안 적는다 — 정본은 창구다(위 항목과 같은 자리).
    MOBILE_SETPOINT_HISTORY_WINDOW_TOO_WIDE = (
        HTTPStatus.BAD_REQUEST,
        "설정 이력 조회 기간이 너무 넓습니다. 기간을 좁혀 주세요",
    )
    # 404: 요청은 유효하나 대상 리소스(모바일 설정)가 부재 — 입력 오류(400)와 구분되는 상태.
    MOBILE_SETTINGS_NOT_FOUND = (HTTPStatus.NOT_FOUND, "모바일 설정을 찾을 수 없습니다")
