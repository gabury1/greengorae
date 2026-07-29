"""domain/models — member 도메인의 어휘: 매장에서의 역할.

`memberships.store_role` 컬럼이 담는 값의 정본. 회원이 어느 매장에서 무엇을 할 수 있는지를
가르는 라벨이며, 저장소·응답 어디서 읽든 이 어휘를 거친다.

- **위계가 없다.** owner 가 manager 보다 "높다"는 판정은 코드 어디에도 없다 — 역할은 순서가
  아니라 이름이다. 승격·강등이라는 말은 쓰지만 방향을 가려 허용하는 규칙은 없다.
- 저장 제약과 짝이다 — `ck_memberships_store_role` CheckConstraint 가 같은 목록을 들고 있다.
  값을 더하거나 지우려면 두 곳을 함께 고친다. 한쪽만 고치면 그 값을 처음 저장하는 순간까지
  아무도 모른다.
- ⚠️ 값이 소문자다. 같은 레포의 `StoreStatus` 는 대문자라 표기 규칙이 갈려 있는데, 저장된
  값이 그러하므로 여기서 맞추지 않는다(값을 바꾸면 저장된 것을 못 읽는다).
"""

from enum import StrEnum


class StoreRole(StrEnum):
    OWNER = "owner"  # 매장 주인. 매장당 최소 1명이어야 한다(마지막 owner 방어는 도메인 서비스가 진다)
    MANAGER = "manager"  # 운영 관리자
    STAFF = "staff"  # 매장 직원
    VIEWER = "viewer"  # 조회만
