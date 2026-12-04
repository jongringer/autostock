/* toss자동매매 PWA 서비스워커
   - 화면(HTML)·아이콘: 네트워크 우선 + cache:'no-store' (배포 직후 바뀐 화면이 바로 뜨도록)
   - 오프라인일 때만 캐시로 대체
   - /api/* 응답은 절대 캐시하지 않는다 (계좌 수치)
*/
/* v27: 로컬 서버의 "/" 가 콕핏(PAGE) 대신 이 성과판을 내보내도록 바뀌었다.
   예전 캐시에 남은 구버전 화면("/index.html")을 지우고 새 화면으로 다시 채운다. */
/* v30: 프리·애프터마켓 갭(PRE/POST) 표시와 개장 전 갭 가드 배지 추가 */
/* v31: 진입 기준 완화 — SMA200×0.90 · RSI(2)≤30 · 0.40×ATR (성과판·시뮬레이터 문구 갱신) */
/* v32: 기기 간(스마트폰↔PC) 주식 매매 오판 방지 + 타 기기 보유 포지션 자동 이어받기 + 부호 중복 표기 수정 */
/* v33: 누적 토탈 수익·수익 곡선 기본 표기를 달러($)로 — 미국장 기본 뷰에서 원화 환산 대신 $ 표시 */
/* v34: 진입 기준 문구 복구 — 노트북 커밋이 덮어쓴 성과판 규칙표를 1번 완화안(-0.40×ATR · RSI(2)≤30 · SMA200×0.90)으로 되돌림 */
/* v35: 진입 기준 균형 조정(0.93·RSI25·0.45×ATR) · 돌파 VWAP 필터 · 정규장 HOD 분리 · 15:00~16:00 저전력 대기 */
const VERSION = "toss-board-v35";
const SHELL = [
  "./",
  "./index.html",
  "./manifest.webmanifest",
  "./icon.svg",
  "./icon-192.png",
  "./icon-512.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(VERSION).then((cache) => cache.addAll(SHELL).catch(() => undefined)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;          // 외부 CDN(폰트)은 브라우저에 맡긴다
  if (url.pathname.includes("/api/")) return;               // 계좌 데이터는 캐시 금지

  const isDocument = request.mode === "navigate" || (request.headers.get("accept") || "").includes("text/html");
  event.respondWith(
    fetch(request, { cache: "no-store" })
      .then((response) => {
        if (response && response.ok) {
          const copy = response.clone();
          caches.open(VERSION).then((cache) => cache.put(request, copy)).catch(() => undefined);
        }
        return response;
      })
      .catch(async () => {
        const cached = await caches.match(request, { ignoreSearch: true });
        if (cached) return cached;
        if (isDocument) {
          const shell = await caches.match("./index.html");
          if (shell) return shell;
        }
        return new Response("오프라인입니다 — 마지막으로 저장된 화면이 없습니다.", {
          status: 503,
          headers: { "Content-Type": "text/plain; charset=utf-8" }
        });
      })
  );
});
