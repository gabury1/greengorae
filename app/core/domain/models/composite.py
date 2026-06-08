from pydantic import BaseModel
from typing import Optional
from app.core.domain.models.device import Aircon, Hub, Node


class AirconWithNodes(BaseModel):
    aircon: Aircon
    sensor_node: Optional[Node] = None
    ir_node: Optional[Node] = None


class HubWithNodes(BaseModel):
    hub: Hub
    nodes: list[Node] = []
