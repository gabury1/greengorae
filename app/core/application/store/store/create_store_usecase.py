"""매장 생성 유스케이스.

목적: 대시보드에서 들어온 매장 생성 요청을 받아 신규 매장을 등록한다.
핵심책임:
  - 원시 입력(name·store_type·address)을 `Store` 엔티티로 세우고(팩토리가 식별자·초기
    상태·지역 규칙을 정한다) 원자 `provision` 으로 저장.
  - 생성 사실을 감사(audit) 로그 그룹에 구조화 로그로 남김.
  - 생성된 store_id를 반환.
주요 협력자:
  - 포트: StoreRepository.provision (저장 위임 — 구체 DB 어댑터를 모름).
  - 도메인: Store.register_as_submitted (식별자·`region=""`·초기 상태의 단일 진실원).

전에는 이 경로가 **엔티티를 아예 안 거쳤다** — `create_store(name, store_type, address)`
가 어댑터에서 row 를 바로 INSERT 했고, `id=str(uuid7())` 발급과 `region=""` 이 SQL
리터럴이었다. 그래서 `Store` 클래스를 import 하는 `app/` 코드가 0건이었다.
"""

import logging
from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.core.domain.models.store.store import Store
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


class CreateStoreUsecase:
    def __init__(
        self,
        store_repository: StoreRepository,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        # 구체 DB 클래스가 아니라 포트 타입을 받는다 → 의존성 역전 유지.
        self.store_repository = store_repository
        # clock 규약 §2 — usecase 생성자의 키워드 기본값 하나가 앱 시계의 주입점이다.
        # ⚠️ 이 시각은 **저장되지 않는다.** `Store.register_as_submitted` 가 요구하는
        # `created_at`/`updated_at` 을 채우지만 저장소는 그 값을 `.values()` 에 안 넣고
        # `server_default now()`(DB 시계)를 받는다 — 규약 §6 판정 (b), 매장 목록 정렬
        # 키라 두 시계가 섞이면 안 된다. 포트 `provision` docstring 의 ⚠️ 참조.
        self.clock = clock

    def execute(self, name: str, store_type: str, address: str = "") -> str:
        """매장을 저장소에 등록하고 감사 로그를 남긴 뒤 생성된 store_id를 반환."""
        # ⚠️ `register` 가 아니라 `register_as_submitted` 다. 값 규칙(공백·길이)을 안
        # 건다 — 채널 DTO `CreateStoreRequest.address` 의 기본값이 `""` 라 주소 없는
        # 생성이 오늘의 계약이고, 엄격 팩토리를 태우면 그 요청이 201 → 400 으로
        # 좁아진다. 근거와 켜는 법은 그 팩토리의 docstring(백로그 F-15).
        store = self.store_repository.provision(
            Store.register_as_submitted(
                name=name,
                store_type=store_type,
                address=address,
                now=self.clock(),
            )
        )
        store_id = str(store.id)
        # audit 로그 그룹으로 분류 — 매장 생성은 되돌릴 수 없는 관리 이벤트라
        # 추적 가능해야 함. _obs 규약은 로그 파이프라인(Loki)이 집계에 사용.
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
        return store_id
