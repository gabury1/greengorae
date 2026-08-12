"""모바일 앱 API의 아웃바운드 응답 스키마(Pydantic DTO) 모음.

목적: FastAPI 라우터가 유스케이스 결과를 클라이언트로 직렬화할 때 쓰는 응답 계약을 한곳에 정의.
핵심책임: 홈 대시보드(MobileHomeResponse)·존별 상태·최근 이벤트·영업시간/온도 설정·절감 추정 등
    각 엔드포인트가 내보내는 필드 형태와 옵셔널/기본값을 고정한다.
주요 협력자: inbound 라우터(이 DTO로 응답을 감싼다)와 SuccessResponse[Generic] 래퍼.
    도메인 모델이나 포트는 여기 등장하지 않는다 — 순전히 바깥 표현.
"""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel


DataT = TypeVar("DataT")


# 성공 응답 공통 봉투: status=200 고정, data만 제네릭으로 갈아끼워 재사용.
class SuccessResponse(BaseModel, Generic[DataT]):
    status: Literal[200] = 200
    data: DataT
    message: None = None
