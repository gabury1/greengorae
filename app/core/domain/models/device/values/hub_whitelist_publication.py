"""domain · Vo — 화이트리스트 발행 한 번의 접수증."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class HubWhitelistPublication(BaseModel):
    """발행 한 번의 접수증 — 라우터 응답의 `whitelist` 자리에 그대로 실린다.

    `revision`·`request_id` 는 항상 같은 값이다. 실제로 채번을 부른 경우(`published` 가
    `True`·`False` 둘 다 가능 — 채번 뒤 브로커 발행만 실패해도 여기 온다)엔
    `hubs.whitelist_revision` 에 저장된 허브별 단조 증가값이고, 채번 자체를 안 부른
    경우(`HubWhitelistService.skip_publish` — 커밋 뒤 한도 초과)엔 그 호출 순간의
    Unix 초를 그대로 옮긴, 저장되지 않는 값이다.
    """

    model_config = ConfigDict(frozen=True)

    revision: int
    request_id: int
    published: bool
