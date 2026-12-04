# ALPHA SHIELD v3.4 작업 인수인계 문서 (HANDOFF)

> 다른 컴퓨터의 Antigravity에서 **`docs/HANDOFF.md 읽고 다음 할 일 이어서 진행해줘`** 라고 입력하면 지금까지의 모든 대화 맥락과 설계 결정을 그대로 이어받아 작업을 시작할 수 있습니다.

---

## 1. 완료된 작업 및 커밋 이력 (`origin/main`)

현재 백엔드 매매 엔진(미국장 10종목 + 한국 코스피 10종목)과 리스크 가드, 테스트 스위트(**`477 passed, 1 skipped`**)는 100% 구현·검증되어 `origin/main`에 반영된 상태입니다.

### ⑯ 정밀 버그 3건 수정 · 진입 기준 균형 조정 · 돌파 VWAP 필터 · 15:00~16:00 로그 도배 해결 (`2026-12-05`)
1. **장중 고점(`HOD`) 정규장 1분봉 분리** (`src/alpha_shield/indicators.py` `today_regular_bars`, `loop.py`, `kr.py`, `web.py`):
   - `intraday_bars(390)` 응답에 전일 오후 봉·프리/야간 봉이 섞여 어제 고점을 오늘 HOD로 착각하던 버그를 제거해 오늘 정규장 봉(`09:30~16:00 ET`, 국장 `09:00~15:30 KST`)으로만 HOD·VWAP을 산출.
2. **토스 일봉 KST(`+09:00`) 타임존 실시간 동기화** (`indicators.py` `live_closes`):
   - `last_ts.astimezone(bar_tz).date()`로 변환해 미국장(`ET`)·국장(`KST`) 모두 당일 실시간 `RSI(2)`와 등락률이 어긋나지 않게 수정.
3. **기기 동기화 레코드 중복 주문 Kill Switch 오탐 제외** (`safety.py` `SYNTHETIC_ORDER_REASONS`):
   - `device-sync`, `manual-close`, `manual-close-partial` 장부 동기화 기록을 `OrderRateGuard` 및 `AccountKillSwitch.note_order_attempt`에서 제외.
4. **진입 기준 균형 조정 & 돌파 VWAP 필터** (`config/strategy.yaml`, `config/strategy_kr.yaml`, `entry.py`, `docs/index.html`, `docs/simulator.html`, `docs/sw.js` `v35`):
   - 눌림목 진입을 과도 완화(`0.90 / RSI 30 / 0.40×ATR`)에서 균형값 **`SMA200×0.93 · RSI(2)≤25 · 0.45×ATR`**(재전달 상한 `30`)로 조정해 2슬롯 조기 소진 방지.
   - 상승 거래량 돌파(`breakout`) 트랙에 **`현재가 ≥ 당일 VWAP`** 조건(`breakout-below-vwap`)을 추가해 가짜 돌파 차단.
   - **VWAP 붕괴 손절(`vwap_breakdown_pnl_pct`) `-2.0% → -3.5%` 완화**: 눌림목 물타기 구간(`-2.0%~-3.2%`)과 충돌해 물타기 전에 먼저 손절되던 모순 해소.
5. **15:00~16:00 ET(`closing-grace`) 15초 루프·로그 도배 해결 & PC 자동 업데이트** (`loop.py`, `run_pc.bat`):
   - 소수점 매수·매도가 모두 마감된 `15:00~16:00 ET` 구간에서는 15초 방어 루프를 끄고 **300초 저전력 대기**로 자동 전환.
   - 체결·메모·상태 변화 없는 동일 사이클 로그는 **5분에 1줄만 요약 출력**(`(이전 동일 상태 N회 생략)`).
   - `run_pc.bat` 기동 시 `git pull --ff-only origin main` 자동 최신화 추가.

### ⑮ 성과판 진입 기준 문구 복구 — 1번 완화안 정렬 (`2026-12-04`)
- **원인**: ⑭ 작업 커밋(`d839a21`)이 노트북의 예전 `docs/index.html` 사본을 그대로 올려, ⑬ 에서 반영한 완화안 문구가 두 곳에서 되돌아갔다. `config/strategy.yaml`·`strategy_kr.yaml` 은 그대로 완화안(`0.40`·`30`·`0.90`·재전달 `35`)이었지만 화면만 옛 기준을 보여 줬다.
  | 위치 | 되돌아간 값 | 복구 값 |
  |---|---|---|
  | `docs/index.html` 규칙표 `-rule-v` | `-0.52×ATR · RSI(2) ≤ 20 · SMA200×0.95` | **`-0.40×ATR · RSI(2) ≤ 30 · SMA200×0.90`** |
  | `docs/index.html` `signalProximity()` 근접도 RSI 점수 | `rsi <= 15` | **`rsi <= 30`** |
  | `src/alpha_shield/webui.py` `signalProximity()`(구 콕핏 `/cockpit`) | `rsi <= 15` | **`rsi <= 30`** (같은 화면 표시값이라 함께 정렬) |
- **유지**: ⑭ 의 기기 간 매매 오판 방지·`snapshot.vix`·임시 브라우저 프로필 제거·달러($) 기본 표기 등 기능·디자인 변경은 그대로다.
- **서비스워커**: `docs/sw.js` 캐시 `toss-board-v33` → **`v34`**. `tests/test_web.py` 에 규칙표 문구와 `config` 값이 같은 완화안을 가리키는 회귀 테스트(`test_board_html_shows_relaxed_entry_criteria`·`test_board_html_and_config_entry_criteria_agree`)를 추가.
- **교훈**: 노트북에서 `docs/index.html` 를 수정하기 전에 먼저 `git pull` 로 최신 사본을 받을 것. 화면 문구와 `config/` 값이 다른 기기에서 서로 덮어쓰지 않도록 이 두 테스트가 Guardian 역할을 한다.

### ⑭ 스마트폰↔노트북 기기 전환 시 가짜 출금 오판 수정 · 타 기기 보유 포지션 자동 이어받기 (`2026-12-04`)
- **원인**: 스마트폰에서 `AAPL`·`AMZN`(`$180.82`)을 매수해 예수금이 `$425.44 → $244.62`로 줄고 총자산이 `$425.65`가 된 뒤 노트북을 켜자, 노트북 DB에는 해당 매수 주문 기록이 없어 `detect_cashflow`가 예수금 감소를 `$180.82 출금`으로 잘못 자동 기록(`원금 $244.62`, `가짜 수익 +$181.03 / +74.00%` 표시)하고 보유 종목은 `reconcile-mismatch`로 잡힘.
- **수정**:
  1. **주식 매매분 입출금 오판 차단** (`src/alpha_shield/reporting/performance.py` `detect_cashflow`, `src/alpha_shield/web.py`): 예수금(`cash_usd`) 변동과 주식 평가금(`equity_usd - cash_usd`)이 반대 방향으로 상쇄될 때는 타 기기/앱 주식 매매로 판단해 가짜 입출금 기록을 차단하고 앵커만 갱신. `web.py`에서도 `reconcile_state` 불일치 시 `detect_flow` 비활성화.
  2. **타 기기 보유 포지션 자동 이어받기** (`src/alpha_shield/engine/manual_sync.py` `adopt_broker_positions`, `loop.py`, `web.py`): `live` 모드에서 브로커에만 존재하는 유니버스 보유 종목(및 타 기기 물타기 증액분)을 로컬 슬롯(`positions`)과 `device-sync` 매수 원장으로 자동 동기화해, 폰↔노트북 전환 시 불일치 정지 없이 손절·트레일링·승률 집계가 끊김 없이 이어지도록 보강.
  3. **기간 수익률 분모 및 미니 카드 부호 표기 수정** (`performance.py` `_bucket`, `docs/index.html`, `docs/sw.js` `toss-board-v32`): 오늘/이번 주/이번 달 수익률 분모를 누적손익이 아닌 기간 시작 자산(`equity_usd`)으로 바로잡고, 미니 필 부호 중복(`-+$0.11`, `++$181.03`) 버그 제거.
  4. **노트북 로컬 DB(`state/alpha_shield.db`) 복구 완료**: 오기록된 자동 출금(`$180.82`) 삭제 및 `equity_history` 원금 기준 `$425.44` 복원 → 실제 누적 수익 `+$0.21 (+0.05%)` 정상화.

### ⑬ 진입 기준 완화 — SMA200×0.90 · RSI(2)≤30 · 0.40×ATR (2026-12-03)
- **배경**: 12-01·12-02 이틀 연속 체결 0건. 10종목 중 5종목(`GOOGL`·`NVDA`·`CAT`·`TSM`·`AVGO`)이 `SMA200×0.95` 아래로 후보에서 제외되고, 남은 종목도 완만한 장이라 `-0.52×ATR` 눌림·`RSI(2)≤20` 을 못 채웠다. 사용자가 선택 카드에서 **"둘 다 완화"(1번)** 를 골라 반영했다.
- **변경 (`config/strategy.yaml` · `config/strategy_kr.yaml` 동일)**
  | 항목 | 이전 | 이후 |
  |---|---|---|
  | `entry.sma_floor_ratio` | 0.95 | **0.90** |
  | `entry.rsi_max` | 20 | **30** |
  | `entry.atr_drawdown_multiple` | 0.52 | **0.40** |
  | `entry.signal_redelivery_rsi_max` | 20 | **35** (`rsi_max + 5`) |
- **재전달 RSI 상한**: `SignalBook(repo, strategy.entry.signal_redelivery_rsi_max)` (`engine/loop.py`·`engine/kr.py`) 로 설정값을 그대로 받는다. `rsi_max` 만 올리고 이 값을 20으로 두면 신호 생성 직후 `rsi > 20` 으로 즉시 폐기되므로 반드시 `rsi_max` 보다 크게(35) 유지한다.
- **화면·문구 동기화**: `web.py`·`webui.py` 의 `below-sma-floor` 라벨(`SMA200×0.90 미달`), `docs/index.html` 규칙 표·근접도 RSI 점수(15→30), `docs/simulator.html` 상수(`mult:0.40`·`rsiMax:30`·`floor:0.90`·`redeliveryRsi:35`)·하단 규칙 문구, `README.md`·`docs/SPEC-KR.md`·`docs/AWS_DEPLOY_CHECKLIST.md`. 서비스워커 `docs/sw.js` 캐시 `toss-board-v30` → **`v31`**.
- **테스트**: `tests/test_entry.py`(rsi_max 30·임계 0.80·거시 부스트 1.30), `tests/test_kr_config.py`, `tests/test_kr_engine.py`(재전달 35) 갱신. 전체 `pytest` 통과.
- **주의**: 수치를 바꿨으므로 백테스트 기준값(2년 +48.68%, MDD -10.18%, 샤프 2.05)은 이 설정의 성과가 아니다. 진입이 잦아진 만큼 하락 추세 종목 편입 위험도 커진다.

### ⑫ Termux `start` 시 크롬 탭 + 설치 앱 중복 열림 수정 (2026-12-02)
- **증상**: `bash run_phone.sh start` 후 크롬 브라우저 창과 홈 화면에 설치한 `toss자동매매` 앱(PWA·WebAPK)이 **2개 동시에** 떴습니다.
- **원인**: `open_in_chrome()`이 `am start -n com.android.chrome/com.google.android.apps.chrome.Main` / `-p com.android.chrome`으로 **크롬을 강제 지정**해 URL을 열었고, 크롬이 `127.0.0.1:8080`(설치된 WebAPK의 scope)으로 넘기면서 앱까지 함께 열렸습니다.
- **수정 (`run_phone.sh` `open_dashboard()`)**: 크롬을 지정하지 않고 **설치된 앱만 단독 실행**한다.
  1. `cmd package resolve-activity --brief -a VIEW -d http://127.0.0.1:포트/` 결과가 `org.chromium.webapk.*`면 그 컴포넌트를 `am start -n … -f 0x14000000`(NEW_TASK|CLEAR_TOP)으로 실행.
  2. 아니면 `pm list packages`의 `org.chromium.webapk.*`를 훑어 `dumpsys package`에 `127.0.0.1:포트`·`toss자동매매`가 있는 앱을 골라 `am start -a MAIN -c LAUNCHER -p <pkg> -f 0x14000000` → 실패 시 `monkey -p <pkg> -c android.intent.category.LAUNCHER 1`. (dumpsys 권한이 막혀 후보가 하나뿐이면 그 앱 사용)
  3. 그래도 특정하지 못하면 크롬을 강제하지 않은 `am start -a VIEW -d <url> -f 0x14000000` → `termux-open-url` 순으로 폴백.
- **옵션**: `--no-open`(또는 `AUTOSTOCK_NO_OPEN=1`)로 자동 열기 끔, `AUTOSTOCK_APP_PKG=<패키지>`로 앱 직접 지정. `bash -n` 통과, `pytest` 전체 통과, `docs/PHONE_GUIDE.md` 2·4단계 문구 동기화.

### ⑪ 실전 로직 정밀 보강 & 2차 감사 최적화 (`/grill-me`, 2026-12-02)
1. **물타기(Add) 6중 방어막 적용** (`src/alpha_shield/engine/loop.py`, `src/alpha_shield/engine/kr.py`):
   - 미국장(`Engine._process_buys`): 신규 진입과 동일하게 **실적 D-1 · 8-K 공시 악재 · 뉴스 악재(`_symbol_guards`) · 당일 `-3×ATR` 비정상 급락(`add-abnormal-crash`) · 프리마켓 `-2.5%` 갭 급락(`add-premarket-gap`) · `RVOL ≥ 4.5x` 대량음봉 투매(`add-volume-dump-block`)** 6중 방어막을 물타기에도 전면 적용.
   - 코스피(`KrEngine`): 물타기 시에도 당일 `-3×ATR` 비정상 급락(`add-abnormal-crash`) 및 `RVOL ≥ 4.5x` 대량음봉 투매(`add-volume-dump-block`) 차단 동기화.
2. **프리마켓 예약 매도 ATR 손절 통일 & 개장 직전 15초 자동 변속** (`src/alpha_shield/engine/loop.py`):
   - `_queue_premarket_exits`: 정규장과 동일하게 `atr_pct`를 계산·전달해 변동성 큰 종목이 `-5.0%` 고정선으로 잘못 예약 매도되는 오판 제거.
   - `resolve_loop_interval`: 개장 전(`before-open`)이라도 예약 매도 큐가 있거나 보유 포지션이 있고 개장 5분 이내면 자동으로 `15초` 주기로 변속해 `09:30~09:32 ET` 집행 창 누락 방지.
3. **패닉 투매 조기 손절(`panic-dump-exit`) 본전 이하 제한** (`src/alpha_shield/strategy/exit.py`):
   - 수익권(`pnl > 0`) 포지션이 일시적 차익실현 눌림으로 강제 손절·당일 매수금지(EOD 쿨다운)되는 문제를 막기 위해 **`pnl <= 0%`(본전 이하)일 때만 발동**하도록 제한(수익권은 익절·트레일링에 위임).
4. **목표 수익률 연동 조기 트레일링 & 고정 익절 상한 해제** (`src/alpha_shield/strategy/exit.py` `early_trailing_trigger_pct`):
   - `early_trailing_on_profit: true`일 때 **불안장(`VIX ≥ 18`, 목표 `+5.0%`)은 `+4.5%`**, **강세장(`VIX < 18`, 목표 `+8.0%`)은 `+6.5%`** (`max(4.5%, tp_target_pct - 1.5%)`)에서 조기 트레일링(`고점 대비 -2.0%`)을 가동하고 고정 익절 상한을 해제해 강한 상승 추세를 끝까지 추적.

### ⑩ 프리·애프터마켓 갭 감시 + 나스닥 23/5(12/07) 대비 (2026-12-02)

#### ① 연장시간 시세 — 토스는 세션 구분이 없다 (스펙 1.2.28 확인)
- `/api/v1/prices` 응답 `PriceResponse` 는 **`symbol`·`timestamp`·`lastPrice`·`currency` 뿐**이다. 어느 세션 체결인지 표시하는 필드가 없어, 프리·애프터 현재가를 토스로는 구분할 수 없다.
- `/api/v1/market-calendar/US` 는 4세션(`dayMarket`·`preMarket`·`regularMarket`·`afterMarket`)의 시작·끝을 내려준다 → **시간대는 토스, 가격은 Yahoo 보조**로 조합했다.
- `YahooMarketData.extended_quotes(symbols)` (`marketdata/yahoo.py`): `includePrePost=true` 차트 1회/종목 → `parse_extended_quote()` 가
  프리·애프터·야간 체결가와 **정규장 종가 대비 갭**을 계산한다(프리 기준=직전 정규장 종가, 애프터·야간 기준=당일 정규장 종가).
  체결이 없으면 `None`(0%로 채우지 않음), 마지막 체결이 12시간보다 오래되면 `stale` 로 버린다(주말 오인 방지).
- `CompositeMarketData(primary=Toss, indices=Yahoo)` 가 `extended_quotes` 를 Yahoo 로 위임(`extended=` 인자로 교체 가능). `TossMarketData` 는 빈 사전.

#### ② 시그널 보드 표시 (`docs/index.html`, `/api/board`)
- 카드마다 **`PRE $97.20 -2.80%` / `POST $422.00 -0.70%`** 배지(가격+갭, 13.2px 굵게) + 갭 차단 시 `갭차단` 빨간 배지.
  카드를 펼치면 같은 값과 `갭 가드 차단/통과`가 상세 줄에 한 번 더 나온다.
- 보드 상단 요약 줄(`#extBar-us`): `애프터마켓 기준 QQQ -0.26% 상승 2 · 하락 8` / 갭 급락 시 빨간 배너로 "QQQ 갭 -1.8% 이하 → 개장 후 30분 신규 매수 정지".
- 방어막 목록에 `프리·애프터 갭 가드` 한 줄 추가. `docs/sw.js` 캐시 `toss-board-v30`.
- 봇 내장 페이지(`webui.py`)도 카드에 `프리마켓 $97.20 (-2.80%) · 갭차단` 한 줄을 붙인다.
- **정규장 중에는 PRE/POST 를 표시하지 않는다**(정규장 등락률과 섞지 않음).

#### ③ 개장 전 급락 가드 `premarket-gap` (`guards/gap.py` + `engine/loop.py`)
- 종목 갭 ≤ **-2.5%** → 그 종목만, QQQ 갭 ≤ **-1.8%** → 전 종목 **개장 후 30분**(=개장 유예 15분 + 추가 15분) 신규 매수 금지.
- 측정 시점: 개장 전(`before-open`)·마감 후(`after-close`)에 갭을 재어 `kv premarket_gap` 에 거래일과 함께 저장.
- 적용 시점: 개장 직후 창 안에서 그 값을 그대로 사용. 봇을 개장 직후에 켜 갭을 놓쳤다면 `session="pre"` 로 한 번 다시 읽는다.
- 전일 상태는 거래일이 다르면 무시. 시세를 못 받으면 **차단하지 않는다**(막는 건 기존 NQ·VIX·시세 가드).
- 설정 `config/guards.yaml → extended:` (`enabled`·`symbol_gap_block_pct`·`index_gap_block_pct`·`block_minutes_after_open`·`refresh_seconds`·`max_age_hours`).

#### ④ 나스닥 23/5(2026-12-07 개시) 대비 — `docs/SESSION-23H.md`
- `config/market_calendar_*.json` 에 `sessions`(프리 04:00~09:30 · 정규 09:30~16:00 · 애프터 16:00~20:00 · 야간 21:00~03:55, `since 2026-12-06`) 추가.
- `SessionWindow` 에 `pre_start/post_end/overnight_start/overnight_end`·`extended_session()`·`SessionEvaluation.extended` 추가,
  `StaticUsCalendar.session_at()` 추가. `TossUsCalendar` 는 4세션을 그대로 읽는다.
- **주문은 계속 정규장 기준**이다 — 토스 주문 API 에 세션 파라미터가 없고 야간은 지정가 전용(금액·시장가 주문 불가).
  하드코딩된 시각 전수 점검표와 12/07 확인 체크리스트는 `docs/SESSION-23H.md` 3·4장.

#### ⑤ 테스트
- `tests/test_extended.py` 22건 추가(프리/애프터/야간/stale/강제 pre 파싱 · 갭 가드 경계 · 엔진 차단·창 만료·전일 상태 무시 · 보드 표시 · 4세션 캘린더).
- 전체 **459 passed**, `scripts/smoke_web.py` 예외/500/JSON 오류 0건.

### ① 기본 하네스 점검 · AWS 배포 가이드 · 5대 코드 이슈 패치 (`28c8f16`)
- **AWS 24시간 운영 체크리스트**: `docs/AWS_DEPLOY_CHECKLIST.md` 작성 완료.
- **`.env` 자동 로딩**: `src/alpha_shield/config.py` (`load_dotenv_file`)에서 프로젝트 루트의 `.env`를 자동 로드하고 OS 환경변수가 우선하도록 패치.
- **입출금 반영 Kill Switch 보정**: `src/alpha_shield/state/repo.py` (`external_net_cashflow`, `effective_day_open`) 및 `src/alpha_shield/safety.py`에서 장중 입금·출금으로 인한 자산 변동을 손익/MDD에서 분리하여 출금 시 오작동(False Halt)이나 입금 시 손실 은폐가 발생하지 않도록 보정.
- **2027년 캘린더 확장**: `config/market_calendar_2027.json` (NYSE 휴장·조기폐장) 및 `config/macro_calendar_2027.json` (FOMC·CPI·NFP) 추가, 디렉터리/글롭 멀티 연도 로딩 지원.
- **`--mode live --web` 읽기 전용 대시보드 지원**: `src/alpha_shield/web.py`에서 `--loop` 프로세스가 실계좌를 돌리는 동안 `--web` 대시보드는 브로커 API 토큰 충돌 없이 로컬 SQLite 원장(`equity_history`, `positions`, `cashflows`)에서 실시간 자산을 읽어 표시(`source: "live-readonly"`).
- **성과판 문구 및 차트 수정**: `docs/index.html`과 `src/alpha_shield/webui.py`의 모든 `'입금 컨펌'`을 `'입금 확인'`으로 변경하고, 스파크라인/툴팁/시뮬레이터 라우트 보정.

### ⑧ 2026-12-01 미장 0건 진단 반영 — RVOL·급락 손절·Kill Switch·파라미터 정비 (`6581eae`~`d08da92`)

진단서: `autostock-diag/진단보고서-2026-12-01.md` (RVOL 0.03~116x 착시, 마감 동시호가 4~8x, Kill Switch `api-errors` 밤샘 잠금, 돌파 트랙 1분 신호 등)

1. **RVOL 재설계** (`indicators.volume_metrics`): 최근 5분 **중앙값** ÷ 직전 60분(상위 10% 절사) 평균. 오늘 세션 1분봉 15개 미만이면 미산출(`None`, 일봉 부분거래량 폴백 폐기), 마감 동시호가(미장 15:55~16:00 ET / 국장 15:20~15:30 KST)와 전일 세션 봉 제외.
2. **토스 `intraday_bars`**: 요청한 최근 `minutes` 봉만 정확히 슬라이싱.
3. **Kill Switch**: API 오류는 **최근 5분 안 6회**(성공 응답 시 연속 끊김)일 때만 발동, `api-errors` 잠금은 **30분 이상 오류 없이 정상 응답이 이어지면 자동 해제**(실제 장애 지속 시 fail-closed). 보드 상단 **"이번 사이클 매수 정지 중 (Kill Switch: …)"** 배너(`buy_halt`).
4. **눌림목 RSI(2) 15 → 20**, 사유 우선순위 `눌림 부족 → 추격 차단(RSI≥70) → RSI 과열`.
5. **손절 변동성 연동**: 눌림 단일 `max(-5.0%, -1.5×ATR%)`(상한 `-9.0%`), 물타기 `-3.5%`·돌파 `-3.0%` 유지. **조기 트레일링 +3.0% → +4.5%**.
6. **돌파 트랙**: `breakout_rsi_max 88 → 95`, 진입 시한 **14:00 ET**(`breakout_latest_entry_et`).
7. **급락 3중 조기 손절** (`strategy/crash.py`): `panic-dump-exit`(5~10분 -2.0%↓ + RVOL ≥ 2.5x) · `market-crash-tight-stop`(QQQ -2.0%↓ 또는 VIX ≥ 28 → 매수 정지 + 손절 -3.0%) · `vwap-breakdown-exit`(손익 -2%↓·고점 -3.5%↓·VWAP 아래 3봉). 장 초반 15봉 미만·거래량 0·시세 결측은 모두 미발동.
8. **코스피 분리**: 목표 익절은 국장 고정 `+5.0%`(`kr_take_profit_pct`, 미국 VIX 미사용), 급락 판정도 10종목 등락률 기반 자체 계산.
9. **설정 정리**: 미사용 `exit.force_exit_buffer_min` 제거(실제 마감 유예는 `guards.session.entry_close_buffer_min`), `signal_redelivery_rsi_max 25 → 20`.

### ② 미국·코스피 거래량 폭등(`RVOL`) 돌파 타점 및 눌림목 거래량 보강 (`d5c4144`)
- **장중·일봉 거래량 지표 (`volume_metrics`)**: `src/alpha_shield/indicators.py`
  - 장중 1분봉의 최근 5분 거래량 **중앙값**을 직전 60분(상위 10% 이상치 절사 평균) 기준 거래량과 비교해 `RVOL`(상대거래량 배수) 및 최근 5분 급등률(`surge_pct`) 산출 — 1분 스파이크·마감 동시호가(15:55~16:00 ET) 착시 차단, 오늘 세션 봉 15개 미만이면 RVOL 미산출(`None`, 일봉 부분거래량 폴백 폐기).
- **투트랙 진입 판정 (`evaluate_entry`)**: `src/alpha_shield/strategy/entry.py`
  - **공통 안전**: `주가 >= SMA200 × 0.90`, 장중 고점 대비 `-3.0 × ATR(20)%` 비정상 급락 당일 제외.
  - **트랙 A — 상승 거래량 돌파 (`entry_mode="breakout"`)**: `RVOL >= 2.5x` + 최근 급등률 `+0.8%` 이상 + 장중 고점 대비 `0.35%` 이내 밀착(윗꼬리 추격 방지) + `RSI(2) <= 88` 충족 시 진입. `SignalBook.housekeeping`에서 돌파 신호는 `RSI(2) > 25`여도 폐기되지 않도록 예외 처리.
  - **트랙 B — 눌림목 거래량 보강 (`entry_mode="pullback"`)**:
    - `RVOL >= 4.5x` 대량음봉(`surge_pct < 0`) 투매 봉은 `volume-dump-block`으로 진입 차단.
    - `RVOL >= 1.8x` 양봉 지지(`surge_pct >= 0`) 확인 시 슬롯 점수 `× 1.25` 가산.

### ③ 수익화 4대 구조 보강 (`/grill-me` 합의 사항 반영, `1f38b50`)
1. **돌파(`breakout`) 포지션 전용 리스크 관리 & 만기 전 조기 트레일링**
   - `Position.entry_mode` (`pullback` | `breakout`) 컬럼 추가 및 SQLite 자동 마이그레이션(`src/alpha_shield/models.py`, `src/alpha_shield/state/db.py`, `src/alpha_shield/state/repo.py`).
   - 돌파 포지션은 물타기 원천 금지(`breakout-no-add`) + 타이트한 전용 손절 `-3.0%` (`stop_loss_breakout_pct: 3.0`) 적용.
   - 모든 포지션(눌림·돌파 공통)이 만기(10거래일) 전이라도 **`+4.5%` 이상 수익 도달 시 즉시 조기 트레일링(`고점 대비 -2.0%`) 가동** (`early_trailing_trigger_pct: 4.5`).
2. **돌파 진입 슬롯 80% 사이징 (유휴 현금 해소 및 수익금 1.6배 확대)**
   - 눌림목은 기존 `50% 1차 + 50% 물타기` 유지.
   - 물타기가 없는 돌파(`breakout`) 진입은 슬롯 한도의 **`80%`**(`breakout_entry_ratio: 0.8`)를 1회 투입 (손절 `-3.0%` 기준 슬롯당 최대 손실 `-2.4%`로 눌림목 단일 손절 `-2.5%`보다 안전).
3. **한국 코스피(`KrEngine`) 일일 손실 브레이크 & 내장 시장 급락 가드**
   - 국장에도 일일 `-2.5%` 손실 도달 시 매도는 유지하고 당일 신규 매수만 멈추는 `DailyRiskGuard`(`risk:daily-loss-limit`) 적용.
   - 코스피 10대 종목 중 4종목 이상 시세 확보 시 평균 등락률 `<= -2.0%` 또는 과반(`>= 3종목`) 동반 `<= -2.5%` 급락이면 신규 매수를 차단하는 내장 시장 가드(`market:kospi-crash`) 적용.
4. **실시간 현재가 `RSI(2)` 동기화 & 당일 과열(`+5.0%` 초과) 돌파 추격 차단**
   - `live_closes()`(`src/alpha_shield/indicators.py`)를 통해 당일 일봉(`daily[-1]`) 종가를 실시간 현재가(`quote.last_price`)로 즉시 동기화하여 일봉 캐시(5~15분) 지연을 제거.
   - 전일 종가 대비 당일 상승률이 `+5.0%`를 초과(`breakout_max_daily_gain_pct: 5.0`)한 과열 종목은 거래량 돌파 추격 매수를 차단(`breakout-overextended`).

### ④ `toss자동매매` 웹·PWA 어플 디자인 프리미엄 고도화 (올인원 콕핏 에디션)
- **`docs/index.html` & `src/alpha_shield/webui.py` 전면 재설계**:
  - **상단 듀얼 시계 & 미장/국장 자동 점등 보드**: 한국 시각(KST)과 미국 동부 시각(ET) 딱 두 개의 큰 시계만 표시하고, 실시간 시각 계산으로 **`🇰🇷 국장 시작전 / 프리마켓 / 장중 / 애프터마켓`** 및 **`🇺🇸 미장 시작전 / 프리마켓 / 장중 / 애프터마켓`** 배지가 자동 전환되도록 구현(장중=빨간색 점등, 프리/애프터마켓=파란색 점등, 시작전=회색 점등). 각 배지 아래에는 **코스피 지수**와 **나스닥 지수**(전일 대비 등락률 `▲/▼ %`)를 작은 글씨로 함께 표시.
  - **원 페이지 올인원 콕핏(Cockpit)**: 한 화면에서 **[프리미엄 웰스 카드(수익·시드·입금 펀치 버튼 + 오늘/이번 주/이번 달 3단 미니 필) → 라이브 타겟 게이지 슬롯 2개 → 스마트 시그널 보드(18종목 레이더) → 누적 수익 곡선]**이 자연스럽게 이어지는 통합 구조로 개편.
  - **9:16 스마트폰 세로 화면 & PC 자동 감지 최적화**:
    - `detectDeviceMode()`로 PC 와이드 화면과 스마트폰 9:16 세로 화면을 실시간 감지해, 입금 모달이 PC에서는 2열 와이드 다이얼로그로, 스마트폰에서는 풀-블리드 바텀 시트로 자동 전환.
    - 투트랙 전략 표·코스피 규칙·펼치기(아코디언) 버튼·입금 프리뷰·스마트 시그널 보드를 모바일 9:16에서 상하(Top-Bottom) 표 구조로 배치해 한글이 세로로 한 글자씩 쪼개지는 현상을 원천 제거.
- **`src/alpha_shield/web.py` & `src/alpha_shield/marketdata/kr.py`**: 미국장/코스피 `/api/status` 응답에 `breakout_entry_usd`, 포지션별 `entry_mode`, 코스피 포지션 `trailing`, 나스닥(`NQ=F`)·코스피(`^KS11`) 지수 가격 및 전일 대비 등락률 노출 보강.
- **`docs/sw.js`**: PWA 캐시 버전 `toss-board-v17`로 범프.

### ⑤ 메인 스마트폰(Termux) 24시간 원클릭 서버 & 스마트 2단 기어 (`0c3e941`, `ca2ac3a`)
- **`run_phone.sh` & `docs/PHONE_GUIDE.md`**: 안드로이드 메인 스마트폰(Termux)에서 `termux-wake-lock` + `nohup` 백그라운드로 자동매매와 웹 대시보드를 동시 구동하는 원클릭 런처 및 가이드 작성.
- **보유 포지션 시 15초 초고속 손절·트레일링 방어 루프(스마트 2단 기어)**:
  - `src/alpha_shield/engine/loop.py` (`resolve_loop_interval`), `src/alpha_shield/engine/kr.py`, `src/alpha_shield/web.py` (`Runner._loop`) 일괄 적용.
  - 빈 슬롯/장 마감/휴장일에는 `interval_seconds`(기본 300초)로 저전력 스캔, 장중 + 보유 포지션 1개 이상일 때는 `fast_interval_seconds`(기본 15초)로 자동 변속.

### ⑥ 미장 집중 UI · 다우 가치주 추가 · 매도 보호형 킬스위치 · 푸시 알림 (`9bfa9d4`, `c1d447f`)
- **코스피 접기/펼치기 토글**: `docs/index.html` 및 `src/alpha_shield/webui.py`에서 기본값은 미장 전용(코스피·통합 탭 및 원화 입금 버튼 숨김), 시장 탭 우측 `🇰🇷 코스피 +` 버튼으로 언제든 펼치기/접기 가능(`localStorage` 저장). 상단 한국 시각·국장 상태·코스피 지수 보드는 유지.
- **미국장 유니버스 8 → 10종목 확장**: `config/strategy.yaml` 및 `config/guards.yaml`에 다우 대표 가치·굴뚝주 **`JPM`(JP모건, 0.9, CIK `19617`)**, **`CAT`(캐터필러, 0.9, CIK `18230`)** 추가.
- **매도 보호형 킬 스위치 & 외부 피드 완화**:
  - `config/guards.yaml`: `kill_switch.halt_sells: false`(킬스위치 발동 시에도 손절·트레일링·익절 매도는 유지, 신규 매수만 정지), `kill_switch.api_error_threshold: 6`, `filings.block_on_error: false`, `news.fail_closed: false`.
- **스마트폰 푸시 알림 지원**: `src/alpha_shield/engine/alerts.py` (`Alerter._send_webhook`)에서 **Discord 웹훅** 및 **ntfy.sh(`https://ntfy.sh/...`)** 포맷 자동 지원.

### ⑦ 스마트폰 실전 기동 안정화 · 원탭 제어 바 · 1초 직접 주기 설정 (`26d168d`, `28dadfc`, `13fee26`, `050833b`, `9cdb46b`)
- **0.5초 비동기 `--auto-start` & 헬스체크 대기**:
  - `src/alpha_shield/cli.py`: `--web --auto-start` 시 HTTP 포트(8080)를 즉시 열고 별도 데몬 스레드에서 `app.runner.start(...)`를 안전 가동.
  - `run_phone.sh`: `.env`의 `ALPHA_MODE` 자동 감지 + `/api/health` 200 OK 확인 후 브라우저 자동 오픈.
- **`live` 모드 `$380` 폴백 버그 수정**: `src/alpha_shield/web.py`에서 `mode == "live"`일 때 실계좌 미조회 시 `paper_starting_cash`($380) 대신 `$0.00`으로 표시.
- **`/performance` 한 화면 통합 제어 & 1초~3600초 직접 주기 설정**:
  - `src/alpha_shield/web.py`: `/performance` 요청 시 세션 토큰(`__ALPHA_TOKEN__`) 자동 주입, `POST /api/control`의 `action: "set-interval"` 지원(`1초~3600초` 스캔 / `1초~300초` 방어, `_wakeup`으로 즉시 반영 + SQLite `runner_intervals` 영구 저장).
  - `docs/index.html`: 시계 보드 바로 아래에 컴팩트 **봇 실시간 상태 바**(실행 상태 · 최근 체크 `HH:MM:SS` · 사이클 · 보유 슬롯 · 원탭 `▶ 시작/■ 정지` 버튼) 및 **`스캔 300초 ▾`** 클릭 시 열리는 직접 초 입력/프리셋 메뉴(`1초` 포함) 추가.

### ⑧ 첫 연결 시 누적 수익 오계산 수정 · 원금 기준 리셋 (`docs/sw.js` `toss-board-v26`)
- **증상**: 토스 계좌를 처음 제대로 연결했는데 성과판이 `누적 토탈 수익 −$1,700.00`, `원금 $2,125.44`, `현재 시드 $425.44` 로 표시(거래 0건).
- **원인**: `cashflows` 원장에 예전 테스트 입금($1,700)이 남아 있고, 최초 연결 시 잔고($425.44)가 `initial` 입금으로 또 기록되어 순입금이 $2,125.44로 부풀었습니다. 매매가 0건이라 그 차이는 손익일 수 없는데도 `투자 손익 = 자산 − 순입금` 이 그대로 −$1,700 을 냈습니다. 화면의 `0.00%` 는 기간 손익률(분모 0)이라 금액과 기준이 달랐습니다.
- **수정**
  - `reporting/performance.py`: `reset_capital_basis()`(입출금·자산곡선·당일기준 초기화 후 지금 잔고를 기준 1건으로 기록), `reconcile_capital_basis()`(체결 원장이 **한 건도 없고** 원금과 잔고가 $1 넘게 다를 때 **한 번만** 자동 보정, KV `capital_baseline_reset` 로 재발 방지).
  - `web.py`: `performance_view`/`_kr_performance_view` 에서 실계좌를 읽었을 때 자동 보정, `POST /api/cashflows {action:"reset_baseline"}` 로 '원금 기준 리셋'(금액 생략 시 실계좌 잔고를 직접 읽음).
  - `state/repo.py`: `clear_cashflows(currency)`, `clear_equity_history()`, `clear_day_state()` 추가(일손실 가드 분모가 옛 원금으로 남아 첫날 Kill Switch 가 멈춰 서는 것 방지).
  - `docs/index.html`: 입출금 내역 시트에 **합계(원금·입금·출금)** 행과 **원금 기준 리셋** 버튼 추가, 봇 연결 시 오프라인 시뮬레이션 입출금은 `ts_local_flows_archive` 로 보관 후 비움, 누적 기간 손익률은 `lifetime_pnl_pct` 로 표시(금액과 % 기준 일치), 원금 줄에 `연결 시 잔고 기준` 표기.
- **검증**: 스크린샷 재현 데이터($1,700 + $425.44, 0건)로 수정 전 `−$1,700.00 / 원금 $2,125.44` → 수정 후 `$0.00 / 0.00% / 원금 $425.44` 확인. `pytest -q` **382 passed**.

### ⑨ 윈도우 PC(집 노트북) 원클릭 실행기 & 원격 야근 대응 환경 (`run_pc.bat`)
- **`run_pc.bat`**: 가상환경(`.venv`) 자동 감지, `.env` 검증, `state/ARMED` 자동 보장, 브라우저 대시보드 자동 오픈(`http://127.0.0.1:8080/performance`), 실전 백그라운드 자동 기동(`--mode live --web --auto-start`).
- **야근 및 IP 분리 원칙**: 회사 방화벽이나 LTE로 폰 IP가 변경될 때, 고정 집 IP를 가진 집 노트북으로 매매를 위임. 토스 API 1토큰 제약에 따라 **"폰과 PC 동시 가동 금지(1계좌 1기기)"** 원칙 준수 (Chrome 원격 데스크톱 또는 출근 전 기동 방식 권장).

---

## 2. 현재 운영 환경 및 테스트 상태 (`2026-11-30`)

- **최신 브랜치**: `origin/main` (모든 코드·테스트·PWA 반영 완료)
- **전체 테스트**: `pytest -q` 기준 **`382 passed`** (모두 통과)
- **스마트폰(안드로이드 Termux) 운영 및 보안 세팅 완료 (`2026-11-30`)**:
  - 위치: `~/autostock`, `.env`에 `ALPHA_MODE=live`, `LIVE_ORDERS=true`, 신규 재발급 토스 Open API 키 및 `SEC_USER_AGENT` 설정 완료 (`chmod 600 .env` 권한 잠금 + 기존 `state/toss_token.json` 초기화 + `state/ARMED` 이중 잠금 해제).
  - `~/.bash_profile` + `~/.bashrc` 연동으로 **Termux 아이콘 터치 한 번 = 자동 업데이트 + 백그라운드 `live` 시작 + 앱 화면 자동 오픈**, 상단 알림바 **`Exit`** 터치 = 완전 종료 (보유 주식은 유지).
  - 신규 API 키로 토스 실계좌 연결(`TossBroker.account()`) 최종 인증 통과 (달러 환전·입금 시 동적 시드로 자동 매매 가동, 추가 입금·수동 매도·출금 모두 자동 동기화 및 입출금 분리 보정).

---

## 3. 다른 컴퓨터에서 이어서 작업할 때 안내

1. 새 컴퓨터에서 저장소를 최신화합니다: `git pull origin main`
2. AI 에이전트(Antigravity 등)에게 아래와 같이 요청하세요:
   > **`docs/HANDOFF.md 읽고 현재 상태 파악한 뒤, [원하는 수정/업그레이드 내용] 진행해줘`**
3. 수정 후 `pytest -q`로 전체 테스트 통과 확인 → `git push origin main` 하면, 스마트폰에서는 Termux를 껐다 켜기만 해도(`git pull`) 최신 코드가 자동 반영됩니다.
