"""domain · Enum — 매장 생애주기 상태.

매장 한 곳이 지금 어느 단계에 있는지를 가르는 어휘. `stores.status` 컬럼이 담는 값의
정본이고, 저장소·응답 어디서 읽든 이 어휘를 거친다.

- 준비 중(ONBOARDING)에서 출발해 운영 중·중지를 오가고, 보관 종료(ARCHIVED)가 종착이다.
  "이 상태에서 저 상태로 갈 수 있나"는 여기가 아니라 엔티티(`Store.can_activate` 등)가 진다.
- 저장 제약과 짝이다 — `ck_stores_status`(어댑터 `persistence/orm/store.py`)가 같은 네 값을
  들고 있다. 값을 더하거나 빼면 두 곳을 함께 고친다.
- 두 술어(`is_controllable`·`is_connectable`)를 어휘가 진다. 이유는 각 술어 docstring에 있다.
"""

from enum import StrEnum


class StoreStatus(StrEnum):
    ONBOARDING = "ONBOARDING"  # 등록됐으나 아직 운영 전 — 신규 매장의 기본값
    ACTIVE = "ACTIVE"  # 정상 운영 중. 제어 대상
    INACTIVE = "INACTIVE"  # 일시 중지 — 되돌릴 수 있다
    ARCHIVED = "ARCHIVED"  # 보관 종료 — 되돌리지 않는다

    @property
    def is_controllable(self) -> bool:
        """이 상태의 매장을 자동제어가 건드려도 되는가.

        운영 중(ACTIVE)만 제어한다 — 준비 중인 매장은 설치가 안 끝나 켜고 끄면 안 되고,
        중지·보관 종료된 매장은 제어 대상이 아니다. `is_connectable` 이 ONBOARDING 을
        허용하는 것과 갈리는 자리다(사람은 준비 중에 붙지만 제어는 안 붙는다).

        **술어가 enum 에 있는 이유**는 `is_connectable` 과 같다 — 같은 판정을 엔티티
        (`Store`)와 집계 투영(`StoreStatusSnapshotView.store_status`, 원시 문자열) 둘 다
        해야 한다. 투영에는 엔티티를 세울 수단이 없어 술어를 엔티티에만 두면 읽는 쪽이
        `!= "ACTIVE"` 를 손으로 적는다 — 실제로 그래서 모바일 홈이 두 벌째였다.
        """
        return self is StoreStatus.ACTIVE

    @property
    def is_connectable(self) -> bool:
        """이 상태의 매장이 신규 소속·연결 키를 받아도 되는가.

        준비 중(ONBOARDING)까지 허용한다 — 연결 키는 그 상태에서 발급·소비되고, 그래야 첫
        점주가 합류할 수 있다. 중지·보관 종료된 매장에는 새 사람을 붙이지 않는다.

        **술어가 enum 에 있는 이유**: 같은 판정을 엔티티(`Store`)와 읽기 모델
        (`SessionStoreView`) 둘 다 해야 한다. 읽기 모델에는 메서드가 없고 enum 만 있어서, 술어를
        엔티티에만 두면 읽는 쪽이 `("ACTIVE", "ONBOARDING")` 을 손으로 다시 적는다 —
        실제로 그렇게 두 벌이 났던 자리다.
        `AirconStatus.is_operable` · `DeviceStatus.can_receive_command` 가 같은 판례다.
        """
        return self in (StoreStatus.ACTIVE, StoreStatus.ONBOARDING)
