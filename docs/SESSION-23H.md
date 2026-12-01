# 나스닥 23/5(23시간) 거래 대비 점검 — 2026-12-07 개시

> 2026-12-02 작성. 토스증권 Open API 스펙 `1.2.28`(로컬 `research/toss.json`)과 나스닥 공식 발표를 근거로 정리했습니다.

## 1. 무엇이 바뀌나 (확인된 사실)

| 항목 | 내용 | 출처 |
|---|---|---|
| 개시 | **2026-12-06(일) 21:00 ET** = **2026-12-07(월) 11:00 KST** | Nasdaq Newsroom 2026-10-23, Equity Trader Alert #2026-72 (2026-11-20) |
| 주간 운영 | 일요일 21:00 ET 개장 ~ 금요일 20:00 ET 마감 (주 5일, 23시간) | 동일 |
| 새 세션 | **야간 21:00~03:55 ET** | 동일 |
| 휴장 | 03:55~04:00 5분(열린 주문 전량 취소) · **20:00~21:00 1시간 정비** | 동일 |
| 기존 세션 | 프리 04:00~09:30 · 정규 09:30~16:00(개장·마감 크로스 유지) · 애프터 16:00~20:00 — 변화 없음 | 동일 |
| 참여 거래소 | Nasdaq, NYSE Arca, Cboe EDGX, MEMX, 24X (NYSE 본거래소는 미참여) | KMK Law 2026-10-20 |
| 야간 주문 규칙 | **지정가만** · 참조가 ±20% 가격밴드 · 분할·합병·티커변경·25% 이상 배당 등 9개 기업행위는 야간 정지 후 08:00 재개 | Nasdaq GTX FAQ · KMK Law |
| 거래일 | 21:00~자정 체결은 **다음 날 거래일**로 기록, 결제도 그 거래일 기준 | Nasdaq GTX FAQ |
| 휴장일 | 월~목 휴장이면 그날 21:00 개장해 다음 날 20:00 마감 | 동일 |

### 한국 시간(겨울, ET+14) 매매 시간표

| 세션 | ET | KST |
|---|---|---|
| 야간(23/5) | 21:00~03:55 | 11:00~17:55 |
| (5분 휴장) | 03:55~04:00 | 17:55~18:00 |
| 프리마켓 | 04:00~09:30 | 18:00~23:30 |
| 정규장 | 09:30~16:00 | **23:30~06:00** |
| 애프터마켓 | 16:00~20:00 | 06:00~10:00 |
| 정비 휴장 | 20:00~21:00 | 10:00~11:00 |

## 2. 이 시스템에 반영한 것 (2026-12-02)

1. **캘린더 = 설정값**: `config/market_calendar_2026.json`·`_2027.json` 의 `sessions` 블록이 프리·정규·애프터·야간 시각을 갖습니다.
   `overnight.since: "2026-12-06"` 이전 거래일에는 야간 창이 만들어지지 않습니다.
2. **`SessionWindow` 4세션 확장** (`src/alpha_shield/calendar.py`): `pre_start/pre_end`, `post_start/post_end`,
   `overnight_start/overnight_end`, `extended_session(now)` → `pre|regular|post|overnight|""`,
   `StaticUsCalendar.session_at(now)`(야간장은 자정을 넘으므로 당일·익일 창을 함께 본다).
3. **live 모드는 토스가 단일 출처**: `TossUsCalendar` 가 `market-calendar/US` 의 4세션
   (`dayMarket`·`preMarket`·`regularMarket`·`afterMarket`)을 그대로 읽습니다. 하드코딩한 시각은 폴백(정적 캘린더)뿐입니다.
4. **프리·애프터 시세 표시 + 갭 가드**: 보드 카드에 `PRE +1.2%` / `POST -2.4%`, 상단에 세션 요약 줄,
   개장 후 30분 `premarket-gap` 매수 금지(아래 `docs/HANDOFF.md` ⑩).
5. **화면 상단 배지**: `야간(23/5)` / `애프터마켓` / `장마감(1시간 휴장)` 표시(`docs/index.html`).

## 3. 아직 정규장 기준인 곳 (의도한 상태)

| 위치 | 지금 동작 | 23/5 영향 |
|---|---|---|
| `SessionGuard.evaluate` / `SessionWindow.entry_window` | 신규 매수 = 개장 +15분 ~ 14:45 ET | 야간·프리에는 주문하지 않으므로 변경 불필요 |
| `TossBroker._assert_fractional_window` | 금액·소수점 주문은 정규장 시작 ~ 15:00 ET | **토스 주문 API 에 세션 선택 파라미터가 없다** — `/api/v1/orders` 본문은 `clientOrderId·symbol·side·orderType·orderAmount\|quantity` 뿐(스펙 1.2.28). 야간은 지정가 전용이라 금액(시장가) 주문 자체가 성립하지 않는다 |
| `SessionWindow.premarket_flush_allowed` | 09:30~09:32 ET 예약 매도 | 정규장 개장 기준 그대로 |
| `indicators.US_AUCTION_WINDOW = (15:55, 16:00)` | 마감 동시호가 봉을 RVOL 에서 제외 | 정규장 마감이 그대로라 유지 |
| `intraday_bars(minutes=390)` | 정규장 390분만 사용 | 야간 봉을 섞으면 HOD·RVOL 창이 오염되므로 정규장 봉만 쓰는 게 맞다 |
| `config/guards.yaml session.*` | 개장·마감 유예 오프셋 | 설정값 |
| `strategy.entry.breakout_latest_entry_et: "14:00"` | 돌파 진입 시한 | 설정값 |
| `docs/index.html` 상단 배지(JS) | 프리/정규/애프터/야간/1시간 휴장 | 표시용 하드코딩(캘린더 API 미연결) |

## 4. 2026-12-07 이후 확인 체크리스트

1. **토스 `market-calendar/US`**: `dayMarket` 이 실제로 21:00~03:55 ET(겨울 KST 11:00~17:55)로 내려오는지.
   (스펙 예시는 `09:00~16:50 KST` — 토스 자체 데이마켓 시간이다.)
2. **Yahoo 1분봉(`includePrePost=true`)**: 21:00 이후 봉이 오는지. 오면 자동으로 `overnight` 세션으로 표시되고
   갭 기준은 그날 정규장 종가다. 안 오면 `POST`(20:00 마감) 값이 마지막으로 남는다.
3. **야간 봉 혼입**: 다음 날 09:30 개장 때 `intraday_bars` 에 전일 야간 봉이 섞여 HOD·RVOL 이 흔들리지 않는지.
4. **주문 거부 코드**: 개장 직후 첫 주문(09:32 갭하락 손절 등)이 `order-hours-closed`·`amount-order-outside-regular-hours` 로
   거부되지 않는지. 토스가 야간 접수를 허용하면 금액 주문이 다른 코드로 거부될 수 있다.
5. **화면**: 11:00~18:00 KST 에 상단 배지가 `야간(23/5)`, 10:00~11:00 에 `장마감(1시간 휴장)` 으로 뜨는지.
6. `python -m alpha_shield --check` 의 "연장시간" 줄과 갭 가드 임계 표시.

## 5. 되돌리는 법

- 연장시간 시세·갭 가드 전체 끄기: `config/guards.yaml` → `extended.enabled: false` (보드 `PRE/POST` 배지도 숨김).
- 야간 판정만 끄기: 캘린더 JSON 의 `sessions.overnight` 삭제(또는 `since` 를 미래 날짜로).
- 갭 가드만 끄고 표시는 유지: `extended.block_minutes_after_open: 0`.
