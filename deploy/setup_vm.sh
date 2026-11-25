#!/usr/bin/env bash
# 오라클 VM 1회 설정 (docs/server-setup.md 2절). 저장소를 clone한 뒤 저장소 루트에서:
#   bash deploy/setup_vm.sh https://<우리 고정 주소>.ngrok-free.app
#
# 하는 일: 시간대 KST, git·uv·ngrok 설치, uv sync --frozen --all-groups, .env 권한 600, systemd 서비스 2개 설치.
# 하지 않는 일: 비밀값 입력(.env의 OPENAI_API_KEY, ngrok authtoken)은 사람이 직접 한다.
# 서비스는 켜지 않는다. rag-agent는 부팅 자동 시작만 등록하고, rag-ngrok은 전환할 때 deploy.sh가 켠다
# (노트북이 같은 고정 주소로 서비스하는 동안 VM이 재부팅돼도 주소를 뺏지 않게).
# 여러 번 실행해도 된다.
set -euo pipefail

NGROK_URL="${1:-}"
if [[ ! "$NGROK_URL" =~ ^https://[A-Za-z0-9.-]+$ ]]; then
  echo "사용법: bash deploy/setup_vm.sh https://<우리 고정 주소>.ngrok-free.app  (경로·끝의 / 없이)" >&2
  exit 2
fi
if [[ "$(id -u)" -eq 0 ]]; then
  echo "root가 아니라 ubuntu 사용자로 실행하세요 (필요한 곳만 sudo를 씁니다)." >&2
  exit 2
fi

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"
cd "$REPO"

echo "== 1/6 시간대·기본 패키지"
sudo timedatectl set-timezone Asia/Seoul
sudo apt-get update -y
sudo apt-get install -y git curl ca-certificates gnupg

echo "== 2/6 uv"
if ! command -v uv >/dev/null && [[ ! -x "$HOME/.local/bin/uv" ]]; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
"$UV" --version

echo "== 3/6 ngrok"
if ! command -v ngrok >/dev/null; then
  curl -sSL https://ngrok-agent.s3.amazonaws.com/ngrok.asc | sudo tee /etc/apt/trusted.gpg.d/ngrok.asc >/dev/null
  echo "deb https://ngrok-agent.s3.amazonaws.com bookworm main" | sudo tee /etc/apt/sources.list.d/ngrok.list >/dev/null
  sudo apt-get update -y
  sudo apt-get install -y ngrok
fi
NGROK="$(command -v ngrok)"
"$NGROK" version

echo "== 4/6 Python 패키지 (uv.lock 그대로)"
"$UV" sync --frozen --all-groups  # local 그룹(PDF·Chroma)은 기본 설치에서 빠져 있다

echo "== 5/6 비밀값 확인 (값은 출력하지 않음)"
if [[ ! -f .env ]]; then
  cp .env.example .env
fi
chmod 600 .env
missing=0
if ! grep -qE '^OPENAI_API_KEY=.+' .env; then
  echo "[할 일] nano .env 로 OPENAI_API_KEY=... 를 넣으세요."
  missing=1
fi
if ! "$NGROK" config check >/dev/null 2>&1 || ! grep -qs 'authtoken' "$HOME/.config/ngrok/ngrok.yml"; then
  echo "[할 일] ngrok config add-authtoken <토큰>  (ngrok 대시보드에서 복사)"
  missing=1
fi

echo "== 6/6 systemd 서비스 설치"
render() {
  sed -e "s|__USER__|$USER_NAME|g" -e "s|__REPO__|$REPO|g" -e "s|__UV__|$UV|g" \
      -e "s|__NGROK__|$NGROK|g" -e "s|__NGROK_URL__|$NGROK_URL|g" "$1"
}
render deploy/rag-agent.service.template | sudo tee /etc/systemd/system/rag-agent.service >/dev/null
render deploy/rag-ngrok.service.template | sudo tee /etc/systemd/system/rag-ngrok.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable rag-agent >/dev/null

echo
echo "설치 끝. 서비스는 아직 켜지 않았습니다."
[[ $missing -eq 1 ]] && echo "위 [할 일]을 먼저 끝내세요."
echo "다음: 노트북이 아직 서비스 중이면  bash deploy/deploy.sh --no-ngrok   (VM 안에서만 확인)"
echo "      전환할 때(노트북 ngrok을 끈 뒤)  bash deploy/deploy.sh"
