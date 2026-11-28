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
from eval.dataset import CASES_DIR, DATASET_FILES, file_sha256, load_cases, verify_checksums
from eval.metrics import evaluate
from eval.report import regressions, to_json, to_markdown

RESULTS_DIR = Path(__file__).resolve().parent / "results"
REPO_ROOT = Path(__file__).resolve().parents[1]
FINAL_DIR = RESULTS_DIR / "final"
"""hold-out 的 final 結果（EVAL-16）：要 commit，刪掉就會讓工作區變髒。"""
RESULTS_PREFIX = "eval/results/"
FINAL_PREFIX = "eval/results/final/"


class Refused(Exception):
    """拒絕執行（exit 2）：sha 保護沒過或參數組合不允許。不會跑任何案例、不產生結果。"""


def git_status_porcelain(cwd: Path = REPO_ROOT) -> str:
    return subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        cwd=cwd,
    ).stdout


def dirty_paths(porcelain: str) -> list[str]:
    """EVAL-15：`git status --porcelain` 的輸出中有改動的路徑。

    eval/results/ 不算（一般結果檔），但 eval/results/final/ 要算（EVAL-16）。
    改名（`R  舊 -> 新`）時兩端都檢查：把 final 結果搬出目錄也算改動。
    """
    paths = []
    for line in porcelain.splitlines():
        if not line.strip():
            continue
        for path in (p.strip('"') for p in line[3:].split(" -> ")):
            if path.startswith(FINAL_PREFIX) or not path.startswith(RESULTS_PREFIX):
                paths.append(path)
    return paths


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    *,
    cases_dir: Path = CASES_DIR,
    workspace_status: Callable[[], str] | None = None,
    final_dir: Path = FINAL_DIR,
) -> int:
    """cases_dir、workspace_status（回傳 git status --porcelain）、final_dir 供測試注入。"""
    args = _parse_args(argv)
    env = os.environ if env is None else env
    try:
        cases_file, split, dataset_sha = _guard(args, cases_dir, workspace_status, final_dir)
    except Refused as exc:
        print(f"拒絕執行：{exc}", file=sys.stderr)
        return 2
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
        dataset_sha256=dataset_sha,
        final=args.final,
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
    if args.final:
        final_dir.mkdir(parents=True, exist_ok=True)
        (final_dir / f"{stem}.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (final_dir / f"{stem}.md").write_text(markdown, encoding="utf-8")
        print(f"hold-out 結果已寫到 {final_dir}，請 commit（EVAL-16）", file=sys.stderr)
    sys.stdout.buffer.write(markdown.encode("utf-8"))
    print(f"結果：{out_dir / stem}.json", file=sys.stderr)
    return 0 if summary.gate_passed else 1


def _guard(
    args: argparse.Namespace,
    cases_dir: Path,
    workspace_status: Callable[[], str] | None,
    final_dir: Path,
) -> tuple[Path, str, dict[str, str]]:
    """EVAL-14～16。全部檢查都在跑任何案例、呼叫任何 LLM 之前。"""
    llm = args.layer == "llm"
    if args.cases_file is not None:
        if llm:
            raise Refused(
                "--cases-file 只能搭配 --layer attribution（真實評估一律用受 sha 保護的資料集）"
            )
        return (
            args.cases_file,
            args.cases_file.stem,
            {args.cases_file.name: file_sha256(args.cases_file)},
        )

    if llm and args.split == "test" and not args.final:
        raise Refused("test 是 hold-out，調 prompt 期間只用 dev；最後要跑請加 --final")
    if llm:
        status = workspace_status or git_status_porcelain
        try:
            dirty = dirty_paths(status())
        except (OSError, subprocess.CalledProcessError) as exc:
            raise Refused(f"無法確認工作區狀態（{exc}）") from None
        if dirty:
            raise Refused(f"工作區有未 commit 的改動，結果會對不到 git sha：{', '.join(dirty)}")

    mismatched = verify_checksums(cases_dir)
    if mismatched:
        raise Refused(
            f"資料集與 {cases_dir / 'SHA256SUMS'} 不符：{', '.join(mismatched)}"
            "（改資料集要同一個 commit 執行 uv run python -m eval.dataset）"
        )
    dataset_sha = {name: file_sha256(cases_dir / name) for name in DATASET_FILES}
    if llm and args.split == "test":
        _refuse_if_final_done(final_dir, dataset_sha["test.yaml"])
    return cases_dir / f"{args.split}.yaml", args.split, dataset_sha


def _refuse_if_final_done(out_dir: Path, test_sha: str) -> None:
    for path in sorted(out_dir.glob("*.json")) if out_dir.exists() else []:
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (
            isinstance(previous, dict)
            and previous.get("split") == "test"
            and previous.get("layer") == "llm"
            and previous.get("final") is True
            and (previous.get("dataset_sha256") or {}).get("test.yaml") == test_sha
        ):
            raise Refused(
                f"hold-out test.yaml（sha {test_sha[:12]}）已經跑過 final：{path.name}；"
                "同一份 hold-out 只跑一次"
            )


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
