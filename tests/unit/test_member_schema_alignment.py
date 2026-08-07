"""도메인 엔티티와 저장 매핑이 짝인지 확인한다 — Member ↔ MemberRow.

Entity 부품 §7: *"저장 매핑과 짝이다. 한쪽만 바꾸면 어긋난다."* 한쪽에 필드를 더하고 다른
쪽을 두면 저장·복원 중 한 방향이 조용히 빠진다.

null 허용 여부(엔티티 Optional ↔ DB nullable) 정합은 `test_orm_conventions.py` 의
`test_optional_fields_match_nullable_columns` 가 `_CANON_1TO1_ADAPTERS` 등록부로
어댑터 12개 전부(Member 포함)를 잰다 — Member 전용 검사는 그쪽으로 옮겨 여기서는 걷었다.
"""

from __future__ import annotations

import typing

from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.domain.models.member.member import Member


def _accepts_none(annotation) -> bool:
    """이 타입이 None을 값으로 받아들이는가(`Optional[X]` 여부)."""
    return type(None) in typing.get_args(annotation)


def _entity_optionality() -> dict[str, bool]:
    return {name: _accepts_none(field.annotation) for name, field in Member.model_fields.items()}


def _column_nullability() -> dict[str, bool]:
    return {column.name: column.nullable for column in MemberRow.__table__.columns}


def test_entity_and_row_cover_the_same_fields():
    """한쪽에만 있는 필드는 저장 또는 복원 중 한 방향이 통째로 빠졌다는 뜻이다."""
    entity, row = set(_entity_optionality()), set(_column_nullability())

    assert entity - row == set(), f"엔티티에만 있는 필드(저장이 안 된다): {sorted(entity - row)}"
    assert row - entity == set(), f"테이블에만 있는 컬럼(복원이 안 된다): {sorted(row - entity)}"
