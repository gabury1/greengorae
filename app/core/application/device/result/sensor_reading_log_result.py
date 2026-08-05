"""application · Result — 센서 측정 로그 한 줄이 응용을 떠나 채널로 나가는 모양."""

from pydantic import BaseModel, ConfigDict

from app.core.ports.contracts.dashboard import SensorReadingLogView


class SensorReadingLogResult(BaseModel):
    """대시보드 센서 측정 로그의 한 줄.

    포트 뷰(`SensorReadingLogView`)와 필드가 같지만 변경 이유가 다르다 — 저쪽은 조회가
    무엇을 읽어 오는지, 이쪽은 화면에 무엇이 나가는지다. 둘이 갈리는 날 이 타입이
    그 차이를 흡수한다.
    """

    model_config = ConfigDict(frozen=True)

    id: str
    node_id: str
    temperature_c: float
    humidity_percent: float | None = None
    measured_at: str
    extra: dict | None = None

    @classmethod
    def of(cls, view: SensorReadingLogView) -> "SensorReadingLogResult":
        """조회 뷰에서 화면 모양으로 옮긴다."""
        return cls(
            id=view.id,
            node_id=view.node_id,
            temperature_c=view.temperature_c,
            humidity_percent=view.humidity_percent,
            measured_at=view.measured_at,
            extra=view.extra,
        )


class SensorReadingLogsPageResult(BaseModel):
    """센서 측정 로그 한 페이지.

    `next_cursor` 규약은 `CommandLogsPageResult` 와 같다 — 없으면 마지막 페이지다.
    """

    model_config = ConfigDict(frozen=True)

    items: list[SensorReadingLogResult]
    next_cursor: str | None = None
