"""ORM 파운데이션 패키지 (O0-4).

이 패키지(`app.core.adapters.outbound.persistence.orm`)는 SQLAlchemy 2.0 declarative
엔티티가 사는 곳이다 — outbound 어댑터 내부 구현 디테일이며, 포트/도메인/
inbound 어디서도 이 패키지를 import하지 않는다(07-ORM-전환-설계.md §4-2).

O0-4 시점에는 공통 `Base`(base.py)만 존재한다. 테이블별 declarative 모델은
O1(work_order)부터 슬라이스 단위로 이 패키지에 추가된다.
"""
