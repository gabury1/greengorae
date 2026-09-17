"""create devices (기기 대장) + 배치 테이블에서 대장으로 FK — 물건과 배치를 가른다

Revision ID: 20260813_0001
Revises: 20260804_0001
Create Date: 2026-08-13

**왜.** 지금 기기 기록은 MQTT 로 붙은 것만 있다 — `announce` 가 `hubs`/`nodes` 줄을
자동 생성하므로 **창고에 있는 기기는 서버에 존재 자체가 없다.** 그래서 재고를 셀 수
없고, 등록 안 된 MAC 이 붙어도 그냥 새 줄이 생긴다. 이 마이그레이션은 **물건**(`devices`)
과 **배치**(`hubs`/`nodes`)를 가르는 판의 스키마 절반이다:

    devices        물건 — MAC 이 정하고 사람이 등록한다 (창고에 있어도 한 줄)
    hubs / nodes   배치 — 서버가 uuid 로 채번한다 (어느 매장 어느 허브 밑인가)

⚠️ **이 레포에서 첫 text PK 다.** 다른 테이블 PK 는 전부 서버 채번 uuid 인데 이 한
테이블만 자연키(MAC)를 쓴다 — 물건의 식별자를 정하는 것이 서버가 아니라 하드웨어라서다.
uuid 를 따로 채번하면 같은 물건에 이름이 둘이 되고 그 둘을 잇는 것이 결국 MAC 이다.
선례도 있다 — `runtime.command_logs.hub_id` 가 이미 MAC TEXT 다. 대가는 표기가 흔들리면
곧 깨진다는 것이고(토픽 `aabbccddee01` / DB `AA:BB:CC:DD:EE:01`), 그래서 쓰기 경로가
`MacAddress` 값객체(canonical 강제)를 지난다.

**백필 — 기존 27행을 그대로 옮긴다** (2026-08-09 프로덕션 실측):

    허브 3 · 노드 24 = MAC 27행, **전부 canonical** · **허브↔노드 MAC 겹침 0**

그래서 아래 UNION ALL 은 PK 충돌 없이 27행을 넣고, 복합 FK 를 지금 걸어도 안 깨진다.
`ON CONFLICT DO NOTHING` 을 안 쓴 이유가 그것이다 — 겹침이 있었다면 그건 조용히 넘길
사실이 아니라 이 판의 전제가 틀렸다는 뜻이므로 여기서 시끄럽게 터져야 한다.
dev seed 7개(`AA:BB:CC:DD:EE:*`)도 그대로 들어간다 — 구분 컬럼을 만들지 않는다(스키마를
늘리는 대신, 구분이 필요해지면 `note` 에 적는다).
⚠️ `firmware_version` 은 **백필하지 않는다** — 지금 값이 전부 `"unknown"` 이라 옮겨도
정보가 0이다. 대장의 이 칸은 사람이 적는 칸이고, 그게 앞으로의 정본이다.

**FK 넷 — "종류 일치"까지 DB 가 강제한다.**

    hubs.mac_address                → devices.mac_address           단일
    nodes.mac_address               → devices.mac_address           단일
    nodes (mac_address, node_type)  → devices (mac_address, device_type)   복합 · DEFERRABLE
    hubs (mac_address, device_kind) → devices (mac_address, device_type)   복합

복합 둘이 막는 것은 두 가지다 — *"devices 엔 IR 인데 nodes 엔 SENSOR"* 와 **한 MAC 이
`hubs`·`nodes` 양쪽에 들어가는 것**. 후자는 `hubs.device_kind` 가 `'HUB'` 상수 생성
컬럼이라 성립한다: 그 MAC 의 대장 종류가 `HUB` 가 아니면 허브 줄을 못 만든다.

🔴 **`nodes` 복합 FK 에만 `DEFERRABLE INITIALLY IMMEDIATE` 를 단다. 이 레포의 첫
DEFERRABLE 이다.** 용도 전환(SENSOR_NODE ↔ IR_NODE)은 같은 보드에 펌웨어만 다르므로
실제로 일어나는데, 그때 `devices` 와 `nodes` 를 한 트랜잭션에서 바꿔야 한다. 복합 FK 는
양방향으로 묶여 있어 **어느 쪽을 먼저 UPDATE 해도 그 순간 위반**이다:

    devices 를 먼저 바꾸면  →  nodes 행의 (mac, 옛 타입) 이 참조 대상을 잃는다
    nodes 를 먼저 바꾸면    →  nodes 행의 (mac, 새 타입) 이 참조 대상이 없다

`INITIALLY IMMEDIATE` 라 평소엔 지금처럼 즉시 검사하고(평상시 엄격함 무손), 전환
트랜잭션에서만 `SET CONSTRAINTS ... DEFERRED` 로 커밋 시점 검사로 미룬다. `hubs` 쪽은
`device_kind` 가 상수라 전환이 애초에 없으므로 안 단다(허브↔노드 전환은 삭제 후 재등록).

⚠️ `nodes.node_type` 은 **지우지 않는다.** 슬롯 부분 인덱스
`uq_nodes_active_aircon_type (aircon_id, node_type)` 이 그 컬럼을 쓰고, `devices` 로
옮기면 술어가 두 테이블에 걸려 부분 인덱스를 못 만든다. `devices.device_type` 이 정본,
`nodes.node_type` 은 사본이며 **복합 FK 가 사본임을 보장**한다.

**어휘 리터럴에 대하여.** 아래 CHECK 의 세 값은 도메인 `DeviceType` 이 정본이고
`orm/device.py` 가 그 enum 에서 조립한다. 여기 리터럴로 적힌 것은 마이그레이션이
**그 시점의 스냅샷**이기 때문이다 — 이 레포의 마이그레이션은 앱 코드를 import 하지
않는다(그러면 나중의 enum 변경이 과거 이력을 조용히 다시 쓴다).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260813_0001"
down_revision: Union[str, None] = "20260804_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    # ── ① 대장 테이블 ────────────────────────────────────────────────────────
    op.create_table(
        "devices",
        # 자연키 PK — 하드웨어가 정하는 식별자(위 docstring 참조).
        sa.Column("mac_address", sa.Text(), nullable=False),
        sa.Column("device_type", sa.Text(), nullable=False),
        # 지금 값이 하나도 없다. UNIQUE 지만 Postgres 는 NULL 을 여러 줄 허용한다.
        sa.Column("serial_no", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        # 사람이 적는 칸 — 펌웨어에 버전 체계가 아직 없어 데이터 0이 정상이다.
        sa.Column("firmware_version", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        # NULL = 보유 중.
        sa.Column("retired_at", ts_col(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("mac_address", name="pk_devices"),
        sa.CheckConstraint(
            "device_type IN ('HUB', 'SENSOR_NODE', 'IR_NODE')",
            name="ck_devices_device_type",
        ),
        sa.UniqueConstraint("serial_no", name="uq_devices_serial_no"),
        # 복합 FK 의 참조 대상 — mac_address 가 이미 PK 라 새로 막는 행은 없다.
        sa.UniqueConstraint("mac_address", "device_type", name="uq_devices_mac_address_device_type"),
    )

    # ── ② 백필 (27행: 허브 3 + 노드 24) ─────────────────────────────────────
    # 시각은 배치 줄의 것을 그대로 가져온다 — 물건이 대장에 없었을 뿐 그때부터 있었다.
    op.execute(
        """
        INSERT INTO devices (mac_address, device_type, created_at, updated_at)
        SELECT mac_address, 'HUB',     created_at, updated_at FROM hubs
        UNION ALL
        SELECT mac_address, node_type, created_at, updated_at FROM nodes
        """
    )

    # ── ③ 배치 → 대장 FK ────────────────────────────────────────────────────
    op.create_foreign_key(
        "fk_hubs_mac_address_devices",
        "hubs",
        "devices",
        ["mac_address"],
        ["mac_address"],
    )
    op.create_foreign_key(
        "fk_nodes_mac_address_devices",
        "nodes",
        "devices",
        ["mac_address"],
        ["mac_address"],
    )
    # 종류 일치 — 용도 전환을 위해 이것만 DEFERRABLE(위 docstring 참조).
    op.create_foreign_key(
        "fk_nodes_mac_address_node_type_devices",
        "nodes",
        "devices",
        ["mac_address", "node_type"],
        ["mac_address", "device_type"],
        deferrable=True,
        initially="IMMEDIATE",
    )

    # ── ④ 허브의 상수 생성 컬럼 + 복합 FK ───────────────────────────────────
    # 허브에는 `node_type` 같은 종류 컬럼이 없다. 상수 생성 컬럼(PG12+)을 만들어 같은
    # 모양의 복합 FK 를 걸면, 한 MAC 이 hubs·nodes 양쪽에 저장되는 것까지 막힌다.
    # GENERATED ALWAYS 라 값이 DB 소유다 — 앱은 이 칸을 쓰지도 읽지도 않는다.
    op.add_column(
        "hubs",
        sa.Column("device_kind", sa.Text(), sa.Computed("'HUB'", persisted=True), nullable=False),
    )
    op.create_foreign_key(
        "fk_hubs_mac_address_device_kind_devices",
        "hubs",
        "devices",
        ["mac_address", "device_kind"],
        ["mac_address", "device_type"],
    )


def downgrade() -> None:
    # 생성 역순. 대장을 지우면 백필 27행도 함께 사라진다 — 원본은 `hubs`/`nodes` 에
    # 그대로 남아 있으므로 다시 upgrade 하면 같은 27행이 복원된다(정보 손실 없음).
    op.drop_constraint("fk_hubs_mac_address_device_kind_devices", "hubs", type_="foreignkey")
    op.drop_column("hubs", "device_kind")
    op.drop_constraint("fk_nodes_mac_address_node_type_devices", "nodes", type_="foreignkey")
    op.drop_constraint("fk_nodes_mac_address_devices", "nodes", type_="foreignkey")
    op.drop_constraint("fk_hubs_mac_address_devices", "hubs", type_="foreignkey")
    op.drop_table("devices")
