"""도메인 엔티티와 저장 매핑이 짝인지 확인한다 — Member ↔ MemberRow.

Entity 부품 §7: *"저장 매핑과 짝이다. 한쪽만 바꾸면 어긋난다."* 한쪽에 필드를 더하고 다른
쪽을 두면 저장·복원 중 한 방향이 조용히 빠진다.

특히 위험한 건 **null 허용 여부**다. 두 벌이 어긋나면 코드를 읽어선 안 보이고, 특정 데이터를
만나야 런타임에 터진다:

  엔티티 Optional · DB NOT NULL  →  저장할 때 IntegrityError
  엔티티 필수     · DB nullable  →  옛 행에 null이 있으면 복원 시 ValidationError

CHECK 제약은 도메인 enum에서 만들어 정의를 하나로 모을 수 있었지만(`orm/member.py`),
null 허용은 그렇게 못 한다 — 도메인이 "이 값은 없을 수 있다"를 정하고 스키마는 그걸 따르는,
별개의 두 선언이기 때문이다. 그래서 합치는 대신 **어긋나면 실패하게** 한다.

⚠️ 이 테스트가 깨졌다면 둘 중 하나만 고쳐선 안 된다. 어느 쪽이 옳은지 먼저 정하고 양쪽을 맞춘다.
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


def test_optional_fields_match_nullable_columns():
    """엔티티가 None을 허용하는 필드와 DB가 null을 허용하는 컬럼이 정확히 같아야 한다."""
    entity, row = _entity_optionality(), _column_nullability()

    mismatched = {
        name: {"엔티티_None허용": entity[name], "DB_nullable": row[name]}
        for name in entity.keys() & row.keys()
        if entity[name] != row[name]
    }

    assert mismatched == {}, f"null 허용이 어긋난 필드: {mismatched}"
