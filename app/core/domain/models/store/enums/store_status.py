"""domain/models — store 도메인의 어휘: 매장 생애주기 상태.

`stores.status` 컬럼이 담는 값의 정본. 저장소·응답 어디서 읽든 이 어휘를 거친다.
"""

from enum import StrEnum


class StoreStatus(StrEnum):
    ONBOARDING = "ONBOARDING"  # 등록됐으나 아직 운영 전 — 신규 매장의 기본값
    ACTIVE = "ACTIVE"  # 정상 운영 중. 제어 대상
    INACTIVE = "INACTIVE"  # 일시 중지 — 되돌릴 수 있다
    ARCHIVED = "ARCHIVED"  # 보관 종료 — 되돌리지 않는다

    @property
    def is_connectable(self) -> bool:
        """이 상태의 매장이 신규 소속·연결 키를 받아도 되는가.

        준비 중(ONBOARDING)까지 허용한다 — 연결 키는 그 상태에서 발급·소비되고, 그래야 첫
        점주가 합류할 수 있다. 중지·보관 종료된 매장에는 새 사람을 붙이지 않는다.

        **술어가 enum 에 있는 이유**: 같은 판정을 엔티티(`Store`)와 읽기 모델
        (`AuthStore`) 둘 다 해야 한다. 읽기 모델에는 메서드가 없고 enum 만 있어서, 술어를
        엔티티에만 두면 읽는 쪽이 `("ACTIVE", "ONBOARDING")` 을 손으로 다시 적는다 —
        실제로 그렇게 두 벌이 됐다(2026-08-04 에 모았다).
        `AirconStatus.is_operable` · `DeviceStatus.can_receive_command` 가 같은 판례다.
        """
        return self in (StoreStatus.ACTIVE, StoreStatus.ONBOARDING)
