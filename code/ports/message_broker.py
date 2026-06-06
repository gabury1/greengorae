from abc import ABC, abstractmethod

from ports.models import CommandEnvelope


class CommandPublisher(ABC):
    @abstractmethod
    async def connect(self) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    async def publish_commands(self, envelope: CommandEnvelope) -> None: ...
