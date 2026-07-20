"""시각 유틸 (크로스커팅).

현재 UTC 시각을 반환하는 단일 진입점. 코드가 datetime.now 를 직접 부르지 않고
이걸 거치게 해서, usecase 의 clock 주입 기본값으로 쓰거나 테스트에서 시각을
고정(monkeypatch)할 여지를 남긴다.

앱 전역 관심사이므로 특정 도메인(auth 등) 파일이 아니라 common 에 둔다.
"""

from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)
