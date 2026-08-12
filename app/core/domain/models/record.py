"""도메인 데이터 모델 정의.

목적: 그린고래 에어컨 제어 서버가 다루는 핵심 레코드의 형태를 고정한다.
핵심 책임:
  - CommandLog: 허브로 내려보내는 제어 명령의 발행/응답 이력(상태 머신용).
2026-08-03 에 `SensorReportRecord` 가 사라졌다 — 그것을 돌려주던 유일한 슬롯
  (`TelemetryRepository.get_reports`)에 소비자가 없어 함께 걷었다(백로그 I).
주요 협력자: 이 모델은 아무도 호출하지 않고, 어댑터(DB/MQTT)와 유스케이스가 이 형태로
  데이터를 주고받는 '계약 데이터'로만 소비된다. 자신은 어떤 포트/외부도 참조하지 않는다.
"""

from pydantic import BaseModel
from typing import Optional


class CommandLog(BaseModel):
    # id/created_at/acked_at 이 Optional인 이유: DB 저장(id 채번) 전·ACK 수신 전에도
    # 동일 모델로 명령을 표현하기 위함 — 생명주기 초기 상태를 같은 타입으로 담는다.
    id: Optional[int] = None
    cmd_id: int
    hub_id: str
    target: str
    type: str
    payload: str = ""
    status: str = "pending"  # 명령 상태 머신의 시작값: pending→(전송/ack)로 전이
    created_at: Optional[str] = None
    acked_at: Optional[str] = None
