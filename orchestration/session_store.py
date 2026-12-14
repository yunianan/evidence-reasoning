from copy import deepcopy

from orchestration.schemas import PipelineSession


class PipelineSessionStore:
    """编排器处理当前请求时使用的会话对象。"""

    def __init__(self) -> None:
        self._sessions: dict[str, PipelineSession] = {}

    def create(self, session: PipelineSession) -> None:
        if session.session_id in self._sessions:
            raise ValueError(f"编排会话已存在：{session.session_id}")
        self._sessions[session.session_id] = session

    def get(self, session_id: str) -> PipelineSession:
        try:
            return self._sessions[session_id]
        except KeyError as exc:
            raise KeyError(f"编排会话不存在：{session_id}") from exc

    def snapshot(self, session_id: str) -> PipelineSession:
        return deepcopy(self.get(session_id))

    def discard(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)
