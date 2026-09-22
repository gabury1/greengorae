"""domain · Service — 존을 세울 때의 상위 판정만 진다."""

from datetime import datetime
from uuid import UUID

from app.common.error import AppException, StoreErrorCode
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.repositories.zone_repository import ZoneRepository


class ZoneService:
    def __init__(
        self,
        zone_repository: ZoneRepository,
        store_queries: StoreQueries,
    ):
        self.zone_repository = zone_repository
        self.store_queries = store_queries

    def create(self, store_id: UUID, name: str, *, now: datetime) -> Zone:
        """존을 연다 — 매장 실재를 먼저 묻고, 엔티티를 세워 저장한다.

        무결성은 DB FK(`fk_zones_store_id_stores`)가 지킨다 — 여기서 선검증하는 건
        IntegrityError(500) 대신 STORE_NOT_FOUND(404)를 주기 위해서다.

        **값 규칙은 안 건다.** `ZoneErrorCode` 다섯 멤버에 값 규칙 위반을 말할 어휘가 없어
        빈 이름·길이 상한을 여기서 거절할 수단이 없고, 그 방어는 채널 DTO 가 앞에서 진다
        (`dashboard_request._clean_zone_name` · `_ZONE_NAME_MAX_LENGTH`). 엔티티는 앞뒤
        공백만 턴다(`Zone.provision`).

        **이름 충돌을 여기서 예외로 만들지 않는다.** 판정은 `is_name_taken` 이 따로 열려
        있고, 경쟁을 실제로 닫는 것은 부분 UNIQUE `uq_zones_store_id_name` 이다. 선검사와
        저장 사이는 창이라, 선검사가 통과해도 저장이 `IntegrityError` 로 터질 수 있다 —
        그 번역은 창구 슬라이스의 일이다(포트 docstring).
        """
        if not self.store_queries.exists(store_id):
            raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        # 엔티티가 자기를 만든다 — 식별자·시각·초기 상태가 여기서 선다.
        zone = Zone.provision(store_id=store_id, name=name, now=now)
        return self.zone_repository.create(zone)

    def is_name_taken(self, store_id: UUID, name: str, *, exclude_zone_id: UUID | None = None) -> bool:
        """그 매장에 같은 이름의 **운영 중** 존이 이미 있나.

        **저장 제약과 같은 술어를 쓴다.** `uq_zones_store_id_name` 은
        `(store_id, lower(name)) WHERE status = 'ACTIVE'` 라, 여기서도 대소문자를 접고
        접힌(INACTIVE) 존은 안 센다. 술어가 갈리면 "여기선 되는데 저장이 거부"하거나 그
        반대가 되고, 둘 다 사용자에게는 원인 없는 실패로 보인다.

        `casefold()` 를 쓰고 `lower()` 를 안 쓰는 것은 파이썬 쪽 사정이다 — 두 값이 갈리는
        문자(독일어 ß 등)가 매장 이름에 올 일은 사실상 없지만, 접는 쪽이 더 넓어야 이
        선검사가 저장 제약보다 **느슨해지지 않는다**(느슨하면 통과시켰다가 저장이 터진다).

        **판정이지 잠금이 아니다.** 이 답과 저장 사이는 창이다 — 그래서 이 슬롯이 있어도
        `create`/`update` 는 `IntegrityError` 를 여전히 만날 수 있다. 이 슬롯의 값은 그
        경쟁을 없애는 것이 아니라, **흔한 경우에 사용자에게 원인 있는 답을 주는 것**이다.

        Args:
            store_id: 매장 경계.
            name: 검사할 이름. 앞뒤 공백은 여기서 턴다(`Zone.provision`·`Zone.rename` 과
                같은 자리를 쓴다 — 생성만 다르게 다듬으면 판정이 갈린다).
            exclude_zone_id: 자기 자신은 빼고 본다. 이름 수정에서 "안 바꿈"이 충돌로
                잡히는 것을 막는 자리다(부분 PATCH 가 안 바뀐 이름을 함께 싣는다).
        """
        cleaned = name.strip().casefold()
        return any(
            zone.status is ZoneStatus.ACTIVE
            and zone.id != exclude_zone_id
            and zone.name.casefold() == cleaned
            for zone in self.zone_repository.find_all(store_id=store_id)
        )
