"""ports · View — 제어 화면이 읽는 조회 투영.

경계: `저장소 → 응용`. 두 엔티티에서 한 필드씩 뽑아 붙이므로 `Aircon` 리스트로도
`SensorReading` 리스트로도 답할 수 없는 모양이다.

  AirconTemperatureView    에어컨별 최신 온도 — 제어 화면이 읽는다
  ManualControlTargetView  수동제어 한 건을 쏘는 데 필요한 식별자 묶음
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class AirconTemperatureView(BaseModel):
    """에어컨 하나의 최신 센서 온도.

    NOTE **신선도를 판정하지 않는다.** 언제 잰 값인지(`measured_at`)를 실어 나를 뿐이고,
    그 값이 아직 쓸 만한지는 응용층이 정한다 — 임계(`SensorReading.STALE_AFTER`)가 업무
    판단이라 저장소가 쥘 것이 아니다. 그래서 이 투영은 **묵은 값도 실어 온다.**
    """

    aircon_name: str
    temperature_c: float
    # 잰 시각. 조회가 에어컨당 가장 최근 한 건을 고르므로 에어컨마다 다르다.
    measured_at: datetime


class ManualControlTargetView(BaseModel):
    """에어컨 하나로 명령을 보내는 경로 — **쏠 수 있는지는 판정하지 않는다.**

    NOTE 상태 필드를 실어 나르되 그 값이 쓸 만한지는 안 본다. "어느 상태면 보낼 수 있나"는
    업무 판단이라 응용층이 진다.

    노드가 여럿이면 조회가 하나를 고른다(ONLINE 우선 → 오래된 것). 그건 행 선택이라 SQL 몫이다.
    """

    # 수동제어 1건을 실제로 쏘려면 4종 식별자가 다 필요하다: DB 기록용 UUID 2개 +
    # 물리 라우팅용 MAC 2개. UUID와 MAC을 섞지 말 것 — 용도가 다르다.
    aircon_id: str
    aircon_status: str  # ACTIVE 가 아니면 철거·교체된 에어컨이다
    # 아래 넷은 **IR 노드가 아직 안 붙었으면 전부 None** 이다. 노드 없이 에어컨만 등록된
    # 상태가 실재한다(2026-08-03 실측: 본죽&비빔밥 안양성원점 두 대).
    ir_node_id: Optional[str] = None  # FK용 UUID (device_commands 기록)
    ir_node_status: Optional[str] = None
    ir_node_mac: Optional[str] = None  # BLE target용 — 허브가 MAC으로 노드를 찾는다
    hub_id: Optional[str] = None  # FK용 UUID (device_commands 기록)
    hub_status: Optional[str] = None
    hub_mac: Optional[str] = None  # MQTT topic용 — 허브는 자기 MAC 토픽을 구독한다
