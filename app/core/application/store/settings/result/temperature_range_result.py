"""application · Result — 사장님이 보는 목표 온도범위.

`GetStoreSettingsUsecase`(조회)가 설정 봉투에 품어 내고,
`UpdateStoreTemperatureRangeUsecase`(저장)가 저장 결과 봉투에 품어 낸다. 돌려주는
usecase 가 둘이라 `result/` 에 산다.

도메인 값객체 `TemperatureRange` 에서 옮겨 담는다 — 값객체를 그대로 내보내지 않는다.
"""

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
