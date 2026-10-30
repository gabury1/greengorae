"""sensor_readings 에 (node_id, measured_at) 유니크 인덱스를 건다

Revision ID: 20261030_0001
Revises: 20261020_0001
Create Date: 2026-10-30

**왜.** 저장 워커는 큐에서 꺼낸 통을 DB 에 넣은 뒤에 지운다. 그 사이에 죽으면 큐가 같은 통을
다시 주고, 같은 보고가 한 번 더 들어온다. 측정 시각은 수신 워커가 받은 시각이라 다시 와도
같으므로, 이 키에 걸린 행은 저장소가 `ON CONFLICT DO NOTHING` 으로 버린다.

    uq_sensor_readings_node_measured_at   (node_id, measured_at)  UNIQUE

- 판 문서: `2단계 — 저장 워커` ④ · W1 · W2.
- 정리 단계가 없다. 운영에 정확히 겹치는 (node_id, measured_at) 이 0 묶음이다(2026-10-30 실측).
  겹치는 행이 있으면 빌드가 실패하고 인덱스가 `INVALID` 로 남는다 — 그때는 지우고 겹친 행을
  먼저 정리한다.
- 기존 `ix_sensor_readings_node_measured_at` 은 그대로 둔다. 최신값 조회가 그 인덱스의
  `measured_at desc, id desc` 정렬을 쓴다(`20261019_0001`).

**`CONCURRENTLY` · `IF NOT EXISTS` 로 건다.** 까닭은 `20261019_0001` 과 같다 — 빌드 중
쓰기를 막지 않고, 끊겨도 다시 돌 수 있다.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20261030_0001"
down_revision: Union[str, None] = "20261020_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_DEDUPE_INDEX = "uq_sensor_readings_node_measured_at"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _DEDUPE_INDEX,
            "sensor_readings",
            ["node_id", "measured_at"],
            unique=True,
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            _DEDUPE_INDEX, table_name="sensor_readings", postgresql_concurrently=True, if_exists=True
        )
