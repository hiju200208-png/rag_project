"""서버 PC 준비: 명령 하나로 패키지·키·PDF 확인 → 쪽 추출 → 청크 → 색인 → 근거 보충 파일 → 커밋 확인.

공식 평가는 "제출한 main 커밋 == 실행 중인 코드"여야 하고, PDF·청크·색인은 저장소에 없다.
그래서 서버 PC에서는 제출할 커밋을 받은 뒤 이 명령으로 데이터를 다시 만든다.

사용 (서버 PC, uv sync --all-groups 후):
  uv run python -m src.ops.prepare_server              # 제출 준비: 전체 준비 + 엄격 판정
  uv run python -m src.ops.prepare_server --download   # PDF가 없으면 Brother 공식 URL에서 받기
  uv run python -m src.ops.prepare_server --redownload # 해시가 다른 PDF를 옆에 백업하고 다시 받기
  uv run python -m src.ops.prepare_server --check      # 만들지 않고 상태만 확인 (build_index --check 포함)
  uv run python -m src.ops.prepare_server --dev        # 개발 중: 색인 입구 없음·main과 다름을 경고로만

기본은 제출 준비 판정이다. 색인 입구가 없거나, 색인 생성·build_index --check가 실패하거나,
index/.build.lock이 남아 있거나, HEAD가 origin/main과 다르거나 origin/main을 받아 오지 못하면 [실패].
끝에 단계별 결과([OK] / [경고] / [실패])를 보여 주고, [실패]가 하나라도 있으면 종료 코드 1.
API 키 값은 출력하지 않는다. 서버(uvicorn)가 켜져 있는 동안에는 실행하지 않는다 (색인을 다시 쓴다).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from src.common.config import METADATA_PATH, PROCESSED_DIR, ROOT

# import 이름 기준 (pyproject.toml의 dependencies 중 서버 실행에 필요한 것)
REQUIRED_PACKAGES = ["pydantic", "dotenv", "pymupdf", "kiwipiepy", "rank_bm25", "chromadb",
                     "fastapi", "uvicorn", "openai"]
# 청킹 규칙 기준. 규칙이 바뀌면 같이 고친다.
# 2026-11-25 Day-3: 설명서 1,778 (잉크젯 758 · 레이저 1,020) + 빠른 설정 가이드 46 (잉크젯 32 · 레이저 14)
#   1,829 → 1,820 (#57: 잉크젯 763 → 754, p53 · 55 · 155 · 156 조각 합침) → 1,823 (#72 쪽을 넘는 표 행 분리: 잉크젯 754 → 757, 레이저 그대로)
#   → 1,824 (#79 공통 각주 4 · 5 · 6을 각주 3의 모델 범위에서 분리: 잉크젯 757 → 758)
#   → 1,836 ("적용 가능한 모델" 표의 모델 목록 줄을 행마다 새 칸으로: 레이저 172·176·212·223·230·241·542쪽, 1,020 → 1,032)
EXPECTED_CHUNKS = 1836
INDEX_LOCK = ROOT / "index" / ".build.lock"  # 검색 담당 src/retrieval/indexing.py의 LOCK_PATH와 같은 위치

results: list[tuple[str, str, str]] = []  # (상태, 단계, 설명)


def report(status: str, step: str, detail: str = "") -> None:
    results.append((status, step, detail))
    print(f"{status} {step}" + (f" - {detail}" if detail else ""), flush=True)


def run(module: str, *args: str) -> bool:
    """python -m <module> 을 같은 파이썬으로 실행하고 종료 코드 0인지 돌려준다 (출력은 그대로 보여 줌)."""
    print(f"\n$ python -m {module} {' '.join(args)}", flush=True)
    return subprocess.run([sys.executable, "-m", module, *args], cwd=ROOT, check=False).returncode == 0


def check_packages() -> None:
    missing = [p for p in REQUIRED_PACKAGES if importlib.util.find_spec(p) is None]
    if missing:
        report("[실패]", "패키지", f"없음: {', '.join(missing)} → uv sync --all-groups")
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


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def fetch(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
        while block := r.read(1 << 20):
            f.write(block)


# Brother 사이트 요청 규칙 (운영진 데이터 수집 가이드 5.2): 같은 호스트 요청 간격 6초 이상(권장 8~10초),
# 동시 요청 1개, 재시도 최대 2회(403/429/503은 지수 백오프), 403이 나오면 즉시 중단하고 우회하지 않는다.
REQUEST_INTERVAL = 8.0
MAX_RETRIES = 2
BACKOFF_BASE = 10.0  # 재시도 대기: 10초, 20초 (+ 요청 간격)
RETRY_STATUS = {429, 503}
SLEEP = time.sleep  # 테스트에서 바꿔 끼운다
NOW = time.monotonic
_last_request: float | None = None


class Blocked(Exception):
    """HTTP 403: 접근 제한(차단). 더 요청하지 않고 멈춘다."""


def _wait_turn() -> None:
    """앞 요청에서 REQUEST_INTERVAL초가 지나기 전이면 기다린다. 첫 요청은 바로."""
    global _last_request
    if _last_request is not None:
        wait = REQUEST_INTERVAL - (NOW() - _last_request)
        if wait > 0:
            print(f"요청 간격 지키는 중: {wait:.1f}초 대기", flush=True)
            SLEEP(wait)
    _last_request = NOW()


def polite_fetch(url: str, dest: Path) -> None:
    """요청 간격·재시도 규칙을 지켜 fetch. 403이면 Blocked, 재시도해도 안 되면 마지막 오류를 그대로 던진다."""
    for attempt in range(MAX_RETRIES + 1):
        _wait_turn()
        try:
            fetch(url, dest)
            return
        except urllib.error.HTTPError as e:
            if e.code == 403:
                raise Blocked("HTTP 403 (접근 제한) - 즉시 중단, 수 분 뒤 다시 시도. 우회 금지") from e
            if e.code not in RETRY_STATUS or attempt == MAX_RETRIES:
                raise
            reason = f"HTTP {e.code}"
        except OSError as e:  # 연결 끊김·시간 초과 (URLError 포함)
            if attempt == MAX_RETRIES:
                raise
            reason = type(e).__name__
        backoff = BACKOFF_BASE * 2 ** attempt
        print(f"{reason} - {backoff:.0f}초 뒤 다시 시도 ({attempt + 1}/{MAX_RETRIES})", flush=True)
        SLEEP(backoff)


def download(redownload: bool = False) -> None:
    """data/raw의 PDF를 metadata.json의 공식 URL에서 받는다.

    - 해시가 맞는 파일은 그대로 둔다. 없는 파일만 받는다.
    - 해시가 다른 파일이 있으면 덮어쓰지 않고 [실패]로 알린다 (--redownload 안내).
    - --redownload: 해시가 다른 파일을 <이름>.mismatch.pdf로 옮겨 두고 다시 받는다.
    - 받은 파일은 <이름>.part로 먼저 저장하고, sha256이 기록과 같을 때만 제자리로 옮긴다.
    """
    meta = json.loads(METADATA_PATH.read_text(encoding="utf-8"))
    for d in meta["documents"]:
        path = ROOT / d["local_file"]
        if path.exists():
            if sha256(path) == d["sha256"]:
                continue
            if not redownload:
                report("[실패]", "PDF 받기", f"{path.name} 해시가 기록과 다름 - 덮어쓰지 않음. "
                       "--redownload로 백업 후 다시 받기")
                continue
            backup = path.with_name(path.stem + ".mismatch" + path.suffix)
            path.replace(backup)
            print(f"해시 불일치 파일 백업: {backup.relative_to(ROOT)}", flush=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        print(f"받는 중: {d['document_id']} ← {d['source_url']}", flush=True)
        try:
            polite_fetch(d["source_url"], part)
        except Blocked as e:
            part.unlink(missing_ok=True)
            report("[실패]", "PDF 받기", f"{d['document_id']} {e}")
            break  # 남은 문서도 요청하지 않는다
        except Exception as e:  # noqa: BLE001 - 네트워크 오류 종류와 관계없이 이 PDF만 [실패]로 두고 계속
            part.unlink(missing_ok=True)
            report("[실패]", "PDF 받기", f"{d['document_id']} 받기 실패: {type(e).__name__}: {e}")
            continue
        got = sha256(part)
        if got != d["sha256"]:
            report("[실패]", "PDF 받기", f"{d['document_id']} 받은 파일 해시 {got[:12]} ≠ 기록 {d['sha256'][:12]}"
                   f" - 공식 PDF가 바뀌었을 수 있음. {part.relative_to(ROOT)}에 남겨 둠, 팀에 공유")
            continue
        part.replace(path)
        report("[OK]", "PDF 받기", f"{d['document_id']} 해시 일치")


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


def has_index_entry() -> bool:
    """검색 담당의 src/data/build_index.py에 main()(색인 입구)이 있는지."""
    try:
        from src.data import build_index as bi
    except Exception:  # noqa: BLE001 - 파일이 없거나 의존 패키지가 없거나 import 중 오류: 모두 "입구 없음"
        return False
    return hasattr(bi, "main")


def index_step(build: bool, strict: bool) -> None:
    """색인 생성(build=True일 때) → build_index --check 를 종료 코드로 판정한다.

    제출 준비(strict)에서는 입구 없음·잠금 남음·생성 실패·검증 실패가 모두 [실패].
    개발 중(--dev)에는 입구 없음만 [경고]로 허용한다.
    """
    if not has_index_entry():
        if strict:
            report("[실패]", "색인", "src.data.build_index에 main()이 없음 - 색인 없이 제출할 수 없음 (검색 담당 PR 머지 필요)")
        else:
            report("[경고]", "색인", "src.data.build_index에 main()이 아직 없음 (개발 중이라 경고만)")
        return
    if INDEX_LOCK.exists():
        report("[실패]", "색인", f"{INDEX_LOCK.relative_to(ROOT)}이 남아 있음 - 생성 중이거나 이전 생성이 실패함. "
               "다른 build_index가 없는지 확인하고 원인을 본 뒤 지우고 다시 실행")
        return
    if build and not run("src.data.build_index"):
        report("[실패]", "색인", "build_index 실패 (위 출력 확인)")
        return
    if run("src.data.build_index", "--check"):
        report("[OK]", "색인", ("생성 후 " if build else "") + "build_index --check 통과")
    else:
        report("[실패]", "색인", "build_index --check 실패 - 색인이 없거나 청크와 다름 (위 출력 확인)")


def supplements_step(build: bool, strict: bool) -> None:
    """생성 근거 보충 파일(누락 각주·도해 라벨·표 모델 칸)을 청크 뒤에 만들고, 지금 청크와 맞는지 확인한다.

    파일은 설명서 문장을 담아 저장소에 없으므로 서버 PC에서 매번 만든다. 없으면 서버는 보충 없이 돌지만
    각주 조건·도해 치수 질문에서 보류·오답이 날 수 있어 제출 준비에서는 [실패].
    청크를 다시 만들어 chunk_id가 바뀌었는데 옛 파일이 남아 있으면 해당 보충이 조용히 빠지므로 이것도 확인한다.
    """
    from src.common.config import GENERATION
    from src.data.context_supplements import SUPPLEMENTS_PATH

    if not GENERATION.get("context_supplements", False):
        report("[OK]", "근거 보충", "설정에서 꺼져 있음 (GENERATION['context_supplements'])")
        return
    level = "[실패]" if strict else "[경고]"
    if build and not run("src.data.context_supplements"):
        report(level, "근거 보충", "보충 파일 생성 실패 (위 출력 확인)")
        return
    path = ROOT / SUPPLEMENTS_PATH.relative_to(SUPPLEMENTS_PATH.parents[2])
    if not path.exists():
        report(level, "근거 보충", f"{path.relative_to(ROOT)} 없음 → python -m src.data.context_supplements")
        return
    supplements = json.loads(path.read_text(encoding="utf-8"))
    chunks_path = PROCESSED_DIR / "chunks.jsonl"
    chunk_ids = ({json.loads(line)["chunk_id"] for line in chunks_path.read_text(encoding="utf-8").splitlines() if line}
                 if chunks_path.exists() else set())
    stale = [cid for cid in supplements if cid not in chunk_ids]
    if stale:
        report(level, "근거 보충", f"지금 청크에 없는 chunk_id {len(stale)}개 (예: {stale[0]}) - 청크를 다시 만든 뒤 "
               "python -m src.data.context_supplements로 다시 만드세요")
    elif not supplements:
        report("[경고]", "근거 보충", "보충할 청크 0개 - PDF·청크가 바뀌었는지 확인")
    else:
        report("[OK]", "근거 보충", ("생성 후 " if build else "") + f"{len(supplements)}개 청크 보충")


def git(*args: str) -> str | None:
    """git 명령의 출력. 실패하면 None."""
    try:
        r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", check=False)
    except OSError:  # git이 설치되지 않음
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def check_git(strict: bool) -> None:
    """제출할 커밋 == 실행할 코드인지 확인한다. 제출 준비(strict)에서는 main과 다름·원격 확인 실패도 [실패]."""
    head, branch = git("rev-parse", "HEAD"), git("rev-parse", "--abbrev-ref", "HEAD")
    if not head:
        report("[실패]", "Git", "저장소가 아니거나 git을 실행할 수 없음")
        return
    dirty = [l for l in (git("status", "--porcelain", "--untracked-files=no") or "").splitlines() if l]
    remote = git("rev-parse", "origin/main") if git("fetch", "-q", "origin", "main") is not None else None
    level = "[실패]" if strict else "[경고]"
    if dirty:
        report("[실패]", "Git", f"커밋 안 된 변경 {len(dirty)}개 - 제출 커밋과 실행 코드가 달라집니다")
    elif not remote:
        report(level, "Git", f"{branch} {head[:7]} - origin/main을 받아 오지 못함 (네트워크·권한 확인)")
    elif head != remote:
        report(level, "Git", f"{branch} {head[:7]} ≠ origin/main {remote[:7]} - 제출은 main 최신 커밋으로 고정됩니다 (git pull)")
    else:
        report("[OK]", "Git", f"main {head} (포털 제출 커밋과 같아야 함)")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Windows 콘솔(cp949)에서 못 찍는 글자는 ?로
    p = argparse.ArgumentParser(description="서버 PC 준비")
    p.add_argument("--download", action="store_true", help="없는 PDF를 공식 URL에서 받기")
    p.add_argument("--redownload", action="store_true", help="해시가 다른 PDF를 백업하고 다시 받기")
    p.add_argument("--check", action="store_true", help="만들지 않고 상태만 확인")
    p.add_argument("--dev", action="store_true", help="개발 중 점검 (색인 입구 없음·main과 다름은 경고)")
    args = p.parse_args(argv)
    strict = not args.dev
    results.clear()

    print(f"== 서버 PC 준비 ({'제출 준비' if strict else '개발 중'} 판정) ==", flush=True)
    check_packages()
    check_api_key()
    if args.download or args.redownload:
        download(redownload=args.redownload)
    sources_ok = run("src.data.verify_sources")
    n_docs = len(json.loads(METADATA_PATH.read_text(encoding="utf-8"))["documents"])
    report("[OK]" if sources_ok else "[실패]", "PDF 원본",
           f"{n_docs}종 해시 일치" if sources_ok else "없거나 해시 불일치 → --download / --redownload")
    if sources_ok and not args.check and not (run("src.data.parse_pdf") and run("src.data.chunk")):
        report("[실패]", "쪽 추출·청크", "실패 (위 출력 확인)")
    check_chunks()
    if sources_ok:
        index_step(build=not args.check, strict=strict)
        supplements_step(build=not args.check, strict=strict)
    else:
        report("[실패]", "색인", "PDF 원본 확인 실패로 건너뜀")
    check_git(strict)

    print("\n== 요약 ==")
    for status, step, detail in results:
        print(f"{status:<6} {step:<14} {detail}")
    if any(s == "[실패]" for s, _, _ in results):
        return 1
    print("\n다음: 서버 시작 uv run uvicorn src.api:app --host 0.0.0.0 --port 8000"
          "  →  uv run python -m src.ops.check_endpoint <주소>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
