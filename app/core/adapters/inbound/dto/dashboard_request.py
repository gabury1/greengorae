from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field


PowerState = Literal["ON", "OFF"]
AirconMode = Literal["COOL", "HEAT", "DRY", "FAN", "AUTO"]


class ManualControlRequest(BaseModel):
    aircon_id: str
    power: PowerState
    target_temp_c: Optional[float] = None
    mode: Optional[AirconMode] = None
    fan: Optional[str] = None
    swing: Optional[str] = None


class CreateAirconRequest(BaseModel):
    name: str
    brand: str
    protocol: str
    rated_kw: Decimal = Field(gt=0)
    model: Optional[str] = None
    install_location: Optional[str] = None


class PairNodesRequest(BaseModel):
    nodes: list[dict]  # [{node_type: str, node_id: str(UUID)}]


class RegisterHubRequest(BaseModel):
    mac_address: str
    name: str
