#!/usr/bin/env bash
# ============================================================================
# toss자동매매 (ALPHA SHIELD v3.4) — 메인 스마트폰(Termux) 전용 원클릭 실행기
#
# 사용법:
#   bash run_phone.sh           # 시작 (또는 상태 확인)
#   bash run_phone.sh start     # 최신 코드 업데이트 후 백그라운드 시작
#   bash run_phone.sh stop      # 백그라운드 봇 정지
#   bash run_phone.sh status    # 실행 여부 및 최근 로그 확인
#   bash run_phone.sh open      # 대시보드를 크롬으로 바로 열기
#   bash run_phone.sh reset     # 계좌 Kill Switch(Safe Halt) 해제
#   bash run_phone.sh log       # 실시간 로그 보기 (Ctrl+C 로 빠져나오기)
# ============================================================================
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

if [ -z "${ALPHA_MODE:-}" ] && [ -f "$DIR/.env" ]; then
  ENV_MODE="$(grep -E '^ALPHA_MODE=' "$DIR/.env" | tail -n1 | cut -d= -f2- | tr -d '[:space:]\r\"'\''')"
  [ -n "$ENV_MODE" ] && ALPHA_MODE="$ENV_MODE"
fi
MODE="${ALPHA_MODE:-paper}"
PORT="${ALPHA_PORT:-8080}"
PID_FILE="$DIR/state/phone_bot.pid"
LOG_FILE="$DIR/logs/phone_bot.log"
mkdir -p "$DIR/state" "$DIR/logs"

open_in_chrome() {
  # 안드로이드 기본 브라우저(네이버 앱 등) 대신 크롬(com.android.chrome)을 지정해 연다.
  # 크롬이 없거나 백그라운드 실행 제한으로 실패하면 termux-open-url 로 넘긴다.
  local url="$1" out=""
  if command -v am >/dev/null 2>&1; then
    out="$(am start -n com.android.chrome/com.google.android.apps.chrome.Main -a android.intent.action.VIEW -d "$url" 2>&1)" || true
    if ! printf '%s' "$out" | grep -qiE 'error|exception|unable'; then
      echo "🌐 크롬으로 화면을 열었습니다: $url"
      return 0
    fi
    out="$(am start -a android.intent.action.VIEW -p com.android.chrome -d "$url" 2>&1)" || true
    if ! printf '%s' "$out" | grep -qiE 'error|exception|unable'; then
      echo "🌐 크롬으로 화면을 열었습니다: $url"
      return 0
    fi
    echo "⚠️  크롬을 직접 열지 못했습니다 — 기본 브라우저로 엽니다."
  fi
  if command -v termux-open-url >/dev/null 2>&1; then
    termux-open-url "$url" >/dev/null 2>&1 || true
  fi
  echo "👉 스마트폰 크롬 주소창에 직접 입력하세요: $url"
  return 0
}

is_running() {
  if [ -f "$PID_FILE" ]; then
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
  fi
  return 1
}

start_bot() {
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
  echo "📱 toss자동매매 (ALPHA SHIELD v3.4) 스마트폰 엔진 준비 중..."
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

  # 1. Termux 절전 방지 (화면 꺼짐/카톡/통화 중에도 봇이 죽지 않게 보호)
  if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock || true
    echo "✅ 스마트폰 백그라운드 절전 방지(WakeLock) 활성화 완료"
  fi

  # 2. 파이썬 패키지 설치 확인
  if ! python -c "import yaml, tzdata" >/dev/null 2>&1; then
    echo "📦 필수 경량 패키지(PyYAML, tzdata) 설치 중..."
    pip install --quiet PyYAML tzdata
  fi

  # 3. GitHub 최신 버전 자동 동기화 (새 커밋이 반영되면 기존 파이썬 봇도 자동 재시작)
  local updated=0
  if [ -d "$DIR/.git" ]; then
    echo "🔄 GitHub 최신 버전 확인 중..."
    local old_head new_head
    old_head="$(git rev-parse HEAD 2>/dev/null || true)"
    if ! git pull --ff-only origin main; then
      echo "⚠️  git pull을 건너뛰었습니다 (로컬 변경 또는 오프라인 상태)"
    fi
    new_head="$(git rev-parse HEAD 2>/dev/null || true)"
    if [ -n "$old_head" ] && [ -n "$new_head" ] && [ "$old_head" != "$new_head" ]; then
      updated=1
    fi
  fi

  if is_running && [ "$updated" -eq 1 ]; then
    echo "♻️  최신 코드가 반영되어 기존 백그라운드 봇을 재시작합니다..."
    local old_pid
    old_pid="$(cat "$PID_FILE")"
    kill "$old_pid" 2>/dev/null || true
    for _ in 1 2 3 4 5; do
      kill -0 "$old_pid" 2>/dev/null || break
      sleep 0.5
    done
    kill -9 "$old_pid" 2>/dev/null || true
    rm -f "$PID_FILE"
  fi

  if is_running; then
    echo "🟢 이미 백그라운드에서 실행 중입니다! (PID: $(cat "$PID_FILE"))"
  else
    echo "🚀 백그라운드에서 봇 + 올인원 콕핏 서버 자동 시작 (모드: $MODE, 포트: $PORT)..."
    PYTHONPATH="$DIR/src" nohup python -m alpha_shield --mode "$MODE" --web --auto-start --port "$PORT" >>"$LOG_FILE" 2>&1 &
    echo $! > "$PID_FILE"
    local ready=0
    for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
      if ! is_running; then
        echo "❌ 서버가 시작 도중 종료되었습니다. 최근 로그:"
        tail -n 25 "$LOG_FILE" || true
        rm -f "$PID_FILE"
        exit 1
      fi
      if python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:${PORT}/api/health', timeout=1).read()" >/dev/null 2>&1; then
        ready=1
        break
      fi
      sleep 1
    done
    if [ "$ready" -eq 1 ]; then
      echo "✅ 실행 완료! (PID: $(cat "$PID_FILE"), http://127.0.0.1:${PORT}/)"
    else
      echo "⚠️  프로세스는 실행 중(PID: $(cat "$PID_FILE"))이지만 응답이 지연되고 있습니다. 로그 확인: bash run_phone.sh status"
    fi
  fi

  echo ""
  echo "👉 주소: http://127.0.0.1:${PORT}/   ("/performance" 도 같은 화면입니다)"
  echo ""
  echo "💡 크롬 메뉴(⋮) → [홈 화면에 추가 / 앱 설치]를 누르면 바탕화면에서 바로 열립니다."
  echo "💡 이제 Termux 화면을 내려서 카톡·유튜브를 하거나 화면을 꺼도 백그라운드에서 계속 돌아갑니다."
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

  # 자동 열기 — 기본 브라우저가 아니라 크롬으로 연다
  open_in_chrome "http://127.0.0.1:${PORT}/"
}

stop_bot() {
  if is_running; then
    local pid
    pid="$(cat "$PID_FILE")"
    kill "$pid" 2>/dev/null || true
    rm -f "$PID_FILE"
    echo "🛑 백그라운드 봇을 정지했습니다. (PID: $pid)"
  else
    echo "⚪ 현재 실행 중인 봇이 없습니다."
  fi
  if command -v termux-wake-unlock >/dev/null 2>&1; then
    termux-wake-unlock || true
    echo "🔓 절전 방지(WakeLock)를 해제했습니다."
  fi
}

reset_kill_switch() {
  # 계좌 Kill Switch(Safe Halt·api-errors 등)와 state/halt.flag 해제 — 실행 중이어도 바로 적용된다.
  PYTHONPATH="$DIR/src" python -m alpha_shield --reset-kill-switch
}

status_bot() {
  if is_running; then
    echo "🟢 실행 중 (PID: $(cat "$PID_FILE"), 주소: http://127.0.0.1:${PORT}/)"
  else
    echo "⚪ 정지 상태"
  fi
  if [ -f "$LOG_FILE" ]; then
    echo "--- 최근 로그 (10줄) ---"
    tail -n 10 "$LOG_FILE"
  fi
}

case "${1:-start}" in
  start)  start_bot ;;
  stop)   stop_bot ;;
  restart) stop_bot; sleep 1; start_bot ;;
  status) status_bot ;;
  open)   open_in_chrome "http://127.0.0.1:${PORT}/" ;;
  reset|reset-kill-switch|halt-off) reset_kill_switch ;;
  log|logs) tail -f "$LOG_FILE" ;;
  *)
    echo "사용법: bash run_phone.sh [start|stop|restart|status|open|reset|log]"
    exit 1
    ;;
esac
