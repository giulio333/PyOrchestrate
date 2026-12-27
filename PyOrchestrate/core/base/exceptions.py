class NonRecoverableException(Exception):
    """Exception raised by an Agent to say that trying again is useless.

    Like any exception, it fails the attempt. A Job then makes no further
    attempt, however many it has left; `run_job` still runs it again. A
    Deployment replaces the replica as it does after any failure.
    """

    def __init__(self, message: str) -> None:
        """Initialize the NonRecoverableException exception.

        Args:
            message (str): The message to be displayed when the exception is raised.
        """
        super().__init__(message)
