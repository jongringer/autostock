#!/usr/bin/env bash
# ============================================================================
# toss자동매매 (ALPHA SHIELD v3.4) — 메인 스마트폰(Termux) 전용 원클릭 실행기
#
# 사용법:
#   bash run_phone.sh           # 시작 (또는 상태 확인)
#   bash run_phone.sh start     # 최신 코드 업데이트 후 백그라운드 시작
#   bash run_phone.sh stop      # 백그라운드 봇 정지
#   bash run_phone.sh status    # 실행 여부 및 최근 로그 확인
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
      echo "✅ 실행 완료! (PID: $(cat "$PID_FILE"), http://127.0.0.1:${PORT}/performance)"
    else
      echo "⚠️  프로세스는 실행 중(PID: $(cat "$PID_FILE"))이지만 응답이 지연되고 있습니다. 로그 확인: bash run_phone.sh status"
    fi
  fi

  echo ""
  echo "👉 스마트폰 크롬 주소창에 아래 주소를 입력해 앱을 여세요:"
  echo "   http://127.0.0.1:${PORT}/performance"
  echo ""
  echo "💡 크롬 메뉴(⋮) → [홈 화면에 추가 / 앱 설치]를 누르면 바탕화면에서 바로 열립니다."
  echo "💡 이제 Termux 화면을 내려서 카톡·유튜브를 하거나 화면을 꺼도 백그라운드에서 계속 돌아갑니다."
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

  # Termux에서 브라우저 자동 열기 지원 시 바로 크롬 실행
  if command -v termux-open-url >/dev/null 2>&1; then
    termux-open-url "http://127.0.0.1:${PORT}/performance" 2>/dev/null || true
  fi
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

status_bot() {
  if is_running; then
    echo "🟢 실행 중 (PID: $(cat "$PID_FILE"), 주소: http://127.0.0.1:${PORT}/performance)"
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
  log|logs) tail -f "$LOG_FILE" ;;
  *)
    echo "사용법: bash run_phone.sh [start|stop|restart|status|log]"
    exit 1
    ;;
esac
