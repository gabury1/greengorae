"""refresh_tokens 테이블의 ORM 매핑 (outbound 어댑터 전용).

목적: refresh_tokens 테이블 구조를 SQLAlchemy 엔티티로 선언한다.
     이 클래스는 "DB 테이블이 이렇게 생겼다"만 표현하며(컬럼·PK·기본값),
     사업 규칙은 갖지 않는다(도메인 모델 RefreshToken 이 그 역할).

⚠️ ORM 엔티티는 어댑터 밖으로 나가지 않는다. 리포지토리가 이걸 읽어
   포트 반환 타입(현재 AuthRefreshToken)으로 변환한 뒤에야 안쪽 레이어로 넘긴다.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base


class RefreshTokenOrm(Base):
    __tablename__ = "refresh_tokens"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    member_id: Mapped[UUID] = mapped_column(ForeignKey("members.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # created_at 은 DB server_default(now())로 채워지므로 앱에서 안 넣어도 됨.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
