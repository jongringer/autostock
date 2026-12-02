#!/usr/bin/env bash
# ============================================================================
# toss자동매매 (ALPHA SHIELD v3.4) — 메인 스마트폰(Termux) 전용 원클릭 실행기
#
# 사용법:
#   bash run_phone.sh           # 시작 (또는 상태 확인)
#   bash run_phone.sh start     # 최신 코드 업데이트 후 백그라운드 시작
#   bash run_phone.sh stop      # 백그라운드 봇 정지
#   bash run_phone.sh status    # 실행 여부 및 최근 로그 확인
#   bash run_phone.sh open      # 대시보드를 설치된 앱(PWA)으로 바로 열기
#   bash run_phone.sh reset     # 계좌 Kill Switch(Safe Halt) 해제
#   bash run_phone.sh log       # 실시간 로그 보기 (Ctrl+C 로 빠져나오기)
#
#   옵션: --no-open            화면 자동 열기 끔 (환경변수 AUTOSTOCK_NO_OPEN=1 과 동일)
#         AUTOSTOCK_APP_PKG=…  앱 패키지를 직접 지정 (자동 탐색이 안 될 때)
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

# ─────────────────────────────────────────────────────────────────────────────
# 대시보드 자동 열기 — 설치된 PWA(WebAPK) 앱만 단독으로 연다.
#   이전에는 크롬(com.android.chrome)을 강제로 열어서, 크롬 탭과 설치된
#   toss자동매매 앱이 동시에 2개 뜨는 문제가 있었다. 이제 크롬은 지정하지 않고
#   홈 화면에 설치된 앱(WebAPK)만 실행한다.
# ─────────────────────────────────────────────────────────────────────────────
dashboard_url() { printf 'http://127.0.0.1:%s/' "$PORT"; }

# 자동 열기를 껐는지 (--no-open 옵션 또는 AUTOSTOCK_NO_OPEN=1)
open_disabled() {
  case "${AUTOSTOCK_NO_OPEN:-0}" in
    1|y|Y|yes|YES|true|TRUE|on|ON) return 0 ;;
  esac
  if [ "${OPEN_DISABLED:-0}" -eq 1 ]; then return 0; fi
  return 1
}

# am start 를 실행하고, 화면이 실제로 열렸는지 돌려준다
am_started() {
  local out=""
  out="$(am start "$@" 2>&1)" || true
  # 이미 같은 화면이 떠 있으면 경고만 찍고 끝나는데, 이것도 정상 실행이다
  if printf '%s' "$out" | grep -qiE 'delivered to currently running|brought to the front'; then
    return 0
  fi
  if printf '%s' "$out" | grep -q 'Starting: Intent'; then
    return 0
  fi
  if printf '%s' "$out" | grep -qiE 'error|exception|unable to resolve|not started'; then
    return 1
  fi
  return 0
}

# 설치된 크롬 PWA(WebAPK) 패키지 목록
list_webapk_packages() {
  command -v pm >/dev/null 2>&1 || return 0
  pm list packages 2>/dev/null | tr -d '\r' | sed -n 's/^package:\(org\.chromium\.webapk\..*\)$/\1/p' | sort -u
}

# 이 주소(http://127.0.0.1:포트/)를 처리하는 컴포넌트 조회 (패키지/액티비티)
resolve_url_component() {
  local comp=""
  if command -v cmd >/dev/null 2>&1; then
    comp="$(cmd package resolve-activity --brief -a android.intent.action.VIEW -d "$(dashboard_url)" 2>/dev/null | tr -d '\r' | tail -n 1)" || comp=""
    case "$comp" in */*) printf '%s' "$comp"; return 0 ;; esac
  fi
  if command -v pm >/dev/null 2>&1; then
    comp="$(pm resolve-activity --brief -a android.intent.action.VIEW -d "$(dashboard_url)" 2>/dev/null | tr -d '\r' | tail -n 1)" || comp=""
    case "$comp" in */*) printf '%s' "$comp"; return 0 ;; esac
  fi
  return 0
}

# WebAPK 패키지가 우리 대시보드용인지 점수화 (dumpsys 권한이 없으면 0)
webapk_score() {
  local pkg="$1" dump="" score=0
  dump="$(dumpsys package "$pkg" 2>/dev/null | tr -d '\r')" || dump=""
  if [ -z "$dump" ]; then printf '0'; return 0; fi
  if printf '%s\n' "$dump" | grep -qiE "(127\.0\.0\.1|localhost):${PORT}"; then score=$((score + 40)); fi
  if printf '%s\n' "$dump" | grep -qiE '127\.0\.0\.1|localhost'; then score=$((score + 5)); fi
  if printf '%s\n' "$dump" | grep -qiE 'toss|autostock'; then score=$((score + 20)); fi
  if printf '%s\n' "$dump" | grep -q 'toss자동매매'; then score=$((score + 20)); fi
  printf '%s' "$score"
}

# 앱 패키지를 런처에서 여는 것과 같은 방식으로 단독 실행 (NEW_TASK | CLEAR_TOP)
launch_app_package() {
  local pkg="$1" out=""
  [ -n "$pkg" ] || return 1
  if command -v am >/dev/null 2>&1; then
    if am_started -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p "$pkg" -f 0x14000000; then
      return 0
    fi
    if am_started -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p "$pkg"; then
      return 0
    fi
  fi
  if command -v monkey >/dev/null 2>&1; then
    out="$(monkey -p "$pkg" -c android.intent.category.LAUNCHER 1 2>&1)" || true
    if printf '%s' "$out" | grep -q 'Events injected: 1'; then
      return 0
    fi
  fi
  return 1
}

open_dashboard() {
  local url="" comp="" pkg="" score=0 best="" best_score=0 count=0 first="" out=""

  url="$(dashboard_url)"

  if open_disabled; then
    echo "⏭️  화면 자동 열기를 껐습니다. 필요할 때 주소창에 입력하세요: $url"
    return 0
  fi

  # 0) 사용자가 앱 패키지를 직접 지정한 경우
  if [ -n "${AUTOSTOCK_APP_PKG:-}" ]; then
    if launch_app_package "$AUTOSTOCK_APP_PKG"; then
      echo "📱 설치된 toss자동매매 앱으로 열었습니다: $url"
      return 0
    fi
    echo "⚠️  지정한 앱 패키지(AUTOSTOCK_APP_PKG=$AUTOSTOCK_APP_PKG)를 열지 못했습니다."
  fi

  # 1) 이 주소를 처리하는 앱이 설치된 PWA(WebAPK)라면 → 그 앱만 단독 실행 (크롬 창 없음)
  comp="$(resolve_url_component)"
  if printf '%s' "$comp" | grep -q '^org\.chromium\.webapk\.'; then
    if command -v am >/dev/null 2>&1 && am_started -n "$comp" -f 0x14000000; then
      echo "📱 설치된 toss자동매매 앱으로 열었습니다: $url"
      return 0
    fi
    if launch_app_package "${comp%%/*}"; then
      echo "📱 설치된 toss자동매매 앱으로 열었습니다: $url"
      return 0
    fi
  fi

  # 2) 설치된 PWA(WebAPK) 패키지 탐색 — 127.0.0.1:포트 또는 toss자동매매 앱을 우선
  while IFS= read -r pkg; do
    [ -n "$pkg" ] || continue
    count=$((count + 1))
    [ -n "$first" ] || first="$pkg"
    score="$(webapk_score "$pkg")"
    [ -n "$score" ] || score=0
    if [ "$score" -gt "$best_score" ]; then
      best_score="$score"
      best="$pkg"
    fi
  done <<EOF
$(list_webapk_packages)
EOF
  if [ -z "$best" ] && [ "$count" -eq 1 ]; then best="$first"; fi
  if [ -n "$best" ] && launch_app_package "$best"; then
    echo "📱 설치된 toss자동매매 앱으로 열었습니다: $url"
    return 0
  fi

  # 3) 직접 특정하지 못했을 때 — 크롬을 강제하지 않고 안드로이드가 고르게 한다
  if command -v am >/dev/null 2>&1; then
    out="$(am start -a android.intent.action.VIEW -d "$url" -f 0x14000000 2>&1)" || true
    if ! printf '%s' "$out" | grep -qiE 'error|exception|unable'; then
      echo "🌐 화면을 열었습니다: $url"
      return 0
    fi
  fi
  if command -v termux-open-url >/dev/null 2>&1; then
    termux-open-url "$url" >/dev/null 2>&1 || true
    echo "🌐 화면을 열었습니다: $url"
    return 0
  fi
  echo "👉 스마트폰 주소창에 직접 입력하세요: $url"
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
  echo "💡 화면 자동 열기를 끄려면: bash run_phone.sh start --no-open (AUTOSTOCK_NO_OPEN=1)"
  echo "💡 이제 Termux 화면을 내려서 카톡·유튜브를 하거나 화면을 꺼도 백그라운드에서 계속 돌아갑니다."
  echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

  # 자동 열기 — 크롬 탭이 아니라 설치된 앱(WebAPK)만 단독으로 연다
  open_dashboard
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

# --no-open 같은 옵션을 먼저 걷어내고 명령만 남긴다
OPEN_DISABLED=0
ARGS=()
for _arg in "$@"; do
  case "$_arg" in
    --no-open|--no-browser|--no-open-url) OPEN_DISABLED=1 ;;
    *) ARGS+=("$_arg") ;;
  esac
done

case "${ARGS[0]:-start}" in
  start)  start_bot ;;
  stop)   stop_bot ;;
  restart) stop_bot; sleep 1; start_bot ;;
  status) status_bot ;;
  open)   open_dashboard ;;
  reset|reset-kill-switch|halt-off) reset_kill_switch ;;
  log|logs) tail -f "$LOG_FILE" ;;
  *)
    echo "사용법: bash run_phone.sh [start|stop|restart|status|open|reset|log] [--no-open]"
    exit 1
    ;;
esac
