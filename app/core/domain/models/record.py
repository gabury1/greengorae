"""도메인 데이터 모델 정의."""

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
