class InkError(Exception):
    pass


class InkConnectionError(InkError):
    pass


class InkProtocolError(InkError):
    pass


class InkAuthenticationError(InkError):
    pass


class InkRemoteError(InkError):
    def __init__(self, code: int, reason: str) -> None:
        self.code = code
        self.reason = reason
        super().__init__(f"Ink error {code}: {reason}")
