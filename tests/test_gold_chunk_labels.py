"""라벨 gold_chunk_ids가 실제 청크를 가리키는지 확인 (청크 번호가 밀리면 다른 모델 근거를 가리킬 수 있음).

#72 사실 단위 쪽 분리로 p623 청크 번호가 한 칸씩 밀려, SPEC-19 gold p623#01이
다른 모델(DCP-L2640DW 등)의 490 W 행을 가리키게 된 일을 막는다. 청크 파일이 없으면 건너뜀.
"""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHUNKS = ROOT / "data" / "processed" / "chunks.jsonl"
LABELS = [ROOT / "data" / "questions_self_spec_v1.json", ROOT / "data" / "questions_qsg_draft_v1.json"]

pytestmark = pytest.mark.skipif(not CHUNKS.exists(), reason="청크 파일 없음 (PDF · 청크는 커밋하지 않음)")


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def _questions(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else data["questions"]


def test_gold_chunks_exist_and_contain_key_fact():
    chunks = {c["chunk_id"]: c for c in map(json.loads, CHUNKS.read_text(encoding="utf-8").splitlines())}
    problems = []
    for path in LABELS:
        for q in _questions(path):
            facts = [a for alts in (q.get("key_facts") or []) for a in alts]
            for cid in q.get("gold_chunk_ids") or []:
                chunk = chunks.get(cid)
                if chunk is None:
                    problems.append(f"{q['query_id']} {cid}: 청크 없음")
                elif facts and not any(_norm(a) in _norm(chunk["text"]) for a in facts):
                    problems.append(f"{q['query_id']} {cid}: 정답 값 {facts} 없음")
    assert not problems, problems
