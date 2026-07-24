"""사람이 건 제어 오버라이드 값객체 — ControlOverride.

핵심 책임: 스스로의 불변식을 pydantic model_validator로 강제한다 —
타임존 필수, setpoint 오버라이드의 목표온도 필수.
`ControlOverride`는 별도 `control_overrides` 테이블이고 `kind`·`status`에
CHECK가 실재한다(`ck_control_overrides_kind`·`_status`). 그쪽은 2겹이다.
⚠️ 단 `starts_at`/`ends_at`의 **타임존 필수는 DB가 안 막는다** — 그 규칙만은
여기가 유일한 겹이다.

주요 협력자: 이 모델을 조합해 "지금 시점의 목표온도"를 계산하는 도메인 서비스나
이를 로드/저장하는 아웃바운드 어댑터가 바깥에서 이 파일을 import한다(역방향 아님).
이 파일 자신은 아무 포트/어댑터도 알지 못한다.
"""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, model_validator


class ControlOverride(BaseModel):
    id: str
    store_id: str
    kind: Literal["off", "on", "setpoint"]
    payload: dict[str, Any] | None = None
    effective_from: datetime
    effective_until: datetime | None = None
    status: Literal["scheduled", "active", "done", "cancelled"]

    @model_validator(mode="after")
    def validate_override(self) -> "ControlOverride":
        # 타임존 필수: naive datetime을 허용하면 "언제부터 유효한가"가 서버 로컬시간
        # 가정에 따라 흔들려 제어 오발동으로 이어짐. aware만 도메인에 들인다.
        if self.effective_from.tzinfo is None:
            raise ValueError("effective_from must be timezone-aware (naive datetime 금지)")
        if self.effective_until is not None and self.effective_until.tzinfo is None:
            raise ValueError("effective_until must be timezone-aware (naive datetime 금지)")
        # setpoint 오버라이드는 목표온도가 있어야 실행 가능 → payload.target_temp_c 필수.
        # off/on은 목표온도가 필요 없으므로 이 조건에서 제외.
        if self.kind == "setpoint":
            if self.payload is None or self.payload.get("target_temp_c") is None:
                raise ValueError("setpoint override는 payload.target_temp_c가 필수입니다")
        return self
