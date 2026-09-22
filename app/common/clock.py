"""시각 유틸 (크로스커팅) — 앱 시계의 단일 진입점이자 clock 주입 규약의 정본."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

# `Clock = Callable[[], datetime]` 별칭을 여기 두지 않는다. 이미 여러 usecase 가 그
# 타입을 손으로 적고 있어, 별칭을 세우면 점유자 없는 이름이 하나 늘 뿐이고 통일하려면
# 그 파일들을 모두 함께 고쳐야 한다.

KST = ZoneInfo("Asia/Seoul")


def utc_now() -> datetime:
    """현재 UTC 시각을 돌려준다 — 앱 시계의 단일 진입점.

    Returns:
        tzinfo 가 UTC 로 붙은 aware datetime. naive 값은 돌려주지 않는다.
    """
    return datetime.now(UTC)


def to_kst(now: datetime) -> datetime:
    """UTC(또는 다른 tz) 시각을 매장 벽시계(KST, `Asia/Seoul`)로 접는다.

    **naive datetime은 받지 않는다** — 어느 시간대의 시각인지 모호해 KST 로 접는
    기준이 불명확해진다(어느 오프셋을 더할지 추정할 수밖에 없다). 조기 실패시킨다.

    Args:
        now: tz-aware datetime. 보통 `utc_now()` 의 결과.
    Returns:
        같은 순간을 가리키는 KST(`UTC+9`) datetime.
    Raises:
        ValueError: `now` 가 naive 면(`tzinfo` 가 `None`).
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (naive datetime 금지)")
    return now.astimezone(KST)
