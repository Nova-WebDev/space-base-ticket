from abc import ABC, abstractmethod


class Sleeper(ABC):
    @abstractmethod
    async def sleep(self, seconds: float) -> None: ...
