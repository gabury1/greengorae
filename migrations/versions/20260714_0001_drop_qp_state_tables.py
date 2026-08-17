"""drop qp/rule 상태저장 테이블 (qp 삭제 작업, TG-222)

Revision ID: 20260714_0001
Revises: 20260711_0001
Create Date: 2026-07-14

qp 제어 알고리즘·프로빙·자동제어 스케줄러·rule 실행부(orchestration) 전면 삭제에 따라
그 상태저장 테이블 3개를 drop한다. 은수 결정(2026-07-14): 세 테이블 다 drop —
스키마·코드는 git 히스토리에 남아 재작성 때 참고 가능하므로 영구 손실은 데이터뿐.

대상:
- controller_state_snapshots (20260620_0001) — qp state append-only. 운영 적용됨(추정).
- rule_control_state (20260711_0001, 직전 head) — rule 상태 1행/매장. 적용 여부 확인 필요(추정).
- aircon_zone_influence (20260705_0001) — W 구조 seed. 파일 헤더에 [미적용] 명시 →
  운영 미적용 가능성 높음. 존재 여부와 무관하게 안전하도록 IF EXISTS로 처리.

세 테이블 상호 FK 없음 → drop 순서 무관. 전부 stores.id를 참조하는 자식 테이블.

★ 운영 배포 시 주의 (이 마이그레이션 파일 작성만 하고 실행은 하지 않음 — 작업 지시서 §5 규칙):
  controller_state_snapshots·rule_control_state는 drop 직전 `pg_dump -t <table>` 백업 필수.
  aircon_zone_influence는 미적용 표식이라 백업 불필요.

control_overrides(§7 안전목록, 유지 대상) 자체는 건드리지 않지만, kind CHECK 제약과
active-axis partial unique index에서 'probe' 축 계약만 제거한다(§4-4) — 앱 레벨에서
CreateOverrideRequest.kind Literal이 이미 off/on/setpoint로 좁혀졌으므로(커밋3·5)
DB 계약도 맞춘다. 20260703_0001(생성 마이그레이션)도 파일 헤더에 [미적용] 표식이 있어
프로덕션 적용 여부가 불확실하므로, `IF EXISTS`/`to_regclass` 가드로 적용·미적용 두
환경 모두에서 안전하게 동작하도록 작성한다(인플레이스 수정 대신 신규 마이그레이션에서
드롭 후 재생성 — 이미 적용된 환경과 어긋날 위험을 피함).
"""
from typing import Sequence, Union

from alembic import op


revision: str = "20260714_0001"
down_revision: Union[str, None] = "20260711_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── qp/rule 상태저장 테이블 3개 drop (IF EXISTS — 미적용 환경도 안전) ──────────
    op.execute("DROP TABLE IF EXISTS controller_state_snapshots")
    op.execute("DROP TABLE IF EXISTS rule_control_state")
    op.execute("DROP TABLE IF EXISTS aircon_zone_influence")

    # ── control_overrides: kind 계약에서 'probe' 제거 (§4-4) ──────────────────
    # 테이블/제약이 없으면(20260703_0001 미적용 환경) 아래 ALTER는 조용히 no-op.
    op.execute(
        "ALTER TABLE IF EXISTS control_overrides "
        "DROP CONSTRAINT IF EXISTS ck_control_overrides_kind"
    )
    # ⚠️ **계약에서 뺀 값이 데이터에 남아 있으면 아래 CHECK 가 못 붙는다.**
    # 이 파일의 가드(`IF EXISTS`·`to_regclass`)는 **테이블 부재**만 막았지 **행**은 안 봤다.
    # 2026-08-13 프로덕션 배포에서 정확히 그 자리가 터졌다:
    #
    #     CheckViolation: check constraint "ck_control_overrides_kind" ... is violated by some row
    #
    # 프로덕션에 `kind='probe'` 4행이 있었다(2026-07-07~09, probe 기능이 살아 있던 시기).
    # CI 는 빈 DB 에서 마이그레이션을 돌리므로 그 행이 없어 초록이었다 — 빈 DB 통과는
    # "적용된 DB 에서도 통과"를 뜻하지 않는다.
    #
    # 지우는 것이 맞는 이유: probe 는 이 판에서 철거된 개념이고(§4-4), 남은 행은 그 시절의
    # 잔해다. 그리고 이 테이블 자체가 네 판 뒤 `20260727_0001` 에서 드롭된다 — 여기서
    # 살려 봐야 곧 사라진다. (배포 전 덤프: `tempio-predeploy-20260813.sql.gz`)
    # `DELETE` 에는 `IF EXISTS` 가 없다 — 테이블 부재 환경(20260703_0001 미적용)에서
    # 터지지 않게 아래 인덱스 재생성과 같은 `to_regclass` 가드를 쓴다.
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.control_overrides') IS NOT NULL THEN
                DELETE FROM control_overrides
                WHERE kind IS NOT NULL AND kind NOT IN ('off', 'on', 'setpoint');
            END IF;
        END $$;
        """
    )
    op.execute(
        "ALTER TABLE IF EXISTS control_overrides "
        "ADD CONSTRAINT ck_control_overrides_kind "
        "CHECK (kind IN ('off', 'on', 'setpoint'))"
    )

    # active-axis partial unique index 재생성 (probe→'P' 축 제거).
    # 테이블 존재 여부를 to_regclass로 확인 후에만 CREATE INDEX 실행.
    op.execute("DROP INDEX IF EXISTS uq_control_overrides_store_axis_active")
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.control_overrides') IS NOT NULL THEN
                EXECUTE '
                    CREATE UNIQUE INDEX uq_control_overrides_store_axis_active
                    ON control_overrides (
                        store_id,
                        (CASE kind
                            WHEN ''off''      THEN ''A''
                            WHEN ''on''       THEN ''A''
                            WHEN ''setpoint'' THEN ''B''
                            ELSE NULL
                        END)
                    )
                    WHERE status = ''active''
                ';
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    # 단방향 정리 — qp/rule 상태 테이블 원복은 지원하지 않는다(재작성 시 상태 스키마를
    # 새로 설계할 예정이라 구 스키마 복원은 무의미). control_overrides CHECK/index도
    # 마찬가지로 원복하지 않는다.
    pass
