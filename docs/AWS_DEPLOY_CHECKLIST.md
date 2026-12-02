# ALPHA SHIELD v3.4 (`toss자동매매`) 점검 보고서 & AWS 24시간 운영 가이드

작성일: 2026-11-29  
대상 저장소: `https://github.com/jongringer/autostock` (`alpha-shield 3.4.0`)

---

## 1. 하네스 전체 동작 점검 결과

### 1-1. 정상 작동 확인 항목
- **단위·통합 테스트 (`pytest`)**: 회귀 테스트 포함 전수 통과 확인 (POSIX `chmod 0600` 및 `fcntl.flock`은 AWS Linux 환경에서 정상 활성화).
- **동적 시드 비례 계산 (`dynamic_proportional`)**: `src/alpha_shield/config.py`, `src/alpha_shield/strategy/sizing.py`
  - 안전 버퍼 `max(총자산 × 15%, $55)` → 운용 가능 자금 2슬롯 분할 → 1차 매수 `50%` / 물타기 `50%`, 최소 주문금 `$10` 미만 진입 보류 규칙이 설계서 예시(`$380 → $80.75`, `$1,000 → $212.50`, `$5,000 → $1,062.50`)와 정확히 일치합니다.
- **입출금 분리 원장 (`cashflows`)**: `src/alpha_shield/reporting/performance.py`
  - `live` 모드(포지션 정합 확인 시)에서 주문으로 설명되지 않는 `$1` 초과 예수금 변동을 자동 감지해 입금/출금 원장에 기록하며, 수익률(%)·성과판 MDD·계좌 Kill Switch 모두 누적 순입금을 보정한 기준으로 계산합니다.
- **매매 전략·다중 방어막·세션 프로토콜**: `config/strategy.yaml`, `config/guards.yaml`, `src/alpha_shield/engine/loop.py`
  - 유니버스 8종목(`NVDA`, `TSLA`, `AMZN`, `TSM`, `AVGO`, `QQQ`, `AAPL`, `GOOGL`), 5분 주기(`300초`), 미국 정규장 소수점 마감(`15:00 ET`), 선제 청산(`14:50~14:58 ET`), 프리마켓 예약 매도 큐(`09:30~09:32 ET`), 오버나잇 손절(`09:32 ET` 이후).
  - 1차 진입(`SMA200 × 0.90`, 장중 고점 대비 `-0.40 × ATR(20)%`, `RSI(2) ≤ 30`, `-3.0 × ATR` 비정상 급락 당일 제외, 점수 `2.5배` 상한 캡), 물타기(2시간/익거래일 경과, `max(1.5%, 0.8 × ATR)`, `RSI(2) ≤ 35`, 최대 1회).
  - 청산(`VIX < 18 → +8%` / `VIX ≥ 18 → +5%`, 단일 손절 `max(-5.0%, -1.5×ATR%)`(상한 `-9.0%`) / 물타기 후 `-3.5%` / 돌파 `-3.0%` + 손절 당일 EOD 재진입 금지, 10거래일/14달력일 시간청산, `+4.5%` 조기 트레일링·`+3.0%` 만기 트레일링 전환, 급락 3중 방어 `panic-dump-exit`/`market-crash-tight-stop`/`vwap-breakdown-exit`).
  - 다중 방어막(시장 NQ/VIX, 세션, Nasdaq 실적 D-1, SEC 8-K, Yahoo RSS 뉴스, FOMC/CPI/NFP 거시 `+0.5%p`, 시세 지연/이상 틱 교차검증, 현금계좌 T+1 GFV / 마진계좌 PDT) 및 계좌 Kill Switch(일손실 `-4%`, MDD `-12%`, 5분 중복주문, API 3연속 오류, 잔고 불일치 → Safe Halt).
  - 실주문 이중 잠금(`LIVE_ORDERS=true` + `state/ARMED`) 정상 작동.
- **CLI 및 내장 웹 대시보드 기동**: `--check`, `--mode dry-run --once`, 내장 웹(`/`, `/performance`, `/simulator.html`, `/api/health`, `/api/performance`, `/api/status`, GitHub Pages CORS 헤더) 모두 HTTP 200 정상 응답 확인.

---

### 1-2. 실계좌·AWS 투입 전 코드 패치 완료 내역 (5건 + UI 문구)

| 상태 | 항목 | 수정 파일 | 조치 내용 |
| --- | --- | --- | --- |
| **완료** | ① `.env` 자동 로딩 | `src/alpha_shield/config.py`, `deploy/healthcheck.sh` | `load_settings()`가 프로젝트 루트 `.env`를 자동 파싱(`os.environ` 우선)하고 `healthcheck.sh`에서도 `.env` 로드 |
| **완료** | ② 입출금 반영 Kill Switch 보정 | `src/alpha_shield/safety.py`, `src/alpha_shield/state/repo.py`, `src/alpha_shield/engine/loop.py` | 일손실(`-4%`) 및 누적 MDD(`-12%`) 판정 시 입출금 변동분을 보정해 출금 오발동 및 입금 손실 은폐 방지 |
| **완료** | ③ 2027년 캘린더 확장 대응 | `config/market_calendar_2027.json`, `config/macro_calendar_2027.json`, `src/alpha_shield/calendar.py`, `src/alpha_shield/marketdata/macro.py`, `config/guards.yaml` | 2027년 NYSE 휴장일·조기폐장 및 FOMC/CPI/NFP 일정을 추가하고 `config/*_calendar_*.json` 전체 자동 병합 |
| **완료** | ④ `--loop` 실행 중 `--web` 읽기 전용 조회 | `src/alpha_shield/web.py` | 별도 프로세스로 `--mode live --loop` 구동 중일 때 `--mode live --web`이 토큰 충돌 없이 DB와 실시간 시세로 계좌·성과판을 읽기 전용 표시 |
| **완료** | ⑤ 성과판 차트·라우트·문구 수정 | `docs/index.html`, `src/alpha_shield/web.py` | 수익 그래프 툴팁 환율 중복 곱셈·통화·부호 수정, MDD 스파크라인 원금 보정, `/simulator.html` 정적 라우트 추가, 입출금 입력 모달 버튼을 `확인`으로 변경 |

---

## 2. AWS 24시간 클라우드 배포 시 핵심 주의사항

### 2-1. 네트워크 & 토스증권 Open API 제약
1. **Elastic IP(고정 공인 IP) 또는 Lightsail Static IP 필수**
   - 토스증권 Open API는 등록된 허용 IP가 아니면 토큰 발급(`access_denied`)과 모든 호출(`403 ip-not-allowed`)을 차단합니다.
   - 일반 EC2 기본 퍼블릭 IP는 인스턴스를 **중지(Stop) 후 시작(Start)하면 IP가 변경**되어 장중에 API 3연속 오류로 Kill Switch가 발동합니다. 반드시 고정 IP를 할당해 토스 WTS `설정 > Open API > 허용 IP`에 등록하세요.
2. **서울 리전(`ap-northeast-2`) 권장**
   - 토스증권 서버와의 네트워크 지연이 가장 짧고, 국내 금융 API의 해외 데이터센터 IP 차단 위험을 피할 수 있습니다.
3. **단일 프로세스 원칙 엄수 (토큰 충돌 방지)**
   - 토스 OAuth 토큰은 `client_id`당 **1개만 유효**하며 재발급 즉시 이전 토큰이 폐기됩니다.
   - AWS에서 `live` 봇이 돌고 있을 때 로컬 노트북이나 다른 터미널에서 같은 API 키로 `live` 주문 루프를 실행하지 마세요. (웹 조회만 필요할 때는 `--web` 안에서 루프를 시작하지 않고 읽기 전용으로만 열어야 합니다.)

### 2-2. AWS IP에 대한 외부 무료 데이터 차단 (`fail-closed` 함정)
이 하네스는 매수 가드가 **모두 `fail-closed`(확인 불가 시 매수 전면 차단)**입니다. AWS 데이터센터 IP 대역은 외부 무료 API에서 차단당하기 쉬우므로 아래 항목을 반드시 점검해야 합니다.
- **SEC EDGAR (`data.sec.gov`, `www.sec.gov`)**: `.env`의 `SEC_USER_AGENT`가 기본 예시(`you@example.com`) 그대로이면 403 차단되어 개별주 7종목(QQQ 제외) 매수가 영구 보류됩니다. 반드시 본인 이메일을 넣으세요.
  - 예: `SEC_USER_AGENT=alpha-shield/3.4 (본인이메일@gmail.com)`
- **Nasdaq 실적 캘린더 (`api.nasdaq.com`) & Yahoo Finance (`query1.finance.yahoo.com`)**: AWS 공유 IP에서 403 또는 429가 뜨면 `earnings-calendar-unavailable` / `market-data-unavailable` / `news-unavailable` 사유로 매수가 멈춥니다.
- **배포 직후 필수 테스트**: 미국 정규장 시간대에 아래 명령을 실행해 `logs/decisions-YYYY-MM-DD.jsonl`의 `blocked` 목록에 데이터 조회 실패 사유가 없는지 확인하세요.
  ```bash
  cd /opt/autostock
  ./.venv/bin/python -m alpha_shield --mode dry-run --once
  ```

### 2-3. 웹 대시보드 & 스마트폰 PWA 연결 보안
- **AWS 보안 그룹(Security Group)에 `8080` 포트를 `0.0.0.0/0`(전체 공개)으로 열지 마세요.**
  - `/api/performance`(잔고·수익 조회)와 `/api/cashflow`(입출금 추가/삭제)는 `Origin: https://jongringer.github.io` 헤더만 있으면 토큰 없이 허용되므로(외부에서 헤더 위조 가능), 공인망에 노출하면 계좌 정보 유출 및 원장 변조 위험이 있습니다.
  - 또한 GitHub Pages(`https://...`)에서 `http://<AWS-IP>:8080` 주소는 브라우저 **Mixed Content 차단** 및 프론트엔드 보안 검증(`docs/index.html`)에 의해 연결이 거부됩니다.
- **안전한 연결 방법**:
  - **PC 접속**: 보안 그룹은 `22번(SSH, 내 IP만)`만 열고 SSH 포트포워딩으로 접속
    ```bash
    ssh -i my-key.pem -L 8080:127.0.0.1:8080 ubuntu@<Elastic-IP>
    # 이후 브라우저에서 http://127.0.0.1:8080 또는 http://127.0.0.1:8080/performance 접속
    ```
  - **스마트폰 PWA 외부 접속**: **Tailscale**(무료 메시 VPN + `tailscale serve` 자동 HTTPS)을 쓰거나, 개인 도메인 + Caddy/Nginx HTTPS 리버스 프록시(접근 제한 설정 필수)를 앞단에 두어 `https://...` 주소로 연결하세요.

### 2-4. 인스턴스 사양 · 데몬 · 재부팅 · 백업 체크리스트
1. **메모리 부족(OOM) 방지 (서버측 자동 손절 부재 대비)**
   - 소수점 주식은 증권사 서버측 조건부 자동 손절 주문이 불가능해 **봇이 살아있어야만 시장가 손절을 집행**합니다.
   - `t4g.small` / `t3.small`(2GB RAM) 이상을 쓰거나, 프리티어 `micro`(1GB RAM) 사용 시 반드시 **2GB Swap 파일**을 생성해 OS 패치 중 프로세스가 강제 종료되지 않게 하세요.
2. **Ubuntu 자동 재부팅(`unattended-upgrades`) 시간대 주의**
   - 기본 자동 재부팅 시각(한국 새벽)은 **미국 정규장 시간대**와 겹칩니다. `09:30~09:32 ET`(프리마켓 예약 매도 집행)나 `14:50~14:58 ET`(선제 청산)에 서버가 재부팅되면 매도 타이밍을 놓칩니다(`premarket-queue-missed`).
   - 자동 재부팅을 비활성화하거나 **일요일 오후(KST)**로 고정하세요.
3. **NTP 시간 동기화 확인**
   - 세션 판정과 시세 신선도(`max_quote_age_seconds: 900`)가 서버 시계에 의존하므로 `chronyc tracking` 또는 `timedatectl status`로 `System clock synchronized: yes`인지 확인하세요(로그 확인 편의를 위해 `sudo timedatectl set-timezone Asia/Seoul` 권장).
4. **`systemd` 및 `watchdog.sh` 계정 권한 일치**
   - `deploy/alpha-shield.service`의 `User=`, `Group=`, `WorkingDirectory=`를 실제 EC2 계정·경로(예: `ubuntu`, `/opt/autostock`)에 맞게 수정하고 `chmod 600 .env`로 권한을 잠그세요.
   - `deploy/watchdog.sh`를 `root` cron에서 돌릴 경우 `logs/alerts.jsonl`이 `root` 소유로 생성되어 봇 프로세스가 쓰기 권한 오류를 겪을 수 있으니 파일 소유권(`chown`)과 실행 계정에 주의하세요.
5. **알림 웹훅(`ALERT_WEBHOOK_URL`) 연동 형식**
   - `src/alpha_shield/engine/alerts.py`는 `{"text": "..."}` JSON 본문을 전송합니다.
   - **Slack Incoming Webhook**은 그대로 호환되며, **Discord 웹훅** 사용 시에는 URL 끝에 반드시 `/slack`을 붙여야 정상 수신됩니다.
6. **SQLite 무중단 백업**
   - `state/alpha_shield.db`는 WAL 모드(`*.db-wal`, `*.db-shm`)로 동작하므로 실행 중 단순 `cp` 복사는 파일 손상 위험이 있습니다. 아래 명령으로 백업본을 만든 뒤 S3 등으로 보관하세요.
     ```bash
     sqlite3 /opt/autostock/state/alpha_shield.db ".backup /opt/autostock/state/backup-$(date +%F).db"
     ```

---

## 3. 실전 전환 단계별 순서 (권장)

1. 패치된 코드 변경분 GitHub 푸시 (GitHub Pages `docs/index.html` 자동 반영)
2. AWS 서울 리전 인스턴스 생성 + **Elastic IP 연결** + Swap 2GB 설정 + 자동 재부팅 시간 조정
3. 토스증권 WTS → Open API 키 발급 및 **Elastic IP 허용 등록**, 계좌에 달러 환전 입금
4. `.env` 작성(`LIVE_ORDERS=false`, `SEC_USER_AGENT` 본인 이메일, `ALERT_WEBHOOK_URL` 설정) 및 `chmod 600 .env`
5. 미국 정규장 시간대에 `dry-run` 1회~수일 실행하여 외부 가드(Yahoo/SEC/Nasdaq) 차단 여부 검증
6. `paper` 모드로 최소 1~2주 모의 운용 후 이상 없을 때 `LIVE_ORDERS=true` + `touch state/ARMED`로 실주문 전환
