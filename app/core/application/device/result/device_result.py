"""application · Result — 기기 대장 한 줄이 응용을 떠나 채널로 나가는 모양."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType


class DeviceResult(BaseModel):
    """대장 한 줄 — 물건 자신의 값과 **그 물건이 지금 어느 매장에 나가 있나**.

    등록 응답과 목록 항목이 같은 이 모양을 쓴다. 둘을 가르지 않은 것은 답하는 것이 같아서다
    — 둘 다 *"이 물건은 무엇이고 어디 있나"* 이고, 갈라 두면 등록 직후 화면과 목록 화면이
    같은 물건을 다른 모양으로 받는다.

    필드 이름이 외부 계약이다 — 대시보드가 이 모양을 그대로 읽고 wire 스냅샷 둘이 바이트로
    박제한다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    mac_address: str  # 자연키. canonical 표기(`AA:BB:CC:DD:EE:FF`)임이 값객체로 보장된다
    device_type: DeviceType  # HUB | SENSOR_NODE | IR_NODE. 조립한 사람이 정한 값이다
    serial_no: Optional[str] = None  # 제조 일련번호. 미기재면 None — 지금 값이 있는 행이 0이다
    model: Optional[str] = None  # 제조사 모델명. 미입력이면 None
    # 사람이 손으로 적는 값이다 — 기기 보고로 안 채워진다. 펌웨어에 버전 체계가 아직 없어
    # 지금은 전 행이 None 인 것이 정상이다.
    firmware_version: Optional[str] = None
    note: Optional[str] = None  # 보관 위치·회수 사유 같은 짧은 메모. 미입력이면 None
    retired_at: Optional[datetime] = None  # 폐기 시각. **None 이면 보유 중**이다
    created_at: datetime  # 대장에 올린 시각
    updated_at: datetime  # 마지막 수정 시각. 폐기도 이 값을 민다
    # 그 물건이 나가 있는 매장. **둘은 항상 함께 비고 함께 찬다.** 비는 경우가 둘이다 —
    # 배치 줄이 없거나(창고), 배치 줄은 있는데 그 허브가 아직 어느 매장에도 안 붙었거나.
    # 배치 여부를 `bool` 한 칸으로 접지 않는 근거는 설계 결정 D9 다: *"배치돼 있다"* 만으로는
    # *"어디 있나"* 에 답이 안 된다.
    store_id: Optional[UUID] = None
    store_name: Optional[str] = None

    @classmethod
    def of(
        cls,
        device: Device,
        *,
        store_id: Optional[UUID] = None,
        store_name: Optional[str] = None,
    ) -> "DeviceResult":
        """엔티티에서 화면 모양으로 옮긴다 — 필요한 것만 골라서.

        조립을 결과 타입 자신이 갖는다. 등록·목록이 각자 필드를 나열하면 필드가 하나 늘 때
        한 곳만 고치는 사고가 난다.

        **매장 둘은 기본이 `None` 이다.** 등록 직후의 물건은 배치 줄이 없어 언제나 창고에
        있고(배치는 `announce` 가 만든다), 그래서 등록 경로는 이 둘을 넘기지 않는다.
        목록 경로만 조회 투영이 조인으로 알아낸 값을 실어 준다.
        """
        return cls(
            # 값객체를 그대로 내보내면 `{"value": "..."}` 로 한 겹 싸여 나간다 — 밖이 보는
            # 것은 MAC 문자열이므로 여기서 푼다.
            mac_address=device.mac_address.value,
            device_type=device.device_type,
            serial_no=device.serial_no,
            model=device.model,
            firmware_version=device.firmware_version,
            note=device.note,
            retired_at=device.retired_at,
            created_at=device.created_at,
            updated_at=device.updated_at,
            store_id=store_id,
            store_name=store_name,
        )
