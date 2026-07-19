#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/store]
# 왜 이 레이어인가: 매장 생성이라는 단일 유스케이스를 조율한다 — 요청을
#   받아 SensorRepository 포트로 저장을 위임하고, 감사 로그를 남기고, 응답을
#   조립해 돌려준다. 자기 비즈니스 규칙(판정/계산)은 없고, DB 접근도 직접
#   하지 않고 포트 경유다. driving측(HTTP)과 인프라 사이의 조정자 역할.
# 의존 규칙: application → ports·domain 만. adapters/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ⚠️ SensorRepository는 포트 경유라 OK지만, 입출력 DTO를
#   adapters.inbound.dto 에서 끌어온다 — application이 adapters(바깥)를 역참조.
#   file:3 CreateStoreRequest, file:4 StoreCreatedResponse 가 위반.
#   뒤집는 법: 이 두 DTO(또는 동등한 command/result 모델)를 application(또는
#   domain) 쪽으로 옮기고, inbound 어댑터가 그걸 import 하도록 화살표를 안→밖이
#   아니라 밖→안으로 되돌린다.
#═══════════════════════════════════════════════════════
"""매장 생성 유스케이스.

목적: 대시보드에서 들어온 매장 생성 요청을 받아 신규 매장을 등록한다.
핵심책임:
  - CreateStoreRequest를 SensorRepository.create_store 호출로 변환(조율).
  - 생성 사실을 감사(audit) 로그 그룹에 구조화 로그로 남김.
  - 생성된 store_id를 담은 StoreCreatedResponse 조립.
주요 협력자:
  - 포트: SensorRepository (저장 위임 — 구체 DB 어댑터를 모름).
  - DTO: CreateStoreRequest / StoreCreatedResponse (현재 adapters.inbound.dto 소속 — 경계 위반, 배너 참고).
"""

import logging

from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


class CreateStoreUsecase:
    def __init__(self, repo: SensorRepository) -> None:
        # 구체 DB 클래스가 아니라 포트 타입을 받는다 → 의존성 역전 유지.
        self.repo = repo

    def execute(self, name: str, store_type: str, address: str = "") -> str:
        store_id = self.repo.create_store(
            name=name,
            store_type=store_type,
            address=address,
        )
        # audit 로그 그룹으로 분류 — 매장 생성은 되돌릴 수 없는 관리 이벤트라
        # 추적 가능해야 함. _obs 규약은 로그 파이프라인(Loki)이 집계에 사용.
        logger.info(
            "매장 생성",
            extra={"_obs": {
                "event": "store_created",
                "log_group": "audit",
                "payload": {
                    "store_id": str(store_id),
                    "store_name": name,
                    "store_type": store_type,
                },
            }},
        )
        return store_id
