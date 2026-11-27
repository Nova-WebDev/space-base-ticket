import uuid
from abc import ABC, abstractmethod


class IdGenerator(ABC):
    @abstractmethod
    def new_id(self) -> str: ...


class UuidGenerator(IdGenerator):
    def new_id(self) -> str:
        return str(uuid.uuid7())


def is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True
