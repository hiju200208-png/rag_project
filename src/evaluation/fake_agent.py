"""가짜 Team Agent 서버. 실제 answer()가 나오기 전에 run.py·go_no_go.py를 검증하는 용도.

  python -m src.evaluation.fake_agent --port 8001                 # 정상 응답
  python -m src.evaluation.fake_agent --port 8001 --mode flaky     # 첫 요청마다 503 → 재시도 확인
  python -m src.evaluation.fake_agent --port 8001 --mode slow --delay 65   # 타임아웃 확인
  python -m src.evaluation.fake_agent --port 8001 --mode bad       # 계약 위반 응답

모드: ok | flaky | slow | bad | redirect | huge | error
"""
from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

USAGE = {"model": "gpt-6-luna", "embedding_model": "text-embedding-3-small", "cache_hit": False,
         "input_tokens": 1200, "output_tokens": 180, "total_tokens": 1380}


def fake_answer(question: str) -> dict:
    if "얼마" in question or "가격" in question:
        return {"answer": "제공된 설명서에서 가격 정보를 확인할 수 없습니다.", "evidence": [], "abstained": True,
                "usage": USAGE}
    if "팩스" in question:
        return {"answer": "DCP-T830DW는 팩스 기능을 지원하지 않습니다.", "abstained": False, "usage": USAGE,
                "evidence": [{"document_id": "MAN-INKJET-CVT830", "pdf_page": 14}],
                "retrieved_chunk_ids": ["MAN-INKJET-CVT830#p14#01"]}
    return {"answer": "DCP-T830DW: 먼저 전기 콘센트에서 제품의 플러그를 뽑습니다.", "abstained": False, "usage": USAGE,
            "evidence": [{"document_id": "MAN-INKJET-CVT830", "pdf_page": 321},
                         {"document_id": "MAN-INKJET-CVT830", "pdf_page": 320}],
            "retrieved_chunk_ids": ["MAN-INKJET-CVT830#p320#03", "MAN-INKJET-CVT830#p321#01"]}


def make_handler(mode: str, delay: float):
    seen: set[str] = set()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # 테스트 출력 조용히
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json", extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                self._send(200, b'{"status":"ok","commit":"fake000"}')
            else:
                self._send(404, b"{}")

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            rid = req.get("request_id", "")
            if mode == "flaky" and rid not in seen:
                seen.add(rid)
                return self._send(503, b'{"detail":"warming up"}')
            if mode == "slow":
                time.sleep(delay)
            if mode == "redirect":
                return self._send(307, b"", extra={"Location": "/elsewhere"})
            if mode == "error":
                return self._send(500, b'{"detail":"boom"}')
            body = fake_answer(req.get("question", ""))
            if mode == "bad":
                body = {"answer": "", "evidence": [{"document_id": "WRONG", "pdf_page": 0}]}
            if mode == "huge":
                body["answer"] = "가" * 70_000
            self._send(200, json.dumps(body, ensure_ascii=False).encode("utf-8"))

    return H


def serve(port: int, mode: str = "ok", delay: float = 0.0) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(mode, delay))
    srv.daemon_threads = True
    return srv


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8001)
    p.add_argument("--mode", default="ok", choices=["ok", "flaky", "slow", "bad", "redirect", "huge", "error"])
    p.add_argument("--delay", type=float, default=65.0)
    a = p.parse_args()
    print(f"가짜 Agent: http://127.0.0.1:{a.port}  (mode={a.mode})")
    serve(a.port, a.mode, a.delay).serve_forever()


if __name__ == "__main__":
    main()

