"""domain/models — store 도메인의 어휘: 매장 생애주기 상태.

`stores.status` 컬럼이 담는 값의 정본. 저장소·응답 어디서 읽든 이 어휘를 거친다.
"""

from enum import StrEnum


class StoreStatus(StrEnum):
    ONBOARDING = "ONBOARDING"  # 등록됐으나 아직 운영 전 — 신규 매장의 기본값
    ACTIVE = "ACTIVE"  # 정상 운영 중. 제어 대상
    INACTIVE = "INACTIVE"  # 일시 중지 — 되돌릴 수 있다
    ARCHIVED = "ARCHIVED"  # 보관 종료 — 되돌리지 않는다
