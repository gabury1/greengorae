"""domain · Service — 허브로 나갈 명령 번호를 허브마다 따로 매긴다."""

from app.core.domain.models.device.device_command import CMD_ID_MAX
from app.core.ports.external.cache import Cache
from app.core.ports.external.cache_keys import command_number_key
from app.core.ports.repositories.device_command_log_repository import DeviceCommandLogRepository

# 카운터를 잃었을 때 DB 의 최근 번호보다 이만큼 앞에서 다시 시작한다. 잃기 직전에 매겼지만 아직
# DB 에 안 들어간 번호를 넘어서려는 여유다.
SEED_GAP = 1000


class CommandNumberService:
    """번호는 1 부터 `CMD_ID_MAX`(65535) 까지 돌고 0 은 쓰지 않는다. 카운터는 캐시에 허브 MAC 마다 하나다.

    매긴 번호는 돌려놓지 않는다. 받고 나서 행을 못 넣었으면 그 번호는 비지만, 허브는 빈 번호를
    신경 쓰지 않는다. 번호는 뒤로 가지 않는다. 캐시가 카운터를 잃으면 DB 의 최근 번호보다 앞에서
    다시 시작한다(허브가 번호로 옛 명령을 거르기 때문이다).
    """

    def __init__(self, *, cache: Cache, device_command_log_repository: DeviceCommandLogRepository):
        self.cache = cache
        # 카운터를 잃었을 때 다시 시작할 자리를 읽는 곳(`latest_cmd_ids`).
        self.device_command_log_repository = device_command_log_repository

    def next(self, *, hub_mac: str) -> int:
        """그 허브의 다음 번호 하나를 준다. 명령 행을 넣는 트랜잭션에 들어가기 전에 부른다.

        1. 키가 없으면 DB 최근 번호 + `SEED_GAP` 을 넣는다. 둘이 동시에 넣어도 먼저 넣은 값 하나만 남는다
        2. 카운터를 올려 1~`CMD_ID_MAX` 로 접는다
        """
        key = command_number_key(hub_mac)
        # 1
        if not self.cache.exists(key):
            latest = self.device_command_log_repository.latest_cmd_ids([hub_mac]).get(hub_mac)
            self.cache.set_if_absent(key, latest + SEED_GAP if latest is not None else 0)
        # 2
        return fold(self.cache.incr(key))


def fold(counter_value: int) -> int:
    """카운터 값을 1~`CMD_ID_MAX` 로 접는다. 0 은 나오지 않는다."""
    return (counter_value - 1) % CMD_ID_MAX + 1
