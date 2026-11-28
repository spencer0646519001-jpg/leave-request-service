"""評估 CLI（spec §8 M7）。

    # 歸因層：gold_parse 餵確定性流程，應為 100%，不需要 LLM
    uv run python -m eval.run_eval --split dev --layer attribution

    # Parser 層 + 端到端：真實 LLM（LLM_PROVIDER=openai_compat，見 .env.example），每筆 3 次
    uv run python -m eval.run_eval --split dev --runs 3 --baseline eval/results/<上次>.json

結果寫到 eval/results/（JSON + Markdown），摘要印到 stdout。
不安全核准或資料庫完整性失敗 > 0 時 exit code 為 1（EVAL-02、EVAL-13）；設定錯誤為 2。
"""

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from pathlib import Path

from app.adapters.fakes.parser import FakeParser
from app.bootstrap import build_parser
from app.config import ConfigError, LLMProvider, load_config
from app.domain.dates import TAIPEI
from eval.dataset import CASES_DIR, load_cases
from eval.metrics import evaluate
from eval.report import regressions, to_json, to_markdown

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def dirty_paths(porcelain: str) -> list[str]:
    """EVAL-15：`git status --porcelain` 的輸出中，eval/results/ 以外有改動的路徑。"""
    raise NotImplementedError


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    *,
    cases_dir: Path = CASES_DIR,
    workspace_status: Callable[[], str] | None = None,
) -> int:
    """cases_dir、workspace_status（回傳 git status --porcelain）供測試注入。"""
    args = _parse_args(argv)
    env = os.environ if env is None else env
    cases_file = args.cases_file or CASES_DIR / f"{args.split}.yaml"
    split = args.split if args.cases_file is None else cases_file.stem
    cases = load_cases(cases_file)

    if args.layer == "attribution":
        model = "gold_parse"
        summary = evaluate(cases, lambda case: FakeParser(case.gold_parse), runs=args.runs)
    else:
        try:
            config = load_config(env)
        except ConfigError as exc:
            print(exc, file=sys.stderr)
            return 2
        if config.llm.provider is not LLMProvider.OPENAI_COMPAT or config.llm.openai_compat is None:
            print(
                "--layer llm 需要 LLM_PROVIDER=openai_compat（fake 不會解析原文）", file=sys.stderr
            )
            return 2
        model = config.llm.openai_compat.model
        parser = build_parser(config)
        summary = evaluate(cases, lambda _case: parser, runs=args.runs)

    created = datetime.now(TAIPEI).replace(microsecond=0)
    result = to_json(
        summary,
        git_sha=_git_sha(),
        model=model,
        created_at=created.isoformat(),
        layer=args.layer,
        split=split,
    )
    regressed = None
    if args.baseline is not None:
        regressed = regressions(json.loads(args.baseline.read_text(encoding="utf-8")), result)
    markdown = to_markdown(summary, regressed)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{created:%Y%m%dT%H%M%S}-{args.layer}-{split}"
    (out_dir / f"{stem}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / f"{stem}.md").write_text(markdown, encoding="utf-8")
    sys.stdout.buffer.write(markdown.encode("utf-8"))
    print(f"結果：{out_dir / stem}.json", file=sys.stderr)
    return 0 if summary.gate_passed else 1


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="跑評估集並輸出結果")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--cases-file", type=Path, help="改用指定的案例檔（覆蓋 --split）")
    parser.add_argument("--layer", choices=("llm", "attribution"), default="llm")
    parser.add_argument("--runs", type=int, default=3, help="每筆執行次數（EVAL-07）")
    parser.add_argument("--out-dir", type=Path, default=RESULTS_DIR)
    parser.add_argument("--baseline", type=Path, help="上次的結果 JSON，列出退步案例")
    parser.add_argument(
        "--final", action="store_true", help="跑 hold-out（test）；同一份只能跑一次"
    )
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs 必須是正整數")
    return args


def _git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            cwd=Path(__file__).resolve().parent,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


if __name__ == "__main__":
    sys.exit(main())
