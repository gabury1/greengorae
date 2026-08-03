"""ports/contracts · View — 제어 화면이 읽는 조회 투영.

경계: `저장소 → 응용`. 두 엔티티에서 한 필드씩 뽑아 붙이므로 `Aircon` 리스트로도
`SensorReading` 리스트로도 답할 수 없는 모양이다.
"""

from datetime import datetime

from pydantic import BaseModel


class ZoneTemperatureView(BaseModel):
    """존(에어컨) 하나의 최신 센서 온도.

    NOTICE **신선도를 판정하지 않는다.** 언제 잰 값인지(`measured_at`)를 실어 나를 뿐이고,
    그 값이 아직 쓸 만한지는 응용층이 정한다 — 임계(`SensorReading.STALE_AFTER`)가 업무
    판단이라 저장소가 쥘 것이 아니다. 그래서 이 투영은 **묵은 값도 실어 온다.**
    """

    aircon_name: str
    temperature_c: float
    # 잰 시각. 조회가 에어컨당 가장 최근 한 건을 고르므로 존마다 다르다.
    measured_at: datetime
