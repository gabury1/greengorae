"""domain · Vo — 화이트리스트 발행 한 번의 접수증."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class HubWhitelistPublication(BaseModel):
    """발행 한 번의 접수증 — 라우터 응답의 `whitelist` 자리에 그대로 실린다.

    `revision`·`request_id` 는 저장되지 않은 값이다 — 그 호출 순간의 Unix 초를
    그대로 옮길 뿐이라 재발행하면 값이 바뀐다.
    """

    model_config = ConfigDict(frozen=True)

    revision: int
    request_id: int
    published: bool
