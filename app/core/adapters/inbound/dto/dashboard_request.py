from typing import Literal, Optional

from pydantic import BaseModel


PowerState = Literal["ON", "OFF"]
AirconMode = Literal["COOL", "HEAT", "DRY", "FAN", "AUTO"]


class ManualControlRequest(BaseModel):
    aircon_id: str
    power: PowerState
    target_temp_c: Optional[float] = None
    mode: Optional[AirconMode] = None
    fan: Optional[str] = None
    swing: Optional[str] = None
