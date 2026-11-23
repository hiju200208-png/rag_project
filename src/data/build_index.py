"""chunks.jsonl → index/ (BM25 + Vector). 명령 하나로 재생성.

    python -m src.data.build_index            # 만들기 (+ 바로 불러와 검증)
    python -m src.data.build_index --check    # 저장된 색인만 검증 (API 호출 없음)

순서: verify_sources → parse_pdf → chunk → build_index. 실패하면 종료 코드 1.
구현은 검색 담당 영역 src/retrieval/indexing.py에 있다 (PR #3 prepare_server가 이 입구를 부른다).
"""
from __future__ import annotations

import sys

from src.retrieval.indexing import main as _main


def main(argv: list[str] | None = None) -> int:
    return _main(argv)


if __name__ == "__main__":
    sys.exit(main())
