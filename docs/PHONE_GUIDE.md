# 📱 지금 쓰는 메인 스마트폰에서 `toss자동매매` 24시간 돌리기 가이드

지금 사용하시는 메인 안드로이드 스마트폰(갤럭시 등)에 무료 앱인 **Termux(터먹스)**만 설치하면, **전화·카톡·유튜브를 쓰거나 휴대폰 화면을 꺼 두어도** 배터리와 데이터를 거의 쓰지 않고(5분에 한 번 몇 KB 텍스트만 통신) 백그라운드에서 24시간 자동매매와 올인원 콕핏 화면이 돌아갑니다.

---

## 1단계. 스마트폰에 Termux 설치 & 배터리 제한 해제 (최초 1번만)

1. 스마트폰 크롬에서 **Termux 공식 APK**를 받아 설치합니다.
   - 다운로드 주소: https://f-droid.org/repo/com.termux_1020.apk (또는 F-Droid 스토어에서 `Termux` 검색)
   *(※ 구글 플레이스토어 버전은 구버전이므로 위 F-Droid 공식 버전을 권장합니다.)*
2. **가장 중요 (카톡·화면 꺼짐 시에도 안 꺼지게 하기)**:
   - 스마트폰 **`설정 → 애플리케이션 → Termux → 배터리`** 로 들어갑니다.
   - **`제한 없음`** (백그라운드 사용 제한 안 함)을 선택합니다.

---

## 2단계. Termux 열고 최초 1회 설치 (복사 → 붙여넣기)

스마트폰에서 **Termux** 앱을 열고, 아래 명령어 블록을 통째로 복사해서 붙여넣고 엔터를 누릅니다:

```bash
pkg update -y && pkg install -y python git
git clone https://github.com/jongringer/autostock.git
cd autostock
bash run_phone.sh start
```
*(※만약 저장소가 비공개(Private)여서 아이디/토큰을 물어보면 GitHub 아이디와 토큰을 입력하거나, 잠시 저장소를 Public으로 바꾼 뒤 실행하면 바로 받아집니다.)*

설치가 끝나면 **Termux가 `http://127.0.0.1:8080/` 화면을 자동으로 띄워 줍니다.**
`run_phone.sh`는 홈 화면에 설치된 **`toss자동매매` 앱(PWA)만 단독으로** 엽니다. 크롬 탭을 따로 띄우지 않아 창이 2개 뜨지 않습니다.
(앱을 아직 설치하지 않았을 때만 기본 브라우저로 한 번 열립니다. 화면 자동 열기를 끄려면 `bash run_phone.sh start --no-open` 또는 `AUTOSTOCK_NO_OPEN=1`.)

---

## 3단계. 스마트폰 바탕화면에 `toss자동매매` 앱 아이콘 만들기

1. 스마트폰 크롬에서 `http://127.0.0.1:8080/` 화면(성과판 `TOSS자동매매`)이 열리면, 화면 상단의 **`[⬇ 앱 설치]`** 버튼(또는 크롬 우측 상단 메뉴 `⋮` → **`홈 화면에 추가 / 앱 설치`**)을 누릅니다.
   - `http://127.0.0.1:8080/performance` 도 같은 화면입니다. 어느 주소로 설치해도 앱은 항상 이 최신 화면으로 열립니다.
2. 이제 스마트폰 홈 화면에 **`toss자동매매` 전용 앱 아이콘**이 생깁니다!
3. 앞으로는 크롬 주소창을 칠 필요 없이 바탕화면의 **`toss자동매매` 앱 아이콘만 터치**하면 출퇴근 앱처럼 전체 화면으로 즉시 열립니다.

---

## 4단계. 평소 스마트폰 사용법 (초간단 명령어)

Termux에서 `bash run_phone.sh start`를 한 번 실행해 두면:
- `termux-wake-lock`이 자동으로 걸리고 `nohup` 백그라운드로 돌아가므로, **Termux 창을 홈 버튼으로 내려두고 평소처럼 카톡·전화·인터넷을 쓰거나 화면을 꺼 두셔도 봇은 죽지 않고 계속 돌아갑니다.**
- 휴대폰을 **재부팅(전원 껐다 켬)** 했을 때만 Termux를 열고 아래 한 줄만 치면 됩니다:

```bash
cd ~/autostock && bash run_phone.sh
```

### 📌 자주 쓰는 명령어 요약
- **봇 시작 (최신 코드 자동 업데이트 + 설치된 앱 자동 열기)**:
  ```bash
  cd ~/autostock && bash run_phone.sh start
  ```
- **화면 자동 열기 없이 봇만 시작** (크롬·앱 창이 뜨지 않습니다):
  ```bash
  cd ~/autostock && bash run_phone.sh start --no-open
  ```
- **화면만 다시 설치된 앱으로 열기**:
  ```bash
  cd ~/autostock && bash run_phone.sh open
  ```
  (앱 자동 탐색이 안 되면 `AUTOSTOCK_APP_PKG=<앱 패키지>`를 붙여 직접 지정할 수 있습니다.)
- **계좌 Kill Switch(Safe Halt) 해제**: 앱 화면의 「연결 · 안전 상태」에서 `계좌 Kill Switch · 발동` 옆 **해제** 버튼을 누르거나, Termux에서
  ```bash
  cd ~/autostock && bash run_phone.sh reset
  ```
  (미국장·코스피 원장과 `state/halt.flag`를 함께 풉니다. 실주문 이중 잠금 `LIVE_ORDERS`·`state/ARMED` 는 자동으로 풀지 않습니다.)
- **봇 잠시 끄기 (장 마감 후나 주말에 끄고 싶을 때)**:
  ```bash
  cd ~/autostock && bash run_phone.sh stop
  ```
- **잘 돌아가고 있는지 상태 & 로그 확인**:
  ```bash
  cd ~/autostock && bash run_phone.sh status
  ```
