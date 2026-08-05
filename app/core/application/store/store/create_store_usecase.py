"""application · Usecase — 대시보드가 보낸 매장을 등록한다.

원시 입력을 `Store` 엔티티로 세워 정본 C 로 저장한다. 식별자·초기 상태·지역 규칙은
팩토리가 정한다 — 여기서 짓지 않는다.

- 밟는 순서: `Store.register_as_submitted` 로 조립 → `StoreRepository.create` 저장 →
  감사 로그
- 규칙을 맡기는 자리: `Store.register_as_submitted`(식별자·`region=""`·초기 상태)
- 트랜잭션 경계: C 슬롯 안이다. 저장소가 매장 행과 기본 정책 행을 한 덩어리로 넣는다
- 부작용: `stores` + `control_policies`. 되돌릴 수 없는 관리 이벤트라 감사 로그를 남긴다
- NOTE `register` 가 아니라 `register_as_submitted` 다. 채널 DTO 의 `address` 기본값이
  `""` 라 주소 없는 생성이 오늘의 계약이고, 엄격 팩토리는 201 을 400 으로 좁힌다(F-15)
- NOTE 호출자가 트랜잭션을 잇지 않는다. 라우터가 이어 부르는 초대 발급이 실패하면 매장은
  남고 클라이언트는 store_id 를 못 받는다 — 08 문서 7판.
"""

import logging
from datetime import datetime
from typing import Callable

from pydantic import BaseModel

from app.common.clock import utc_now
from app.core.domain.models.store.store import Store
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class StoreCreatedResult(BaseModel):
    """application · Result — 등록된 매장의 식별자와 상호.

    `CreateStoreUsecase` 하나만 돌려주므로 이 파일에 산다.

    NOTE 이 라우트의 응답 본문은 아직 이것이 **아니다.** 라우터가 초대 발급 유즈케이스를
    이어 부르고 그 결과를 함께 실어 `StoreCreatedResponse` 로 조립한다 — 유즈케이스 둘을
    라우터가 잇는 자리라 응답 DTO 를 걷으려면 그 잇는 방식부터 정해야 한다(08 문서 7판).
    여기서는 규약이 답하는 것만 했다: **유즈케이스는 원시 `str` 이 아니라 Result 를 낸다.**
    """

    id: str  # 매장 식별자. UUID 의 문자열 표현이다 — 팩토리가 정한다.
    name: str  # 저장된 상호. 요청 값 그대로다(값 규칙을 안 걸기 때문 — 아래 NOTE).


class CreateStoreUsecase:
    def __init__(
        self,
        store_repository: StoreRepository,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        # 구체 DB 클래스가 아니라 포트 타입을 받는다 → 의존성 역전 유지.
        self.store_repository = store_repository
        # NOTE 이 시각은 **저장되지 않는다.** `Store.register_as_submitted` 가 요구하는
        # `created_at`/`updated_at` 을 채우지만 저장소는 그 값을 `.values()` 에 안 넣고
        # `server_default now()`(DB 시계)를 받는다 — 규약 §6 판정 (b), 매장 목록 정렬
        # 키라 두 시계가 섞이면 안 된다. 포트 `create` docstring 의 NOTE 참조.
        self.clock = clock

    def execute(self, *, name: str, store_type: str, address: str = "") -> StoreCreatedResult:
        """매장을 등록하고 생성된 식별자를 돌려준다.

        1. `Store.register_as_submitted` 로 엔티티를 세운다 — 식별자·초기 상태를 팩토리가 정한다.
        2. `StoreRepository.create` 로 저장한다. **되돌릴 수 없다** — 매장 행과 기본 정책
           행이 한 덩어리로 들어간다.
        3. 감사 로그를 남긴다.

        Args:
            name: 상호. 값 규칙은 걸지 않는다(아래 NOTE).
            store_type: 업종 어휘.
            address: 주소. 채널 DTO 기본값이 `""` 라 없이도 생성된다.
        Returns:
            등록된 매장의 식별자와 상호.
        """
        # NOTE `register` 가 아니라 `register_as_submitted` 다. 값 규칙(공백·길이)을 안
        # 건다 — 채널 DTO `CreateStoreRequest.address` 의 기본값이 `""` 라 주소 없는
        # 생성이 오늘의 계약이고, 엄격 팩토리를 태우면 그 요청이 201 → 400 으로
        # 좁아진다. 근거와 켜는 법은 그 팩토리의 docstring(백로그 F-15).
        # 1·2 엔티티를 세워 정본 C 로 저장한다. **되돌릴 수 없는 지점이다** — C 슬롯이
        #     매장 행과 기본 정책 행을 한 덩어리로 넣는다.
        store = self.store_repository.create(
            Store.register_as_submitted(
                name=name,
                store_type=store_type,
                address=address,
                now=self.clock(),
            )
        )
        store_id = str(store.id)

        # 3 되돌릴 수 없는 관리 이벤트라 audit 그룹으로 남긴다(Loki 가 그 키로 집계한다).
        logger.info(
            "매장 생성",
            extra={
                "_obs": {
                    "event": "store_created",
                    "log_group": "audit",
                    "payload": {
                        "store_id": store_id,
                        "store_name": name,
                        "store_type": store_type,
                    },
                }
            },
        )
        return StoreCreatedResult(id=store_id, name=name)
