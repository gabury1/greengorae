"""domain · Enum — 존 생애주기 상태.

매장 안의 한 공간(존)이 지금 제어 대상인지를 가르는 어휘. `zones.status` 컬럼이 담는 값의
정본이고, 저장소·응답 어디서 읽든 이 어휘를 거친다.

- 두 값뿐이다 — `ACTIVE` 운영 중 / `INACTIVE` 접힘. `AirconStatus` 와 같은 두 글자를 쓰되
  `MAINTENANCE` 는 안 받는다: 점검은 장비 한 대의 사정이고 공간에는 대응하는 사실이 없다.
- 저장 제약과 짝이다 — `ck_zones_status` 가 같은 두 값을 들고 있다(`ck_stores_status`·
  `ck_aircons_status` 와 같은 자리). **값을 더하거나 빼면 어휘와 저장 제약 두 곳을 함께
  고친다** — 여기만 고치면 새 값이 저장에서 거부되고, 저장 제약만 고치면 코드가 못 읽는
  값이 행에 앉는다. 그 CHECK 는 스키마 슬라이스에서 이 어휘를 받아 쓴다(문자열 리터럴로
  다시 적지 않는다).
- "이 상태에서 저 상태로 갈 수 있나"는 여기가 아니라 엔티티(`Zone.can_deactivate`)가 진다.
"""

from enum import StrEnum


class ZoneStatus(StrEnum):
    ACTIVE = "ACTIVE"  # 운영 중 — 제어 대상
    INACTIVE = "INACTIVE"  # 접힌 존 — 되돌릴 수 있다

    @property
    def is_controllable(self) -> bool:
        """이 상태의 존을 자동제어가 건드려도 되는가.

        운영 중(ACTIVE)만 제어한다 — 접힌 존은 매장이 더 이상 그 공간을 단위로 쓰지 않겠다고
        말한 것이라, 소속 에어컨이 살아 있어도 존 이름으로는 명령을 펴지 않는다.

        **술어가 enum 에 있는 이유**는 `StoreStatus.is_controllable`·`AirconStatus.is_operable`
        과 같다 — 같은 판정을 엔티티(`Zone`)와 조인 투영 둘 다 해야 한다. 투영은 상태 문자열만
        실어 오므로 엔티티를 세울 수단이 없고, 술어를 엔티티에만 두면 읽는 쪽이
        `== "ACTIVE"` 를 손으로 적는다 — 그래서 같은 판정이 두 벌씩 났던 자리다.
        """
        return self is ZoneStatus.ACTIVE
