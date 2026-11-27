from app.kernel.errors import DomainError


class InvalidShowtime(DomainError):
    status_code = 400
    code = "INVALID_SHOWTIME"


class ShowtimeNotFound(DomainError):
    status_code = 404
    code = "SHOWTIME_NOT_FOUND"

    def __init__(self, showtime_id: str):
        super().__init__("showtime not found", {"showtime_id": showtime_id})


class ShowtimeAlreadyLoading(DomainError):
    status_code = 409
    code = "SHOWTIME_ALREADY_LOADING"

    def __init__(self, showtime_id: str, status: str):
        super().__init__("showtime sale is already loading or open", {"showtime_id": showtime_id, "status": status})


class LoaderConflict(Exception):
    pass
