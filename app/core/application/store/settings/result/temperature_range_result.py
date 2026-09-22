"""application · Result — 사장님이 보는 목표 온도범위."""

from pydantic import BaseModel

from app.core.domain.models.control.values.temperature_range import TemperatureRange


class TemperatureRangeResult(BaseModel):
    """자동제어가 지킬 온도 하한·상한."""

    min_c: float  # 섭씨 하한. 쓰기 경로는 16~30℃ 를 강제하지만, 저장된 옛 값은 그 밖일 수 있다.
    max_c: float  # 섭씨 상한. 같은 조건.

    @classmethod
    def of(cls, value: TemperatureRange) -> "TemperatureRangeResult":
        """도메인 값객체 → 결과."""
        return cls(min_c=value.min_c, max_c=value.max_c)
