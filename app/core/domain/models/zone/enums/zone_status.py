"""domain · Enum — 존 생애주기 상태.

매장 안의 한 공간(존)이 지금 제어 대상인지를 가르는 어휘. `zones.status` 컬럼이 담는 값의
정본이고, 저장소·응답 어디서 읽든 이 어휘를 거친다.

- 두 값뿐이다 — `ACTIVE` 운영 중 / `INACTIVE` 접힘. `AirconStatus` 와 같은 두 글자를 쓰되
  `MAINTENANCE` 는 안 받는다: 점검은 장비 한 대의 사정이고 공간에는 대응하는 사실이 없다.
- 저장 제약과 짝이다 — `ck_zones_status` 가 같은 두 값을 들고 있다(`ck_stores_status`·
  `ck_aircons_status` 와 같은 자리). **값을 더하거나 빼면 어휘와 저장 제약 두 곳을 함께
  고친다** — 여기만 고치면 새 값이 저장에서 거부되고, 저장 제약만 고치면 코드가 못 읽는
  값이 행에 저장된다. 그 CHECK 는 스키마 슬라이스에서 이 어휘를 받아 쓴다(문자열 리터럴로
  다시 적지 않는다).
- "이 상태에서 저 상태로 갈 수 있나"는 여기가 아니라 엔티티(`Zone.can_deactivate`)가 진다.
- **술어를 하나도 안 얹는다.** 형제 어휘(`StoreStatus.is_controllable`·
  `AirconStatus.is_operable`)가 술어를 드는 것은 조인 투영이 상태 **문자열**만 실어 와
  엔티티를 세울 수단이 없기 때문인데, 존 갈래에는 그 사정이 없다 — 조회 투영
  `ZoneWithAirconsView.zone` 이 `Zone` 엔티티를 통째로 들고 온다(`ports/contracts/zone.py`).
  그래서 판정이 필요한 자리는 어디든 엔티티 메서드를 부를 수 있고, 어휘에 술어를 두면
  같은 판정이 두 자리에 갈린다. 접힌 존을 목록에서 빼려는 읽는 쪽은 `status` 로 견준다
  (`ListZonesUsecase.execute` Returns 절).
"""

from enum import StrEnum


class ZoneStatus(StrEnum):
    ACTIVE = "ACTIVE"  # 운영 중 — 제어 대상
    INACTIVE = "INACTIVE"  # 접힌 존 — 되돌릴 수 있다
