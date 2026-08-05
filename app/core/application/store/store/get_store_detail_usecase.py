"""application · Usecase — 대시보드 매장 상세 한 건을 조회해 응답 본문으로 낸다.

조회 투영에서 필요한 것만 골라 `StoreDetailResult` 로 옮겨 담는다.

- 밟는 순서: `StoreQueries.get_store_detail` 조회 → 부재 승격 → Result 조립
- 규칙을 맡기는 도메인 서비스: 없다(판정이 부재 승격 하나뿐이다)
- 트랜잭션 경계: 열지 않는다(읽기 한 번)
- NOTE 조회 포트가 `str` 계약이라 라우터가 경계에서 `str(UUID)` 로 접어 넘긴다.
  여기서 다시 변환하지 않는다.
"""

from typing import Optional

from pydantic import BaseModel

from app.common.error import AppException, StoreErrorCode
from app.core.ports.contracts.dashboard import StoreDetailView
from app.core.ports.queries.store_queries import StoreQueries


class StoreOwnerResult(BaseModel):
    """`StoreDetailResult.owner` — 소유자 멤버십에서 연락처만 옮긴다.

    소유자 멤버십(`store_role == "owner"`)에서
    연락처만 골라 담는다 — 멤버십 상태·권한은 담지 않는다.
    """

    member_id: str
    name: str
    email: Optional[str] = None  # 가입 경로에 따라 없을 수 있다(소셜 로그인이 이메일을 안 주는 경우).
    phone: Optional[str] = None  # 회원이 전화번호를 등록하지 않았으면 없다.


class StoreDetailMetricResult(BaseModel):
    """`StoreDetailResult.latest_metric` — 대표 센서의 마지막 리딩에서 옮긴다.

    짝은 목록 쪽의 `StoreSummaryMetricResult`(`list_stores_usecase`)다. **오늘 필드가 같지만
    합치지 않는다** — 변경 이유가 갈린다(목록 화면이 바뀔 때 vs 상세 화면이 바뀔 때). 전에는
    둘 다 `MetricResult` 라 한 파일에서 둘이 필요해지는 순간 `as` 로 바꿔 불러야 했다
    (`AirconResult` 둘을 가른 `8ffaa5f` 와 같은 자리).
    """

    # 섭씨. 센서가 아직 한 번도 보고하지 않았으면 없다(신규 매장·센서 미연결).
    temperature_c: Optional[float] = None
    humidity_percent: Optional[float] = None  # 0~100. 습도를 안 재는 노드만 붙은 매장이면 없다.
    measured_at: Optional[str] = None  # ISO-8601 문자열. 측정값이 없으면 함께 없다.


class StoreAirconSummaryResult(BaseModel):
    """`StoreDetailResult.aircons` 의 한 줄 — 기기 식별·표시에 필요한 것만 옮긴다.

    이름에 `StoreAircon…Summary` 를 쓰는 이유: 에어컨 자체의 상세 응답
    (`device/result/AirconDetailResult`)과 **다른 것**이다. 저쪽은 등록·수정이 돌려주는
    전체 모양이고 이쪽은 매장 화면에 딸려 나가는 요약이라, 변경 이유가 갈린다.
    한때 둘 다 `StoreAirconSummaryResult` 라 이름만으로는 구별이 안 됐다.

    기기 식별·표시에 필요한 것만 담는다 —
    제어 상태·명령 이력은 이 응답의 관심이 아니다.
    """

    id: str
    name: str
    brand: str
    protocol: str  # 이 에어컨이 알아듣는 IR 프로토콜 식별자.
    status: str  # `ACTIVE` · `INACTIVE` · `SUBMITTED`.
    model: Optional[str] = None  # 모델명을 등록하지 않고 설치한 기기는 없다.
    install_location: Optional[str] = None  # 설치 위치 메모. 등록하지 않았으면 없다.


class HubResult(BaseModel):
    """`StoreDetailResult.hubs` 의 한 줄."""

    id: str
    name: str
    status: str  # `ONLINE` · `OFFLINE` · `SUBMITTED`.
    firmware_version: str
    last_seen_at: Optional[str] = None  # ISO-8601 문자열. 한 번도 접속한 적 없는 허브면 없다.


class NodeResult(BaseModel):
    """`StoreDetailResult.nodes` 의 한 줄.

    어느 허브 밑에 있고 어느 에어컨을 맡는지가
    함께 나가야 화면이 트리를 그릴 수 있어 두 소속 id 를 담는다.
    """

    id: str
    aircon_id: str
    hub_id: str
    name: Optional[str] = None  # 이름을 붙이지 않은 노드는 없다.
    node_type: str  # `SENSOR_NODE` · `IR_NODE`.
    status: str  # `ONLINE` · `OFFLINE` · `SUBMITTED`.
    firmware_version: str
    last_seen_at: Optional[str] = None  # ISO-8601 문자열. 한 번도 접속한 적 없는 노드면 없다.


class PolicySummaryResult(BaseModel):
    """`StoreDetailResult.control_policy` — 매장 기본 정책 한 건을 요약한다.

    매장 기본 정책(에어컨 지정 없는 활성 정책)
    한 건을 요약한다 — 스케줄·쾌적도 파라미터는 담지 않는다.
    """

    id: str
    mode: str  # `AUTO` · `MANUAL` · `PAUSED`.
    status: str  # `ACTIVE` · `INACTIVE`.
    min_target_temp: float  # 섭씨 하한.
    max_target_temp: float  # 섭씨 상한.
    default_target_temp: float  # 섭씨. 판단 근거가 없을 때 물러설 기본 목표.


class StoreDetailResult(BaseModel):
    """application · Result — 대시보드 매장 상세 화면의 응답 본문.

    `GetStoreDetailUsecase` 의 반환이며 그대로 응답 본문이 된다. 조회 투영
    `StoreDetailView` 에서 필요한 필드만 골라 옮겨 담는다 — 투영을 통째로 품지 않는다.
    """

    id: str
    name: str
    address: str
    region: str
    store_type: str  # `CAFE` · `RESTAURANT` 등 업종 어휘.
    status: str  # `ONBOARDING` · `ACTIVE` · `INACTIVE` · `ARCHIVED`.
    owner: Optional[StoreOwnerResult] = None  # 소유자. 소유자 멤버십이 아직 없는 매장(초대 발급 전)이면 없다.
    # 대표 센서의 마지막 측정값. 센서가 한 번도 보고하지 않았으면 없다.
    latest_metric: Optional[StoreDetailMetricResult] = None
    aircons: list[StoreAirconSummaryResult] = []
    hubs: list[HubResult] = []
    nodes: list[NodeResult] = []
    control_policy: Optional[PolicySummaryResult] = None  # 매장 기본 정책. 활성 기본 정책이 없으면 없다.


class GetStoreDetailUsecase:
    def __init__(self, store_queries: StoreQueries):
        self.store_queries = store_queries

    def execute(self, *, store_id: str) -> StoreDetailResult:
        """대시보드 매장 상세 한 건을 응답 본문 모양으로 만든다.

        1. `StoreQueries.get_store_detail` 로 매장 상세 투영을 읽는다.
        2. 없으면 도메인 에러로 승격한다 — 상위(inbound 어댑터)가 404 로 일관되게 매핑한다.
        3. 투영에서 필요한 필드만 골라 `StoreDetailResult` 로 옮겨 담는다.

        Args:
            store_id: 조회할 매장. 라우터가 `UUID` 로 걸러 `str` 로 접어 넘긴다.
        Returns:
            매장 상세.
        Raises:
            AppException: 매장이 없으면 `StoreErrorCode.STORE_NOT_FOUND`.
        """
        detail = self.store_queries.get_store_detail(store_id)
        if detail is None:
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        return self._to_result(detail)

    @staticmethod
    def _to_result(detail: StoreDetailView) -> StoreDetailResult:
        """투영을 결과로 옮긴다 — `execute` 가 순서만 보이게 조립을 갈라 뒀다."""
        # TODO(공동소유): 투영은 `owners`(복수)도 들고 있으나 응답에는 `owner` 하나만
        # 싣는다. 어댑터가 `owner = owners[0] if owners else None` 으로 채우므로,
        # 소유자가 둘 이상인 매장은 **두 번째부터가 이 응답에서 사라진다**.
        # 공동소유를 화면에 세우기로 하면 `owners: list[StoreOwnerResult]` 를 여기에
        # 되살린다 — 필드 추가라 기존 소비자는 깨지지 않는다.
        return StoreDetailResult(
            id=detail.id,
            name=detail.name,
            address=detail.address,
            region=detail.region,
            store_type=detail.store_type,
            status=detail.status,
            owner=(
                StoreOwnerResult(
                    member_id=detail.owner.member_id,
                    name=detail.owner.name,
                    email=detail.owner.email,
                    phone=detail.owner.phone,
                )
                if detail.owner is not None
                else None
            ),
            latest_metric=(
                StoreDetailMetricResult(
                    temperature_c=detail.latest_metric.temperature_c,
                    humidity_percent=detail.latest_metric.humidity_percent,
                    measured_at=detail.latest_metric.measured_at,
                )
                if detail.latest_metric is not None
                else None
            ),
            aircons=[
                StoreAirconSummaryResult(
                    id=aircon.id,
                    name=aircon.name,
                    brand=aircon.brand,
                    protocol=aircon.protocol,
                    status=aircon.status,
                    model=aircon.model,
                    install_location=aircon.install_location,
                )
                for aircon in detail.aircons
            ],
            hubs=[
                HubResult(
                    id=hub.id,
                    name=hub.name,
                    status=hub.status,
                    firmware_version=hub.firmware_version,
                    last_seen_at=hub.last_seen_at,
                )
                for hub in detail.hubs
            ],
            nodes=[
                NodeResult(
                    id=node.id,
                    aircon_id=node.aircon_id,
                    hub_id=node.hub_id,
                    name=node.name,
                    node_type=node.node_type,
                    status=node.status,
                    firmware_version=node.firmware_version,
                    last_seen_at=node.last_seen_at,
                )
                for node in detail.nodes
            ],
            control_policy=(
                PolicySummaryResult(
                    id=detail.control_policy.id,
                    mode=detail.control_policy.mode,
                    status=detail.control_policy.status,
                    min_target_temp=detail.control_policy.min_target_temp,
                    max_target_temp=detail.control_policy.max_target_temp,
                    default_target_temp=detail.control_policy.default_target_temp,
                )
                if detail.control_policy is not None
                else None
            ),
        )
