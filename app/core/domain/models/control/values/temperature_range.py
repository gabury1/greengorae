"""domain · Vo — 목표 온도 범위.

자동제어가 겨눌 수 있는 온도의 아래·위를 한 쌍으로 표현한다. 정체성이 없고 두 값이 같으면
같은 범위라 값객체다. `control_policies.min_target_temp`/`max_target_temp` 컬럼의 부분집합이라
control 도메인에 둔다.

- 불변식 셋을 생성 시점에 한 번 검증한다: 두 값이 유한할 것 · `min_c <= max_c`(역전 금지) ·
  물리 안전 한계(`MIN/MAX_SAFE_TARGET_TEMP_C`) 안일 것. 어기면 `ValueError` 가 오른다.
- 안전 한계 상수는 이 파일이 소유한다 — 범위 판정과 같은 자리에 있어야 둘이 갈리지 않는다.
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
