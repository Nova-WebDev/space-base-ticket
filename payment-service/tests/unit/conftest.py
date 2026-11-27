import pytest

from tests.unit.fakes import World


@pytest.fixture
def world():
    built = World()
    yield built
    built.runner.close()
