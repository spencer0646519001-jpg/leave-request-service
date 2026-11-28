"""結果 JSON 與 Markdown 摘要（EVAL-10、EVAL-12）。"""


def to_json(summary, *, git_sha: str, model: str, created_at: str) -> dict:
    raise NotImplementedError


def regressions(previous: dict, current: dict) -> list[str]:
    raise NotImplementedError


def to_markdown(summary) -> str:
    raise NotImplementedError
