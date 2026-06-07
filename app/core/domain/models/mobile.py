from pydantic import BaseModel


class MobileTemperatureRange(BaseModel):
    min_c: float
    max_c: float


class MobileSettings(BaseModel):
    temperature_range: MobileTemperatureRange
    business_hours: dict
