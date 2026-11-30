"""DB 준비 확인(outbound) 포트 정의. 지금 DB 에 닿는지를 짧은 시간 안에 묻는다."""

from typing import Protocol


class DatabaseReadiness(Protocol):
    def ping(self) -> None:
        """DB 에 한 번 닿아 본다. 구현이 정한 시간 제한 안에 끝난다.

        Raises:
            닿지 못했거나 시간 제한을 넘기면 예외. 종류는 구현의 것 그대로다(`TimeoutError` · DB 드라이버 예외).
        """
        ...
