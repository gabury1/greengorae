"""제어(control) 도메인 값객체 — 목표 온도 범위와 물리 안전 한계 상수.

`control_policies.min_target_temp`/`max_target_temp` 컬럼의 부분집합이라 control 도메인에 둔다.
"""

import math
from pydantic import BaseModel, model_validator

# 냉방기가 물리적으로 안전하게 낼 수 있는 목표 온도 범위. manual_control의 0~40과는
# 별개 개념(자동제어 목표 범위 vs 수동 즉시명령 범위) — 여기서 합치지 않는다.
MIN_SAFE_TARGET_TEMP_C = 16.0
MAX_SAFE_TARGET_TEMP_C = 30.0


class TemperatureRange(BaseModel):
    min_c: float
    max_c: float

    @model_validator(mode="after")
    def validate_range(self) -> "TemperatureRange":
        if not math.isfinite(self.min_c) or not math.isfinite(self.max_c):
            raise ValueError("min_c/max_c는 유한한 값이어야 합니다")
        if self.min_c > self.max_c:
            raise ValueError(f"min_c({self.min_c}) > max_c({self.max_c}): 역전 금지")
        if self.min_c < MIN_SAFE_TARGET_TEMP_C or self.max_c > MAX_SAFE_TARGET_TEMP_C:
            raise ValueError(
                f"허용 범위 {MIN_SAFE_TARGET_TEMP_C}~{MAX_SAFE_TARGET_TEMP_C}"
                f"℃를 벗어남: min_c={self.min_c}, max_c={self.max_c}"
            )
        return self
