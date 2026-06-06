from typing import Any

from fastapi.responses import JSONResponse
from pydantic import BaseModel


def _serialize(obj: Any) -> Any:
    if isinstance(obj, BaseModel):
        return obj.model_dump()
    if isinstance(obj, list):
        return [_serialize(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _serialize(v) for k, v in obj.items()}
    return obj


def success(data: Any = None) -> JSONResponse:
    return JSONResponse({"status": 200, "data": _serialize(data), "message": None})
