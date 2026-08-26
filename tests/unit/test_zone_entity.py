"""domain/models/zone — Zone 엔티티의 생성·전이와 상태 어휘 테스트.

존 갈래에서 **엔티티 하나만으로 답하는 것**을 재는 자리다. 발행 SQL·락 순서는
`tests/unit/test_zone_repository_contract.py` 와 `tests/integration/test_postgres_zone_repository_db.py`
가, 창구 절차는 `tests/unit/test_zone_usecases.py` 가 진다. 여기서 못박는 것은 셋이다.

1. `provision()` 이 식별자·초기 상태·시각의 단일 진실원인가 — 저장소가 `id=uuid7()` 을 따로
   부르기 쉬운 자리인데, 그러면 같은 존이 경로마다 다른 자리에서 태어난다(저장소 쪽에서
   `gen_random_uuid()`·`now()` 가 안 쓰이는지는 계약 테스트가 따로 잰다).
2. 전이가 **안 바뀔 때 `updated_at` 을 안 건드리는가** — 무변경 PATCH 가 수정 시각을 밀면
   "언제 바뀐 존인가"를 못 읽는다.
3. 어휘가 두 값인가 — `ck_zones_status` 가 같은 목록을 들고 있어(`orm/zone.py` 의
   `_sql_values`), 값이 늘어난 것을 여기서 먼저 본다(짝이 어긋나면 저장이 거부하거나 못 읽는
   값이 행에 저장된다).
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone


NOW = datetime(2026, 8, 14, 12, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(minutes=1)
STORE_ID = uuid4()


def _zone(name: str = "컴퓨터존", status: ZoneStatus = ZoneStatus.ACTIVE) -> Zone:
    zone = Zone.provision(store_id=STORE_ID, name=name, now=NOW)
    return zone if status is ZoneStatus.ACTIVE else zone.model_copy(update={"status": status})


class TestProvision:
    def test_바로_제어_대상으로_태어난다(self):
        # ACTIVE 가 곧 "운영 중 = 제어 대상" 이다(`ZoneStatus` 어휘). 어휘에 술어가 없어
        # 그 뜻을 다시 재는 자리는 여기 하나다.
        assert _zone().status is ZoneStatus.ACTIVE

    def test_식별자는_스스로_만든다(self):
        assert _zone().id != _zone().id

    def test_소속_매장과_이름을_그대로_받는다(self):
        zone = _zone(name="라운지")
        assert zone.store_id == STORE_ID
        assert zone.name == "라운지"

    def test_앞뒤_공백을_턴다(self):
        # 생성과 rename 이 같은 자리에서 다듬어야 같은 이름이 경로에 따라 갈리지 않는다.
        assert _zone(name="  라운지  ").name == "라운지"

    def test_두_시각이_같은_값으로_시작한다(self):
        zone = _zone()
        assert zone.created_at == NOW
        assert zone.updated_at == NOW


class TestRename:
    def test_이름을_바꾸고_수정시각을_민다(self):
        zone = _zone()
        zone.rename("라운지", now=LATER)
        assert zone.name == "라운지"
        assert zone.updated_at == LATER

    def test_공백을_털어_비교한다(self):
        # 다듬은 값이 지금과 같으면 바뀐 것이 없다 — 조용한 no-op 이다.
        zone = _zone(name="라운지")
        zone.rename("  라운지  ", now=LATER)
        assert zone.name == "라운지"
        assert zone.updated_at == NOW

    def test_같은_이름이면_수정시각이_안_움직인다(self):
        zone = _zone(name="라운지")
        zone.rename("라운지", now=LATER)
        assert zone.updated_at == NOW

    def test_생성시각은_안_건드린다(self):
        zone = _zone()
        zone.rename("라운지", now=LATER)
        assert zone.created_at == NOW


class TestDeactivate:
    def test_운영중이면_제어_대상이다(self):
        assert _zone().is_controllable() is True

    def test_접힌_존은_제어_대상이_아니다(self):
        # 5분 틱이 이 판정으로 접힌 존을 뺀다 — 없으면 안 쓰는 공간에 IR 이 나간다.
        zone = _zone()
        zone.deactivate(now=LATER)
        assert zone.is_controllable() is False

    def test_운영중이면_접을_수_있다(self):
        assert _zone().can_deactivate() is True

    def test_이미_접혔으면_못_접는다(self):
        assert _zone(status=ZoneStatus.INACTIVE).can_deactivate() is False

    def test_접으면_상태와_수정시각이_함께_간다(self):
        zone = _zone()
        zone.deactivate(now=LATER)
        assert zone.status is ZoneStatus.INACTIVE
        assert zone.updated_at == LATER

    def test_접힌_존을_또_접어도_조용히_지나간다(self):
        # 멱등 — 더블클릭·새로고침으로 같은 요청이 두 번 와도 두 번째가 실패로 안 보인다.
        zone = _zone(status=ZoneStatus.INACTIVE)
        zone.deactivate(now=LATER)
        assert zone.status is ZoneStatus.INACTIVE
        assert zone.updated_at == NOW


class TestZoneStatus:
    def test_어휘는_두_값이다(self):
        # `ck_zones_status` 가 같은 목록을 든다 — 값을 더하면 저장 제약도 함께 고친다.
        assert {s.value for s in ZoneStatus} == {"ACTIVE", "INACTIVE"}

    def test_문자열로도_읽힌다(self):
        # StrEnum 이라 저장·응답에서 원시 문자열과 그대로 견준다.
        assert ZoneStatus.ACTIVE == "ACTIVE"
