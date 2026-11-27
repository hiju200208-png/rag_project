"""질문 전용 파일을 로컬 /agent/invoke로 순차 실행하고 SDK 영수증과 응답을 보존한다."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from pathlib import Path
from uuid import uuid4


def save(path: Path, data: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--fingerprint", required=True)
    parser.add_argument("--questions-sha256", required=True)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--server-defaults", action="store_true",
                        help="평가 전용 프로필을 주입하지 않고 로컬 서버 기본 설정으로 실행합니다.")
    args = parser.parse_args()
    raw = args.questions.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.questions_sha256:
        parser.error("질문 파일의 해시가 다릅니다.")
    questions = json.loads(raw)
    if not isinstance(questions, list) or not questions or any(
        not isinstance(q, dict) or set(q) != {"query_id", "question"} or
        not all(isinstance(v, str) and v.strip() for v in q.values()) for q in questions
    ) or len({q["query_id"] for q in questions}) != len(questions):
        parser.error("고유한 query_id와 question만 가진 문항 배열이 필요합니다.")

    from dotenv import dotenv_values

    if args.env_file:
        key = dotenv_values(args.env_file).get("OPENAI_API_KEY")
        if key:
            os.environ["OPENAI_API_KEY"] = key
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("팀 모델에 접근할 OPENAI_API_KEY가 필요합니다.")
    for name in list(os.environ):
        if name.startswith(("RAG_", "SUPABASE_", "AGENT_LOG_")):
            del os.environ[name]
    out = args.output.resolve()
    if not args.server_defaults:
        os.environ.update(RAG_REV6_COVERAGE_CONTEXT="1", RAG_REV6_COMPACT_HEADER="1",
                          RAG_INDEX_BACKEND="chroma", RAG_PROMPT_VERSION="v2")
    os.environ.update(AGENT_LOG_PATH=str(out / "agent.jsonl"), AGENT_LOG_SINK="file",
                      OPENAI_BASE_URL="https://api.openai.com/v1", PYTHON_DOTENV_DISABLED="1",
                      ANONYMIZED_TELEMETRY="False", GIT_COMMIT_SHA=args.sha)

    from fastapi.testclient import TestClient

    from src.api import app
    from src.evaluation.contract import validate
    from src.ops.runtime_manifest import snapshot

    manifest = snapshot()
    if manifest["git_sha"] != args.sha or manifest["tracked_dirty"]:
        parser.error("실행 코드가 동결 SHA와 다릅니다.")
    if set(manifest["issues"]) - {"structure_bundle_unmeasured"}:
        parser.error(f"런타임 점검 실패 {manifest['issues']}")
    if manifest.get("corpus_fingerprint") != args.fingerprint:
        parser.error("검색 색인 지문이 다릅니다.")
    if len(manifest["pdf_sha256"]) != 6 or manifest["retrieval_config"] != "B_hybrid":
        parser.error("Day-5 문서 또는 검색 구성이 다릅니다.")
    out.mkdir(parents=True, exist_ok=False)
    save(out / "conditions.json", manifest | {"server_defaults": args.server_defaults,
                                               "questions_sha256": args.questions_sha256,
                                               "concurrency": 1, "expected": len(questions)})
    completed = 0
    errors = 0
    with TestClient(app, raise_server_exceptions=False) as client, (out / "responses.jsonl").open(
        "x", encoding="utf-8", buffering=1
    ) as responses:
        for q in questions:
            rid = uuid4().hex
            started = time.perf_counter()
            res = client.post("/agent/invoke", json={"request_id": rid, "question": q["question"]})
            elapsed = (time.perf_counter() - started) * 1000
            try:
                body = res.json()
            except ValueError:
                body = {"detail": res.text[:1024]}
            if not isinstance(body, dict):
                body = {"detail": body}
            issues = validate(body, dict(res.headers), document_profile="v3") if res.is_success else []
            ok = res.is_success and elapsed <= 60_000 and len(res.content) <= 65536 and not any(
                level == "fail" for level, _ in issues
            ) and not (body.get("usage") or {}).get("cache_hit")
            row = dict(body, request_id=rid, query_id=q["query_id"], latency_ms=round(elapsed, 3),
                       kind="ok" if ok else "error", http_status=res.status_code, contract_issues=issues)
            responses.write(json.dumps(row, ensure_ascii=False) + "\n")
            responses.flush()
            os.fsync(responses.fileno())
            completed += 1
            errors += int(not ok)
            save(out / "status.json", {"completed": completed, "expected": len(questions), "errors": errors})
            print(f"{out.name} {completed}/{len(questions)} HTTP {res.status_code} {elapsed/1000:.2f}s", flush=True)
            if completed == errors == 2:
                raise RuntimeError("연속 초기 요청 실패. 원시 결과와 SDK 영수증을 확인하세요.")
    return int(errors > 0)


if __name__ == "__main__":
    raise SystemExit(main())
