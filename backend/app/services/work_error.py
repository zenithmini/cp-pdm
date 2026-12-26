"""工作、行事曆、加班與週報共用的錯誤（P105、P106）。"""


class TaskError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail
