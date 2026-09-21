"""domain · Enum — 매장 역할."""

from enum import StrEnum


class StoreRole(StrEnum):
    OWNER = "owner"  # 매장 주인. 매장당 최소 1명이어야 한다(마지막 owner 방어는 도메인 서비스가 진다)
    MANAGER = "manager"  # 운영 관리자
    STAFF = "staff"  # 매장 직원
    VIEWER = "viewer"  # 조회만
