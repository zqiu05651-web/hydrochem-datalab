"""Explicit failures: an unpublished candidate is never an ordinary success."""


class ApplicationError(Exception):
    pass


class ValidationError(ApplicationError, ValueError):
    pass


class ProjectBusyError(ApplicationError):
    pass


class StaleRevisionError(ApplicationError):
    pass


class ProjectBlockedError(ApplicationError):
    pass


class PublicationError(ProjectBlockedError):
    def __init__(self, phase, original_error, *, business_error=None, lock_error=None):
        self.phase = phase
        self.original_error = original_error
        self.business_error = business_error
        self.lock_error = lock_error
        super().__init__(f"候选版本未发布；阶段：{phase}。已禁止写入，需人工核查。")
