"""모바일 앱 API의 아웃바운드 응답 스키마(Pydantic DTO) 모음."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel


DataT = TypeVar("DataT")


# 성공 응답 공통 봉투: status=200 고정, data만 제네릭으로 갈아끼워 재사용.
class SuccessResponse(BaseModel, Generic[DataT]):
    status: Literal[200] = 200
    data: DataT
    message: None = None
