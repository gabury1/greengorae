"""application · Result — 에어컨 한 대의 **상세**가 응용을 떠나 채널로 나가는 모양."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.enums.aircon_status import AirconStatus


class AirconDetailResult(BaseModel):
    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    """에어컨 한 대의 쓰기 응답(등록·수정).

    이름의 `Detail` 은 짝이 되는 `StoreAirconSummaryResult`(매장 상세에 딸려 나가는 요약)와
    가르는 말이다 — 둘 다 에어컨을 싣지만 **무엇 하나를 답하는지가 다르고 변경 이유도
    다르다**(이쪽은 에어컨 API 계약이 바뀔 때, 저쪽은 매장 상세 화면이 바뀔 때).
    한때 둘 다 `AirconResult` 였다.

    **엔티티를 그대로 내보내지 않는다.** 전에는 유즈케이스가 `Aircon` 을 돌려주고 라우터가
    `AirconResponse.model_validate(result.model_dump())` 로 옮겨 담았다. 그 모양은 도메인에
    필드가 하나 늘 때 `model_dump()` 가 통째로 넘어가는 자리라, 경계가 어댑터의 조립 한 줄에
    의존한다(Entity 부품 §6 — *"어딘가에서 이 부품을 그대로 응답에 실으면 필드 이름이 외부
    계약이 된다"*).

    **응답 DTO 를 걷고 이 타입이 그 자리를 진다.** `AirconResponse` 와 필드가 같지만
    변경 이유가 다르다 — 저쪽은 어댑터 층이라 응용이 자기 출력을 소유하지 못했다
    (member 쪽이 2026-08-04 에 같은 이유로 응답 DTO 넷을 걷었다).

    ⚠️ **필드 이름이 외부 계약이다.** 대시보드가 이 모양을 그대로 읽는다
    (`mapAirconList` 등). wire 스냅샷 `dashboard_create_aircon`·`dashboard_update_aircon`
    이 바이트로 박제하고 있다.
    """

    id: UUID  # 에어컨 uuid7
    store_id: UUID  # 소속 매장
    name: str  # 매장 안에서 유일하다(`uq_aircons_store_id_name`)
    brand: str  # 제조사 표기. 화면 라벨용이고 판정에 안 쓰인다
    protocol: str  # IR 프로토콜 이름. **목록 밖 값도 담긴다** — 저장된 값을 그대로 되살린다
    model: str | None = None  # 모델명. 미입력이면 None
    rated_kw: Decimal | None = None  # 정격출력(kW). 부동소수 오차를 피해 Decimal 로 계약한다
    install_location: str | None = None  # 설치 위치 메모. 미입력이면 None
    status: AirconStatus  # 가동 대상인가(`ACTIVE`)를 가르는 값
    created_at: datetime  # 등록 시각
    updated_at: datetime  # 마지막 수정 시각

    @classmethod
    def of(cls, aircon: Aircon) -> "AirconDetailResult":
        """엔티티에서 화면 모양으로 옮긴다 — **필요한 것만 골라서**.

        조립을 결과 타입 자신이 갖는다. 등록·수정 두 경로가 각자 필드를 나열하면
        하나 늘 때 한 곳만 고치는 사고가 난다.
        """
        return cls(
            id=aircon.id,
            store_id=aircon.store_id,
            name=aircon.name,
            brand=aircon.brand,
            protocol=aircon.protocol,
            model=aircon.model,
            rated_kw=aircon.rated_kw,
            install_location=aircon.install_location,
            status=aircon.status,
            created_at=aircon.created_at,
            updated_at=aircon.updated_at,
        )
