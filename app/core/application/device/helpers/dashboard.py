"""device 계열 대시보드 usecase 공용 — 매장 존재 가드 헬퍼."""

from app.common.error import AppException, DashboardErrorCode


def require_store(result):
    """저장소 조회 결과가 '매장 없음' 신호(None)면 도메인 에러로 승격, 아니면 그대로 반환.

    대시보드 로그 조회 저장소는 빈 결과를 빈 리스트([])로, '매장 자체가 없음'을
    None으로 구분해 돌려준다. None만 404성 DASHBOARD_STORE_NOT_FOUND로 번역하고
    []는 정상 통과시킨다(get_commands_logs·get_sensor_reading_logs 공유 가드).
    """
    if result is None:
        raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)
    return result
