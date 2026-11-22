"""서버 PC 준비: 명령 하나로 패키지·키·PDF 확인 → 쪽 추출 → 청크 → 색인 → 커밋 확인.

공식 평가는 "제출한 main 커밋 == 실행 중인 코드"여야 하고, PDF·청크·색인은 저장소에 없다.
그래서 서버 PC에서는 제출할 커밋을 받은 뒤 이 명령으로 데이터를 다시 만든다.

사용:
  python -m src.ops.prepare_server              # 전체 준비
  python -m src.ops.prepare_server --download   # PDF가 없으면 Brother 공식 URL에서 받기
  python -m src.ops.prepare_server --check      # 만들지 않고 상태만 확인

끝에 단계별 결과([OK] / [경고] / [실패])를 보여 주고, [실패]가 하나라도 있으면 종료 코드 1.
API 키 값은 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from src.common.config import METADATA_PATH, PROCESSED_DIR, ROOT

# import 이름 기준 (pyproject.toml의 dependencies 중 서버 실행에 필요한 것)
REQUIRED_PACKAGES = ["pydantic", "dotenv", "pymupdf", "kiwipiepy", "rank_bm25", "chromadb",
                     "fastapi", "uvicorn", "openai"]
EXPECTED_CHUNKS = 1779  # 2026-11-22 청킹 규칙 기준. 규칙이 바뀌면 같이 고친다.

results: list[tuple[str, str, str]] = []  # (상태, 단계, 설명)


def report(status: str, step: str, detail: str = "") -> None:
    results.append((status, step, detail))
    print(f"{status} {step}" + (f" - {detail}" if detail else ""), flush=True)


def run(module: str, *args: str) -> bool:
    """python -m <module> 을 같은 파이썬으로 실행한다 (출력은 그대로 보여 줌)."""
    print(f"\n$ python -m {module} {' '.join(args)}", flush=True)
    return subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT).returncode == 0


def check_packages() -> None:
    missing = [p for p in REQUIRED_PACKAGES if importlib.util.find_spec(p) is None]
    if missing:
        report("[실패]", "패키지", f"없음: {', '.join(missing)} → uv sync (또는 pip install -e .)")
    else:
        report("[OK]", "패키지", f"{len(REQUIRED_PACKAGES)}개 확인")


def check_api_key() -> None:
    """OPENAI_API_KEY가 .env 또는 환경변수에 있는지만 본다 (값은 출력하지 않음)."""
    key = os.environ.get("OPENAI_API_KEY", "")
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("OPENAI_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if key:
        report("[OK]", "OPENAI_API_KEY", "설정됨")
    else:
        report("[실패]", "OPENAI_API_KEY", ".env에 OPENAI_API_KEY=... 를 넣으세요 (.env는 커밋 금지)")


def download_missing() -> None:
    """data/raw에 없는 PDF를 metadata.json의 공식 URL에서 받는다. 받은 뒤 해시는 verify에서 확인."""
    meta = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
    for d in meta["documents"]:
        path = ROOT / d["local_file"]
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"받는 중: {d['document_id']} ← {d['source_url']}", flush=True)
        req = urllib.request.Request(d["source_url"], headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=120) as r, open(path, "wb") as f:
            while block := r.read(1 << 20):
                f.write(block)


def check_chunks() -> None:
    path = PROCESSED_DIR / "chunks.jsonl"
    if not path.exists():
        report("[실패]", "청크", f"{path.relative_to(ROOT)} 없음")
        return
    chunks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    bad_id = [c["chunk_id"] for c in chunks if "#p" not in c["chunk_id"]]
    if bad_id:
        report("[실패]", "청크", f"옛 chunk_id 형식 {len(bad_id)}개 (예: {bad_id[0]}) → 최신 main으로 다시 만드세요")
    elif len(chunks) != EXPECTED_CHUNKS:
        report("[경고]", "청크", f"{len(chunks)}개 (기준 {EXPECTED_CHUNKS}개) - 청킹 규칙이 바뀌었으면 EXPECTED_CHUNKS도 고치세요")
    else:
        report("[OK]", "청크", f"{len(chunks)}개")


def build_index() -> None:
    """색인은 검색 담당(build_index.py)의 main()을 부른다. 아직 없으면 경고만."""
    from src.data import build_index as bi

    if not hasattr(bi, "main"):
        report("[경고]", "색인", "src/data/build_index.py에 main()이 아직 없음 (검색 담당 작업 후 다시 실행)")
        return
    ok = run("src.data.build_index")
    report("[OK]" if ok else "[실패]", "색인", "index/ 생성" if ok else "build_index 실패 (위 출력 확인)")


def check_git() -> None:
    """제출할 커밋 == 실행할 코드인지 확인한다."""
    def git(*args: str) -> str:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
        return r.stdout.strip() if r.returncode == 0 else ""

    head, branch = git("rev-parse", "HEAD"), git("rev-parse", "--abbrev-ref", "HEAD")
    if not head:
        report("[실패]", "Git", "저장소가 아님")
        return
    dirty = [l for l in git("status", "--porcelain", "--untracked-files=no").splitlines() if l]
    git("fetch", "-q", "origin", "main")
    remote = git("rev-parse", "origin/main")
    if dirty:
        report("[실패]", "Git", f"커밋 안 된 변경 {len(dirty)}개 - 제출 커밋과 실행 코드가 달라집니다")
    elif not remote:
        report("[경고]", "Git", f"{branch} {head[:7]} - origin/main을 확인하지 못함 (네트워크·권한 확인)")
    elif head != remote:
        report("[경고]", "Git", f"{branch} {head[:7]} ≠ origin/main {remote[:7]} - 제출은 main 최신 커밋으로 고정됩니다")
    else:
        report("[OK]", "Git", f"main {head} (포털 제출 커밋과 같아야 함)")


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # Windows 콘솔(cp949)에서 못 찍는 글자는 ?로
    p = argparse.ArgumentParser(description="서버 PC 준비")
    p.add_argument("--download", action="store_true", help="없는 PDF를 공식 URL에서 받기")
    p.add_argument("--check", action="store_true", help="만들지 않고 상태만 확인")
    args = p.parse_args()

    print("== 서버 PC 준비 ==", flush=True)
    check_packages()
    check_api_key()
    if args.download:
        download_missing()
    sources_ok = run("src.data.verify_sources")
    report("[OK]" if sources_ok else "[실패]", "PDF 원본",
           "2종 해시 일치" if sources_ok else "없거나 해시 불일치 → --download 또는 README의 URL")
    if sources_ok and not args.check:
        ok = run("src.data.parse_pdf") and run("src.data.chunk")
        if not ok:
            report("[실패]", "쪽 추출·청크", "실패 (위 출력 확인)")
    check_chunks()
    if sources_ok and not args.check:
        build_index()
    check_git()

    print("\n== 요약 ==")
    for status, step, detail in results:
        print(f"{status:<6} {step:<14} {detail}")
    if any(s == "[실패]" for s, _, _ in results):
        sys.exit(1)
    print("\n다음: uvicorn src.api:app --host 0.0.0.0 --port 8000  →  python -m src.ops.check_endpoint <주소>")


if __name__ == "__main__":
    main()
