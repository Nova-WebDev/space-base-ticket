from fastapi import Header, Request

from di.container import Container
from reservation.core.errors.errors import UserRequired

MAX_USER_ID_LENGTH = 200


def get_container(request: Request) -> Container:
    return request.app.state.container


def current_user_id(x_user_id: str | None = Header(default=None)) -> str:
    user_id = (x_user_id or "").strip()
    if not user_id or len(user_id) > MAX_USER_ID_LENGTH:
        raise UserRequired()
    return user_id
