"""評估 CLI：uv run python -m eval.run_eval --split dev --runs 3"""

import sys
from collections.abc import Mapping, Sequence


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
