"""zone 어댑터 두 갈래가 함께 쓰는 행→엔티티 변환기.

정본 저장소(`postgres_zone_repository.py`)와 조회 구현(`postgres_zone_queries.py`)이 파일
단위로 갈라져 서로를 import 할 수 없다 — import-linter 독립성 계약이 파일 단위라, 한쪽이
다른 쪽의 private 헬퍼를 부르면 그 계약이 무의미해진다. 두 갈래가 같은 행 모양(`zones`)을
같은 엔티티로 세우므로 그 변환만 여기로 끌어올린다 — `device_row_converters.py`·
`row_converters.py`·`membership_helpers.py` 와 같은 선례다.
`postgres_` 접두사가 없는 파일이라 래칫·독립성 계약 어디에도 걸리지 않는다.

**처음부터 `support/` 다.** 저장소에 private 헬퍼로 두었다가 조회가 생길 때 옮기는 순서를
안 밟는 이유는, 그 사이에 조회 쪽이 자기 사본을 하나 더 세우는 것이 실제로 일어나기
때문이다(그때 두 사본은 조용히 갈린다 — 컬럼이 하나 늘어도 한쪽만 안다).

**표시 변환기(`to_displayed_*`)가 없다.** `zones` 에는 `last_seen_at` 이 없어 lazy 판정으로
갈릴 값 자체가 없다 — `to_device` 가 표시 짝을 안 가진 것과 같은 근거다. 상태로 하는 판정은
전부 엔티티(`Zone.can_deactivate`·`Zone.can_activate`)가 지고, 여기서는 저장값을 그대로
세운다.
"""

from __future__ import annotations

from sqlalchemy.engine import RowMapping

from app.core.domain.models.zone.zone import Zone


def to_zone(row: RowMapping) -> Zone:
    """행 → `Zone` **정본 복원**. `status` 는 DB 저장값 그대로다.

    관용 강하를 하지 않는다 — 저장된 값이 `ZoneStatus` 어휘를 벗어났다면 그것은 복원
    실패로 시끄럽게 터져야 한다. 여기서 기본값으로 접으면 U 슬롯의 통짜 UPDATE 가 그
    접힌 값을 되써서 DB 에 굳는다(`to_hub`/`to_node` 가 표시 판정을 안 태우는 것과 같은
    근거). 실제로 그 값이 저장될 수 있는지는 `ck_zones_status` 가 따로 막는다.
    """
    return Zone(
        id=row["id"],
        store_id=row["store_id"],
        name=row["name"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )
