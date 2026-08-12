"""members.phone 을 `Phone` 값객체 표기로 접는다 — 표기 두 벌을 하나로

**왜.** 저장된 번호와 화면에 보이는 번호가 달라서, 사용자가 자기 눈에 보이는 번호로
검색하면 **0건**이 나왔다. `Phone` 값객체가 읽을 때 `+82` 를 `0` 으로 접어 화면에 싣는데,
목록 검색 `LIKE` 는 저장 원문에 걸리기 때문이다.

  저장  +821055551996
  화면  01055551996      ← 사용자가 보고 치는 값
  검색  LIKE '%01055551996%'  →  0건

**누수가 아니라 유물이다.** 그 행은 2026-07-14 에 생겼고 `Phone` 값객체는 2026-07-28 에
도입됐다(`1cc057c`). 그 뒤 쓰기 경로는 전부 값객체를 거치므로(`postgres_member_repository`
가 `member.phone.value` 를 쓴다) 새로 어긋난 값이 들어오지는 않는다. `scripts/`·`migrations/`
어디에도 phone 을 raw 로 쓰는 자리가 없다는 것도 확인했다.

**프로덕션 실측(2026-08-04)**: 회원 7명 중 phone 이 있는 행 1개, 그 1개가 `+821055551996`.

⚠️ **되돌리기는 없다.** `downgrade` 를 비워 둔 이유는 `0107…` 과 `+82107…` 가 **같은 번호의
두 표기**여서다 — 되돌린다는 것은 정보를 되살리는 일이 아니라 어긋남을 다시 만드는 일이다.
(형식상 결정적 변환이라 되돌릴 수는 있으나, 그럴 이유가 없다.)

**여기 적은 정규화는 값객체 규칙의 일회성 스냅샷이다.** 살아 있는 두 번째 소유자가 아니다 —
앞으로의 정규화는 `Phone._normalize` 하나가 진다. SQL 로 검색 컬럼을 접는 대신 저장을 고친
이유가 그것이다.
"""

from alembic import op

revision = "20260804_0001"
down_revision = "20260803_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # `Phone._normalize` 와 같은 순서로 접는다 — 구분자 제거 후 `+82` 를 `0` 으로.
    # 값이 이미 정규 표기면 두 치환 다 no-op 이라 몇 번 돌려도 결과가 같다.
    op.execute(
        r"""
        UPDATE members
           SET phone = regexp_replace(regexp_replace(phone, '[\s\-()]', '', 'g'), '^\+82', '0')
         WHERE phone IS NOT NULL
           AND phone <> regexp_replace(regexp_replace(phone, '[\s\-()]', '', 'g'), '^\+82', '0')
        """
    )


def downgrade() -> None:
    # 되돌리지 않는다 — 위 docstring 참조. 같은 번호의 두 표기 중 하나를 고른 것이라
    # 되돌림은 복구가 아니라 어긋남의 재생산이다.
    pass
