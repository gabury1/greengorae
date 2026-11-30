"""application · Result — DB 준비 확인이 채널로 나가는 모양."""

from typing import Literal

from pydantic import BaseModel


class DatabaseReadinessResult(BaseModel):
    """DB 에 닿았다. 닿지 못하면 이 모양 대신 503 이 나간다."""

    database: Literal["ok"] = "ok"
