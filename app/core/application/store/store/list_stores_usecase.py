"""application · Usecase — 대시보드 매장 목록 한 페이지를 답한다.

조회 투영을 `StoreListResult` 로 옮겨 담기만 한다. 판정도 쓰기도 없다.

- 밟는 순서: `StoreQueries.list_store_summaries` 조회 → Result 조립
- 규칙을 맡기는 도메인 서비스: 없다
- 트랜잭션 경계: 열지 않는다(읽기 한 번)
- NOTE 부재를 에러로 올리지 않는다. 매장이 하나도 없으면 빈 목록이 정상 응답이다 —
  "없음"이 실패인 단건 조회와 다르다.
"""

from typing import Optional

from pydantic import BaseModel

from app.core.ports.contracts.dashboard import StoreSummaryView
from app.core.ports.queries.store_queries import StoreQueries


class StoreSummaryMetricResult(BaseModel):
    """`StoreSummaryResult.latest_metric` — 대표 센서의 마지막 리딩에서 옮긴다.

    짝은 상세 쪽의 `StoreDetailMetricResult`(`get_store_detail_usecase`)다 — 그쪽 docstring 에
    왜 안 합치는지가 있다.
    """

    temperature_c: Optional[float] = None  # 섭씨. 센서가 아직 한 번도 보고하지 않았으면 없다.
    humidity_percent: Optional[float] = None  # 0~100. 습도를 안 재는 노드만 붙었으면 없다.
    measured_at: Optional[str] = None  # ISO-8601 문자열. 측정값이 없으면 함께 없다.


class DeviceSummaryResult(BaseModel):
    """`StoreSummaryResult.devices` — 허브·노드의 온라인/전체 집계를 옮긴다."""

    online_hub_count: int
    total_hub_count: int
    online_node_count: int
    total_node_count: int


class StoreSummaryResult(BaseModel):
    """`StoreListResult.items` 의 한 줄 — 상세와 달리 기기·명령을 집계로 싣는다."""

    id: str
    name: str
    region: str
    status: str  # `ONBOARDING` · `ACTIVE` · `INACTIVE` · `ARCHIVED`.
    latest_metric: Optional[StoreSummaryMetricResult] = None  # 대표 센서의 마지막 측정값. 없으면 없다.
    devices: DeviceSummaryResult
    today_command_count: int  # 오늘(KST) 이 매장에 발행된 제어 명령 수.
    alert_count: int  # 지금 열려 있는 경고 수.

    @classmethod
    def of(cls, view: StoreSummaryView) -> "StoreSummaryResult":
        """조회 투영 → 결과."""
        return cls(
            id=view.id,
            name=view.name,
            region=view.region,
            status=view.status,
            latest_metric=(
                StoreSummaryMetricResult(
                    temperature_c=view.latest_metric.temperature_c,
                    humidity_percent=view.latest_metric.humidity_percent,
                    measured_at=view.latest_metric.measured_at,
                )
                if view.latest_metric is not None
                else None
            ),
            devices=DeviceSummaryResult(
                online_hub_count=view.devices.online_hub_count,
                total_hub_count=view.devices.total_hub_count,
                online_node_count=view.devices.online_node_count,
                total_node_count=view.devices.total_node_count,
            ),
            today_command_count=view.today_command_count,
            alert_count=view.alert_count,
        )


class StoreListResult(BaseModel):
    """application · Result — 대시보드 매장 목록 화면의 응답 본문.

    `ListStoresUsecase` 의 반환이며 그대로 응답 본문이 된다. 짝은 단건을 답하는
    `StoreDetailResult` 다 — 같은 매장이라도 목록으로 보나 하나로 보나에 따라 실리는
    것이 다르다(여기는 기기·명령 집계, 저기는 기기 목록과 소유자).
    """

    items: list[StoreSummaryResult]


class ListStoresUsecase:
    """대시보드 매장 목록 조회 투영을 응답 본문 모양으로 옮긴다."""

    def __init__(self, store_queries: StoreQueries):
        self.store_queries = store_queries

    def execute(self) -> StoreListResult:
        """대시보드 매장 목록을 응답 본문 모양으로 만든다.

        1. `StoreQueries.list_store_summaries` 로 요약 목록을 읽는다.
        2. `StoreListResult` 로 옮겨 담는다 — 투영을 그대로 흘리지 않는다.

        Returns:
            매장 요약 목록. 매장이 없으면 `items` 가 빈 리스트다(에러가 아니다).
        """
        return StoreListResult(
            items=[StoreSummaryResult.of(view) for view in self.store_queries.list_store_summaries()]
        )
