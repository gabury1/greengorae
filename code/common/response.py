from typing import Any


def success(data: Any = None) -> dict:
    return {"status": 200, "data": data, "message": None}
