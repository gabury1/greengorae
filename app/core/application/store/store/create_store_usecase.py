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
from typing import Callable, Optional
from uuid import UUID

from pydantic import BaseModel

from app.common.clock import utc_now
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.store.store import Store
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class OwnerInvitationResult(BaseModel):
    """`StoreCreatedResult.owner_invitation` — 매장 생성에 딸려 발급된 연결 키 한 장.

    품는 것이 `StoreCreatedResult` 하나뿐이라 `result/` 로 가르지 않고 여기 둔다.

    NOTE 단독 발급 라우트(`POST /stores/{id}/invitations`)는 아직 어댑터 DTO
    `StoreInvitationResponse` 를 쓴다. 필드가 같지만 **합치지 않았다** — 그쪽은
    membership 갈래이고, 그 유즈케이스의 반환 타입(`StoreInvitationIssued`)부터
    `Result` 로 세우는 것이 선행이다. 그 판이 오면 이 중첩이 그쪽으로 접힌다.
    """

    store_id: UUID  # 이 키가 붙은 매장. 위 `id` 와 같은 값이다.
    connection_key: str  # 점주에게 전달할 평문 키. **다시 조회할 수 없다.**
    invite_role: StoreRole  # 이 키로 합류하면 받는 역할. 오늘은 owner 뿐이다.
    expires_at: datetime  # 만료 시각(UTC). 저장된 행의 값이다.


class StoreCreatedResult(BaseModel):
    """application · Result — 등록된 매장과, 요청했다면 함께 발급된 소유자 초대.

    `CreateStoreUsecase` 하나만 돌려주므로 이 파일에 산다. 이 모양이 그대로 응답 본문이다.

    NOTE **`owner_invitation` 을 오늘 채우는 것은 라우터다.** 유즈케이스는 매장만 만들고,
    초대 발급은 라우터가 다른 유즈케이스로 이어 부른다 — 그래서 두 트랜잭션이고, 초대가
    실패하면 매장 행만 남는다(08 문서 7판). 그 잇는 방식을 정하면 이 필드를 채우는 자리도
    유즈케이스로 들어온다. **모양을 먼저 응용층으로 들인 것은** 그때 라우터에서 걷어낼 것이
    조립 한 덩어리로 모여 있게 하기 위해서다.
    """

    id: str  # 매장 식별자. UUID 의 문자열 표현이다 — 팩토리가 정한다.
    name: str  # 저장된 상호. 요청 값 그대로다(값 규칙을 안 걸기 때문 — 아래 NOTE).
    # 요청에 `issue_owner_invitation` 이 없었으면 없다. 응답에서 키 자체가 빠진다
    # (`response_model_exclude_none=True`).
    owner_invitation: Optional[OwnerInvitationResult] = None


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
