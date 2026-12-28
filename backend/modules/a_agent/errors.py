from .schemas import Error


class KnowledgeError(Exception):
    """HTTP-independent domain failure, with a ready-to-serialize error body."""

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        request_id: str,
        field: str | None = None,
        *,
        retryable: bool | None = None,
    ):
        super().__init__(message)
        self.status_code = status
        self.error = Error(
            code=code,
            message=message,
            request_id=request_id,
            retryable=status == 503 if retryable is None else retryable,
            **({"field": field} if field else {}),
        )

    def to_error(self) -> Error:
        return self.error


def unavailable(request_id: str, dependency: str) -> KnowledgeError:
    return KnowledgeError(503, "UNAVAILABLE", f"{dependency}暂不可用，请稍后重试", request_id)


def stale(request_id: str) -> KnowledgeError:
    return KnowledgeError(409, "STALE_REVISION", "任务已被更新，请读取最新修订号", request_id)
