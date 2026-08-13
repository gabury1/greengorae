"""domain · Service — 존을 매장에 세우고 매장 경계 안에서만 만지게 가른다.

존 생성·수정·삭제·조회의 상위 존재조건을 판정하고, 통과한 것만 저장소 포트로 내린다.
매장 존재 판정은 존을 아직 세우기 전이라 붙일 인스턴스가 없고, 수정·삭제의 매장 경계
판정은 저장소의 잠그는 문장 안에서 다시 걸리므로, 어느 한 엔티티에도 담기지 않는다
(`AirconService` 와 같은 자리·같은 근거).

- create: 매장이 없으면 STORE_NOT_FOUND. 값 규칙은 걸지 않는다(`create` 본문 참조).
- update / delete / replace_aircons: 매장 경계 술어가 저장소의 잠그는 SELECT 안에 있어
  판정과 쓰기가 한 트랜잭션이다. 대상이 없거나 타 매장 것이면 저장소가 `None`/`False` 를
  돌려준다 — 예외가 아니다.
- get_detail / list_by_store: 조회 갈래를 그대로 흘린다 — 존재판정 없이 None·빈 목록.

**이 서비스는 존 실패를 예외로 말하지 않는다.** 오늘 여기서 나가는 유일한 `AppException` 은
`StoreErrorCode.STORE_NOT_FOUND` 이고, 그것은 **매장** 도메인의 실패라 남의 어휘를 빌린 것이
아니다(`AirconService.create` 가 같은 코드를 같은 자리에서 던진다). 존 자신의 실패
— 없는 존, 이름 충돌 — 는 창구 슬라이스에서 `ZoneErrorCode` 가 설 때까지 **값**으로만
말한다. 지금 남의 코드를 빌리면 응답 `code` 에 매장·장비 어휘가 실려 나가고, 그 다음
사람은 그것이 임시였다는 사실을 못 읽는다(근거의 정본은 `domain/models/zone/zone.py`
모듈 docstring).

주요 협력자
- `ZoneRepository`(포트): 존 정본 C·R·U·D + 배정 갱신 원자.
- `ZoneQueries`(조회 포트): 존+배정 에어컨을 조인한 투영(`ZoneWithAirconsView`).
- `StoreQueries`(조회 포트): 매장 존재 확인(`exists`). 정본이 아니라 조회 갈래인 근거는
  `ports/queries/store_queries.py` 의 `exists` docstring — 존재 판정에 행 내용이 필요 없고,
  엔티티를 세우면 `create` 가 재구성 실패라는 새 실패 모드를 얻는다.
- 정본과 조회를 따로 받는다. 같은 어댑터가 둘 다 만족하지 않으며(파일이 갈렸다),
  시그니처가 "이 서비스가 어느 계약을 쓰는가"를 말하게 둔다.
"""

from datetime import datetime
from typing import Callable, Optional, Sequence
from uuid import UUID

from app.common.error import AppException, StoreErrorCode
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone
from app.core.ports.contracts.zone import ZoneWithAirconsView
from app.core.ports.queries.store_queries import StoreQueries
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.repositories.zone_repository import ZoneRepository


class ZoneService:
    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_queries: ZoneQueries,
        store_queries: StoreQueries,
    ):
        self.zone_repository = zone_repository
        self.zone_queries = zone_queries
        self.store_queries = store_queries

    def create(self, store_id: UUID, name: str, *, now: datetime) -> Zone:
        """존을 연다 — 매장 실재를 먼저 묻고, 엔티티를 세워 저장한다.

        무결성은 DB FK(`fk_zones_store_id_stores`)가 지킨다 — 여기서 선검증하는 건
        IntegrityError(500) 대신 STORE_NOT_FOUND(404)를 주기 위해서다.

        **값 규칙은 안 건다.** 빈 이름·길이 상한을 여기서 거절하려면 존 전용 에러코드가
        필요한데 아직 없다(모듈 docstring) — 그때까지 그 방어는 채널 DTO 가 앞에서 진다.
        엔티티는 앞뒤 공백만 턴다(`Zone.provision`).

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

    def update(self, store_id: UUID, zone_id: UUID, mutate: Callable[[Zone], None]) -> Optional[Zone]:
        # 여기서 사전 존재확인을 하지 않는다 — 매장 경계 술어가 저장소의 잠그는 SELECT
        # 안에 있어 판정과 갱신이 한 트랜잭션에서 원자적으로 일어난다(TOCTOU 창 없음).
        # 대상이 없거나 타 매장 것이면 저장소가 None 을 돌려준다.
        return self.zone_repository.update(store_id=store_id, zone_id=zone_id, mutate=mutate)

    def delete(self, store_id: UUID, zone_id: UUID) -> bool:
        # update 와 같은 이유로 사전 존재확인을 하지 않는다 — 경계 술어가 잠그는 SELECT 와
        # 삭제 문장 안에 있어, 경계 판정과 삭제가 한 트랜잭션에서 원자적으로 일어난다.
        #
        # 이름이 여기(도메인 사건)와 포트에서 같은 것은 이 자리에 별도 사건 어휘가 없어서다
        # — 에어컨은 `decommission`(폐기)이라는 업무 어휘가 있어 갈렸지만, 존을 지우는 것은
        # 그냥 지우는 것이다. 접기(`deactivate`)는 이것과 다른 동작이고 `update` 로 간다.
        return self.zone_repository.delete(store_id=store_id, zone_id=zone_id)

    def replace_aircons(
        self, store_id: UUID, zone_id: UUID, aircon_ids: Sequence[UUID]
    ) -> Optional[list[UUID]]:
        """배정을 통째로 갈아끼운다. 존이 없거나 타 매장 것이면 None.

        **남의 매장 에어컨을 여기서 거절하지 않는다.** 저장소가 매장 술어를 걸어 그 행을
        아예 안 붙이고, 반환값(실제로 붙은 id 목록)과 요청의 차집합이 곧 그 목록이다.
        400 으로 번역하는 것은 창구의 일이다 — 여기서 미리 조회해 거절하면 그 조회와 저장
        사이가 또 창이고, 같은 판정을 두 곳에서 하게 된다.
        """
        return self.zone_repository.replace_aircons(store_id=store_id, zone_id=zone_id, aircon_ids=aircon_ids)

    def get_detail(self, store_id: UUID, zone_id: UUID) -> Optional[ZoneWithAirconsView]:
        # 조회는 예외 없이 None 패스스루 — 존재판정을 호출측(어댑터)에 위임.
        return self.zone_queries.find_zone_with_aircons(store_id, zone_id)

    def list_by_store(self, store_id: UUID) -> list[ZoneWithAirconsView]:
        return self.zone_queries.find_zones_with_aircons(store_id)
