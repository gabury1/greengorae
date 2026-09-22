"""domain · Entity — 사람이 건 제어 오버라이드(수동 개입·예약) 한 건."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, model_validator


class ControlOverride(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다 — 위 불변식
    # (타임존 필수)은 `model_validator(mode="after")` 라 **대입 때는 안 돈다**.
    # 켜야 `status` 전이나 시각 교체가 같은 검사를 다시 탄다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: str
    store_id: str
    kind: Literal["off", "on", "setpoint"]
    # HACK **`kind` 가 이 dict 의 모양을 정하는데 그 대응이 타입에 없다** — 판별 유니온을
    #   dict 로 눌러놨다(Entity.md §2 가 금지하는 바로 그 모양). 계약이 타입 밖에 있어서
    #   아래 검증기가 `payload.get("target_temp_c")` 를 손으로 깐다 — 오늘 그 키를 까는
    #   자리는 그 검증기 하나지만, 읽는 쪽이 하나 더 생기면 그쪽도 손으로 까게 되고
    #   한쪽만 고치면 조용히 갈린다.
    #   **지금 두는 이유**: control 은 새 알고리즘으로 갈아엎기로 한 도메인이라, 지금 Vo 를
    #   세우면 곧 버릴 것을 만든다. 그 판에서 함께 세운다.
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
