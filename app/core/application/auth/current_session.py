from dataclasses import dataclass


@dataclass(frozen=True)
class CurrentSession:
    member_id: str
    store_id: str
    store_role: str
