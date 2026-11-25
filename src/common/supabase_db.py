"""Supabase Postgres 접속 (Vercel 서버 · 색인 업로드 공용).

SUPABASE_DB_URL = Supabase 대시보드 → Connect → "Transaction pooler" 연결 문자열 (포트 6543).
RAG_DB_SCHEMA   = 색인·요청 기록을 둘 스키마 (기본 rag). 공용 Supabase에서 개인 스키마를 받았으면 그 이름
                  (예: p3_yg920_rag). 서버(Vercel)와 PC(.env)에 같은 값을 넣는다.
서버리스 함수가 많이 떠도 연결 수가 풀러에서 정리된다. 트랜잭션 풀러는 prepared statement를 못 쓰므로 끈다.

키·비밀번호는 환경 변수(Vercel 설정, 로컬 .env)에만 둔다. 오류 메시지에 접속 문자열을 넣지 않는다.
"""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from src.common.errors import RetrievalError

ENV = "SUPABASE_DB_URL"
SCHEMA_ENV = "RAG_DB_SCHEMA"
MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "supabase" / "migrations"
CONNECT_TIMEOUT_S = 8
_lock = threading.Lock()
_conn = None


def configured() -> bool:
    from dotenv import load_dotenv

    load_dotenv()
    return bool(os.environ.get(ENV))


def schema() -> str:
    """SQL에 그대로 넣는 스키마 이름이라 소문자·숫자·_만 허용한다."""
    from dotenv import load_dotenv

    load_dotenv()
    name = os.environ.get(SCHEMA_ENV) or "rag"
    if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", name):
        raise RetrievalError(f"{SCHEMA_ENV} 형식 오류: {name!r} (소문자·숫자·_만)")
    return name


def migration_sql() -> str:
    """supabase/migrations의 SQL 전부(파일 이름 순)에서 __SCHEMA__를 실제 스키마 이름으로 바꾼 것."""
    sql = "\n".join(p.read_text(encoding="utf-8") for p in sorted(MIGRATIONS_DIR.glob("*.sql")))
    return sql.replace("__SCHEMA__", schema())


def _connect():
    import psycopg

    if not configured():
        raise RetrievalError(f"{ENV}가 없음 (Vercel 환경 변수 또는 .env 확인)")
    url = os.environ[ENV]
    try:
        return psycopg.connect(url, autocommit=True, prepare_threshold=None,
                               connect_timeout=CONNECT_TIMEOUT_S, application_name="rag-agent")
    except psycopg.Error as e:
        raise RetrievalError(f"Supabase 접속 실패: {type(e).__name__}: {_safe_message(e, url)}") from None


def _safe_message(e: Exception, url: str) -> str:
    """libpq 오류 문장 (호스트·포트·사용자·이유). 비밀번호가 섞여 나오는 경우를 대비해 가린다."""
    from urllib.parse import unquote, urlsplit

    msg = " / ".join(line.strip() for line in str(e).splitlines() if line.strip())[:400]
    try:
        pw = urlsplit(url).password
    except ValueError:
        pw = None
    for secret in {pw, unquote(pw) if pw else None} - {None, ""}:
        msg = msg.replace(secret, "***")
    if "://" in msg:  # 접속 문자열이 통째로 들어간 경우
        msg = "(접속 문자열 형식 오류 — 비밀번호의 특수문자를 %40 등으로 바꿨는지 확인)"
    return msg


def connection():
    """함수 인스턴스 안에서 연결 1개를 재사용한다. 끊겼으면 새로 연다."""
    global _conn
    with _lock:
        if _conn is None or _conn.closed:
            _conn = _connect()
        return _conn


def reset() -> None:
    global _conn
    with _lock:
        if _conn is not None and not _conn.closed:
            _conn.close()
        _conn = None


def fetch(sql: str, params: tuple | dict | None = None) -> list[tuple]:
    """읽기 전용 쿼리. 연결이 끊겨 있으면(유휴 후 풀러가 닫음) 한 번만 다시 연결해 재시도한다."""
    import psycopg

    for attempt in (1, 2):
        try:
            with connection().cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        except psycopg.OperationalError as e:
            reset()
            if attempt == 2:
                raise RetrievalError(f"Supabase 쿼리 실패: {type(e).__name__}") from None
        except psycopg.Error as e:
            raise RetrievalError(f"Supabase 쿼리 실패: {type(e).__name__}: {str(e).splitlines()[0][:200]}") from None
    return []  # 도달하지 않음


def execute(sql: str, params: tuple | dict | None = None) -> None:
    """쓰기 한 문장 (요청 기록 등). 재시도하지 않는다 (중복 기록 방지)."""
    with connection().cursor() as cur:
        cur.execute(sql, params)
