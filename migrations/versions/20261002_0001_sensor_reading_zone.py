"""add sensor_readings.zone_id — 센서 기록을 저장 순간의 존에 매단다

Revision ID: 20261002_0001
Revises: 20260930_0001
Create Date: 2026-10-02

**왜.** `sensor_readings` 는 `node_id` 만 들고 있어서, 기록의 존·매장이 **조회하는 순간
노드가 붙어 있는 자리**로 정해진다. 노드를 다른 매장으로 옮기면 옮기기 전에 쌓인 기록까지
새 매장 기록으로 보인다. 이 마이그레이션은 저장하는 순간의 존을 기록에 적을 칸 하나와,
그 칸으로 기간을 읽을 인덱스 하나를 놓는다.

    sensor_readings.zone_id                 귀속 — 컬럼 하나. 모르면 NULL
    ix_sensor_readings_zone_measured_at     (zone_id, measured_at DESC)

**매장 칸은 따로 안 둔다.** 존은 매장을 옮기지 않는다(`zones.store_id` 가 고정이다) —
`zone_id` 하나로 매장까지 정해진다.

**NOT NULL 로 안 만든다.** 에어컨에 안 물린 센서 노드, 존에 배정 안 된 에어컨의 노드도
리딩을 보낸다. 존을 모른다고 측정값을 버리면 되찾을 길이 없다 — 그 기록은 NULL 로 저장하는
것이 **정상 상태**다.

**FK 는 NO ACTION 이다.** 존을 지울 때 이 칸을 푸는 것은 존 삭제 슬롯
(`PostgresZoneRepository.delete`)이다 — 행은 남기고 `zone_id` 만 비운다. 리딩은 측정
원본이라 지우면 되찾을 수 없고, 존이 풀려도 `node_id` 로 노드 축에서 계속 읽힌다.
CASCADE 면 존 정리 한 번에 측정 이력이 함께 사라진다.

**인덱스 정렬이 `measured_at DESC` 다.** 형제 `ix_sensor_readings_node_measured_at` 과 같은
모양이고 같은 이유다 — 기간 조회가 "최근 것부터" 읽으므로 정렬 방향이 인덱스와 같아야 별도
정렬 없이 앞머리만 읽고 끝난다.

**되채움이 있다.** 칸만 만들고 비워 두면, 존 칸으로 읽는 조회가 서는 순간 기존 기록이 화면에서
사라진다. 그래서 오늘 화면이 쓰는 매핑(`nodes.aircon_id → aircons.zone_id`) 그대로 채운다 —
에어컨에 페어링돼 있고 그 에어컨이 존에 배정된 노드의 기록만 채워지고, 나머지는 NULL 로
남는다. 지금 쌓여 있는 기록은 노드가 지금 자리에 붙은 뒤에 쌓인 것이라(옮기기 전의 기록은
운영 DB 에서 이미 지웠다) 현재 매핑이 곧 저장 당시의 존이다.

NOTE **`created_at` 을 안 건드린다.** 없던 칸이 생겨 채워진 것이지 그 리딩이 바뀐 것이
아니다(`20260814_0001` 이 `aircons.zone_id` 를 채우면서 같은 선택을 했다). 이 파일이
`tests/unit/test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS["sensor_readings"]`
에 등록돼 있는 것은 텍스트 스캐너가 `update sensor_readings` 를 보고 잡기 때문이다.

NOTE **되채움 동안 수신이 멈춘다.** 서버는 `alembic upgrade head` 가 끝난 뒤에
기동하므로(`Dockerfile` 의 CMD) 되채움이 도는 동안 리포트를 받는 프로세스가 없다. 다른
연결에서 보면, 칸을 더하는 `ALTER TABLE` 이 테이블 배타 락을 잡고 alembic 이 한
트랜잭션으로 돌려 그 락이 커밋까지 간다 — 그동안 이 테이블은 읽기도 기다린다.
작성 시점(2026-10-03) 운영 규모는 149,358행·57MB 였고 그중 되채움으로 채워지는 것은
6,629행이다(매장 둘의 페어링된 센서 노드 넷). 나머지는 지금 어느 허브·매장에도 안 붙은
노드(7~9월 시험 기기)의 기록이라 오늘도 어느 매장 조회에도 안 나오고, NULL 로 남아도
화면이 달라지지 않는다. FK 검증 스캔과 인덱스 빌드를 합쳐도 초 단위로 추정한다(잰 값 아님).

NOTE 원문 SQL 에 `%` 를 쓰지 않는다 — 드라이버 paramstyle 이 pyformat(psycopg)이라 `%` 가
자리표시자로 읽힐 수 있고, 그때 실패 모드가 "마이그레이션이 못 돈다" 다.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261002_0001"
down_revision: Union[str, None] = "20260930_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TABLE = "sensor_readings"
_COLUMN = "zone_id"
_FOREIGN_KEY = "fk_sensor_readings_zone_id_zones"
_INDEX = "ix_sensor_readings_zone_measured_at"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.Uuid(), nullable=True))
    # 되채움을 FK·인덱스보다 먼저 한다 — 인덱스를 먼저 세우면 행마다 인덱스 갱신이 붙고,
    # FK 를 먼저 걸면 행마다 참조 검사가 붙는다. 채운 뒤에 세우면 각각 한 번에 끝난다.
    # 매핑에 없는 기록(언페어 노드 · 존 없는 에어컨의 노드)은 조인에 안 걸려 NULL 로 남는다.
    op.execute(
        """
        UPDATE sensor_readings AS r
        SET zone_id = a.zone_id
        FROM nodes AS n
        JOIN aircons AS a ON a.id = n.aircon_id
        WHERE n.id = r.node_id
          AND a.zone_id IS NOT NULL
        """
    )
    op.create_foreign_key(_FOREIGN_KEY, _TABLE, "zones", [_COLUMN], ["id"])
    # 존의 기록을 최근 것부터 읽는 기간 조회가 이 인덱스를 탄다.
    op.create_index(_INDEX, _TABLE, [_COLUMN, sa.text("measured_at desc")])


def downgrade() -> None:
    # 생성 역순. 귀속은 컬럼과 함께 사라지고 리딩 행 자체는 그대로 남는다 — 다시 upgrade
    # 하면 그때의 매핑으로 되채운다. 그 사이 노드를 옮겼다면 옮기기 전 기록의 귀속은
    # 돌아오지 않는다(되채움은 저장 당시의 존이 아니라 그 시점의 매핑을 쓴다).
    op.drop_index(_INDEX, table_name=_TABLE)
    op.drop_constraint(_FOREIGN_KEY, _TABLE, type_="foreignkey")
    op.drop_column(_TABLE, _COLUMN)
