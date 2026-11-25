#!/usr/bin/env bash
# VM에 main 최신 커밋을 배포한다 (docs/server-setup.md 3절). 저장소 루트에서:
#   bash deploy/deploy.sh             # 서버 중지 → main 받기 → prepare_server → 서버·ngrok 시작
#   bash deploy/deploy.sh --no-ngrok  # ngrok은 건드리지 않는다 (노트북이 고정 주소로 서비스 중일 때 미리 준비)
#
# 평가 결과가 FINALIZED되기 전에는 실행하지 않는다 (제출 커밋 == 실행 중인 코드).
set -euo pipefail

# 본문 전체를 함수로 감싼다: git pull이 실행 중인 이 파일을 바꿔도 bash가 이미 다 읽어 둔 내용으로 끝까지 돈다.
main() {

  START_NGROK=1
  case "${1:-}" in
    "") ;;
    --no-ngrok) START_NGROK=0 ;;
    *) echo "사용법: bash deploy/deploy.sh [--no-ngrok]" >&2; exit 2 ;;
  esac

  REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
  cd "$REPO"

  if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
    echo "VM 저장소에 커밋 안 된 변경이 있습니다. VM에서는 코드를 고치지 않습니다: git status 확인" >&2
    exit 1
  fi

  # 서버를 멈추기 전에 main이 배포 가능한지 먼저 본다
  git fetch origin
  for f in deploy/deploy.sh src/ops/prepare_server.py; do
    if ! git cat-file -e "origin/main:$f" 2>/dev/null; then
      echo "[실패] origin/main에 $f 가 없습니다. ops/server-setup PR을 main에 먼저 머지하세요." >&2
      exit 1
    fi
  done

  echo "== 1/5 서버 중지 (색인을 다시 쓰는 동안 요청을 받지 않게)"
  sudo systemctl stop rag-agent

  echo "== 2/5 main 최신 받기"
  git checkout main
  git pull --ff-only origin main

  echo "== 3/5 패키지"
  "$UV" sync --frozen --all-groups  # local 그룹(PDF·Chroma)은 기본 설치에서 빠져 있다

  echo "== 4/5 데이터·색인 준비 (제출 준비 판정)"
  if ! "$UV" run python -m src.ops.prepare_server --download; then
    echo "[실패] prepare_server. 서버를 켜지 않았습니다. 위 [실패] 줄을 확인하세요." >&2
    exit 1
  fi

  echo "== 5/5 서버 시작"
  sudo systemctl start rag-agent
  for _ in $(seq 1 60); do
    if curl -fsS --max-time 2 http://127.0.0.1:8000/health >/dev/null 2>&1; then
      ok=1; break
    fi
    sleep 1
  done
  if [[ "${ok:-0}" -ne 1 ]]; then
    echo "[실패] 60초 안에 /health 응답 없음: journalctl -u rag-agent -n 100" >&2
    exit 1
  fi
  echo "[OK] 로컬 /health"

  if [[ $START_NGROK -eq 1 ]]; then
    sudo systemctl enable rag-ngrok >/dev/null   # 이제 VM이 고정 주소의 주인: 재부팅 후에도 자동 시작
    sudo systemctl restart rag-ngrok
    sleep 3
  fi
  systemctl status rag-agent rag-ngrok --no-pager --lines=3 || true

  echo
  echo "배포한 커밋: $(git rev-parse --short HEAD)  (포털 [공식 제출]의 main 최신 Commit과 같아야 함)"
  if [[ $START_NGROK -eq 1 ]]; then
    echo "다음: 노트북에서  uv run python -m src.ops.check_endpoint https://<고정 주소>  → 포털 [사전 테스트] → 제출"
  else
    echo "ngrok은 켜지 않았습니다. 전환할 때 노트북 ngrok을 끄고  bash deploy/deploy.sh  를 다시 실행하세요."
  fi
}

main "$@"
