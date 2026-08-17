"""domain · Service — 존을 세울 때의 상위 판정만 진다.

남은 것은 **어느 한 `Zone` 인스턴스도 답할 수 없는 판정 둘**이다. 매장 실재는 존을 아직
세우기 전이라 물어볼 인스턴스가 없고, 이름 충돌은 그 매장의 다른 존들을 함께 봐야 하는
집합 판정이다. 통과한 것만 저장소 포트로 내린다.

- create: 매장이 없으면 STORE_NOT_FOUND. 값 규칙은 걸지 않는다(`create` 본문 참조).
- is_name_taken: 저장 제약(`uq_zones_store_id_name`)과 같은 술어로 미리 묻는다. 판정이지
  잠금이 아니다(`is_name_taken` docstring).

**수정·삭제·배정·해제·조회는 여기를 지나지 않는다.** 그 여섯은 저장소·조회 포트를 한 줄로
통과시키기만 했고, 이제 유즈케이스가 그 포트를 직접 받는다(`UpdateZoneUsecase` ·
`DeleteZoneUsecase` · `AssignAirconToZoneUsecase` · `DetachAirconFromZoneUsecase` ·
`GetZoneDetailUsecase` · `ListZonesUsecase`). 얹을 판정이 없어서다 — 매장 경계 술어는
저장소의 잠그는 문장 안에 있고 조회는 부재를 그대로 흘린다. 판정 없는 겹은 "여기가
판정하는 자리" 라고 거짓을 말하고, 읽는 사람에게 슬롯 하나를 더 세게 한다.

**형제 `AirconService` 와 모양이 갈린 자리다.** 저쪽은 아직 create·update·decommission·
get_detail·list_by_store 다섯을 그대로 들고 있어 "에어컨 갈래의 창구 하나" 로 읽히지만,
여기는 판정 둘만 남았다. 두 서비스가 여전히 같은 근거를 공유하는 것은 `create` 하나다 —
매장 실재를 확인하고 없으면 `StoreErrorCode.STORE_NOT_FOUND` 를 던지는 그 자리.

**존 자신의 실패는 여기서 예외가 되지 않는다.** 오늘 여기서 나가는 유일한 `AppException`
은 `StoreErrorCode.STORE_NOT_FOUND` 이고, 그것은 **매장** 도메인의 실패라 남의 어휘를 빌린
것이 아니다(`AirconService.create` 가 같은 코드를 같은 자리에서 던진다). 이름 충돌은
`is_name_taken` 이 **값**으로 답하고, 그 값을 `ZoneErrorCode.ZONE_NAME_TAKEN` 으로 옮기는
것은 창구(유즈케이스)의 일이다 — 도메인이 채널 어휘를 알지 않는다(근거의 정본은
`domain/models/zone/zone.py` 모듈 docstring).

주요 협력자
- `ZoneRepository`(포트): 존 정본. 여기서 쓰는 것은 두 슬롯이다 — `create`(저장)와
  `find_all`(이름 충돌 판정의 재료).
- `StoreQueries`(조회 포트): 매장 존재 확인(`exists`). 정본이 아니라 조회 갈래인 근거는
  `ports/queries/store_queries.py` 의 `exists` docstring — 존재 판정에 행 내용이 필요 없고,
  엔티티를 세우면 `create` 가 재구성 실패라는 새 실패 모드를 얻는다.
- 정본과 조회를 따로 받는다. 같은 어댑터가 둘 다 만족하지 않으며(파일이 갈렸다),
  시그니처가 "이 서비스가 어느 계약을 쓰는가"를 말하게 둔다.
"""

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
