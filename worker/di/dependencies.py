from fastapi import Request

from di.container import Container


def get_container(request: Request) -> Container:
    return request.app.state.container
