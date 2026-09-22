"""zone 어댑터 두 갈래가 함께 쓰는 행→엔티티 변환기."""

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
