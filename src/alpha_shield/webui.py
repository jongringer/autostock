"""봇 내장 웹 대시보드의 화면(HTML/CSS/JS).

`web.py` 가 이 문자열을 그대로 내보내고 `__TOKEN__` 자리에 CSRF 토큰을 넣는다.
외부 CDN 없이 단독으로 뜨도록 폰트는 시스템 폰트 스택을 쓴다(Pretendard 가 설치돼 있으면 우선).
"""

PAGE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#070b14">
<meta name="robots" content="noindex, nofollow">
<title>ALPHA SHIELD v3.4 · 봇 대시보드</title>
<style>
  :root{
    --bg:#060912; --bg2:#0a101d;
    --card:rgba(17,24,40,.84); --card2:rgba(22,31,52,.88); --line:rgba(255,255,255,.09); --line2:rgba(255,255,255,.15);
    --fg:#f6f9ff; --fg2:#c9d5ea; --muted:#8c9bb8;
    --green:#2ee5a8; --red:#ff5c77; --amber:#ffc44d; --blue:#5494ff; --violet:#b88eff;
    --shadow:0 18px 46px -14px rgba(0,0,0,.62), inset 0 1px 0 0 rgba(255,255,255,.08);
    --shadow-sm:0 10px 26px -10px rgba(0,0,0,.48), inset 0 1px 0 0 rgba(255,255,255,.06);
  }
  *{box-sizing:border-box}
  html,body{margin:0;padding:0}
  body{
    background:
      radial-gradient(1100px 580px at 14% -12%, rgba(84,148,255,.14) 0%, rgba(6,9,18,0) 60%),
      radial-gradient(940px 520px at 92% -8%, rgba(184,142,255,.11) 0%, rgba(6,9,18,0) 62%),
      radial-gradient(820px 500px at 50% 105%, rgba(46,229,168,.07) 0%, rgba(6,9,18,0) 68%),
      var(--bg);
    background-attachment:fixed;
    color:var(--fg);
    font-family:Pretendard,"Pretendard Variable",-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR","Segoe UI",Roboto,sans-serif;
    font-size:16.5px; line-height:1.6; -webkit-text-size-adjust:100%;
    padding-bottom:48px;
    font-variant-numeric:tabular-nums;
    letter-spacing:-.01em;
  }
  .topbar{
    position:sticky; top:0; z-index:30; display:flex; flex-wrap:wrap; gap:14px;
    align-items:center; justify-content:space-between;
    padding:16px clamp(14px,3vw,32px);
    background:rgba(7,11,20,.88); backdrop-filter:blur(16px); -webkit-backdrop-filter:blur(16px);
    border-bottom:1px solid var(--line);
  }
  .brand{display:flex; align-items:center; gap:14px}
  .logo{
    width:46px;height:46px;border-radius:15px;display:grid;place-items:center;
    background:conic-gradient(from 210deg,#3b82f6,#06b6d4 35%,#8b5cf6 70%,#3b82f6);
    color:#fff;font-size:20px;font-weight:900;
    box-shadow:0 10px 26px -6px rgba(59,130,246,.45), inset 0 1px 1px rgba(255,255,255,.35);
  }
  .brand h1{margin:0;font-size:23px;letter-spacing:.03em;font-weight:900}
  .brand p{margin:2px 0 0;color:var(--muted);font-size:13.5px;font-weight:600}
  .topmeta{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
  #clock{color:var(--fg2);font-size:14.5px;font-weight:700;font-variant-numeric:tabular-nums}
  main{max-width:1280px;margin:0 auto;padding:20px clamp(12px,3vw,28px) 0}
  section{margin-bottom:22px}
  h2{font-size:19.5px;font-weight:900;margin:0 0 14px;letter-spacing:-.01em;display:flex;align-items:center;gap:8px}
  .panel{
    background:linear-gradient(165deg,rgba(21,30,50,.86) 0%,rgba(13,19,33,.92) 100%);
    backdrop-filter:blur(16px); -webkit-backdrop-filter:blur(16px);
    border:1px solid var(--line);border-radius:22px;padding:20px clamp(15px,2.2vw,24px);
    box-shadow:var(--shadow);position:relative;overflow:hidden;
  }
  .panel::before{
    content:"";position:absolute;inset:0 0 auto 0;height:1px;
    background:linear-gradient(90deg,transparent,rgba(255,255,255,.14),transparent);pointer-events:none;
  }
  .panel.two{display:grid;grid-template-columns:1fr 1fr;gap:22px}
  .chip{
    display:inline-flex;align-items:center;gap:7px;border-radius:999px;
    padding:6px 13px;font-size:13.8px;font-weight:800;border:1px solid var(--line2);
    background:var(--card2);color:var(--fg2);white-space:nowrap;
    box-shadow:inset 0 1px 0 rgba(255,255,255,.06);
  }
  .chip .dot{width:8px;height:8px;border-radius:50%;background:var(--muted)}
  .chip.ok{color:#b4fce1;border-color:rgba(46,229,168,.38);background:rgba(15,52,40,.85)}
  .chip.ok .dot{background:var(--green);box-shadow:0 0 8px var(--green)}
  .chip.warn{color:#ffe7ae;border-color:rgba(255,196,77,.38);background:rgba(56,42,14,.85)}
  .chip.warn .dot{background:var(--amber);box-shadow:0 0 8px var(--amber)}
  .chip.bad{color:#ffd3da;border-color:rgba(255,92,119,.4);background:rgba(58,20,32,.85)}
  .chip.bad .dot{background:var(--red);box-shadow:0 0 8px var(--red)}
  .chip.calm .dot{background:var(--blue)}
  button{
    font:inherit;font-weight:800;border-radius:13px;border:1px solid var(--line2);
    background:var(--card2);color:var(--fg);padding:11px 18px;cursor:pointer;
    transition:transform .12s ease, filter .15s ease, border-color .15s ease; min-height:46px;
    box-shadow:var(--shadow-sm);
  }
  button:hover:not(:disabled){filter:brightness(1.12);transform:translateY(-1px);border-color:rgba(255,255,255,.26)}
  button:active:not(:disabled){transform:translateY(1px)}
  button:disabled{opacity:.42;cursor:not-allowed}
  button.primary{background:linear-gradient(135deg,#2563eb,#1d4ed8);border-color:rgba(96,165,250,.55);color:#fff}
  button.go{background:linear-gradient(135deg,#12543f,#0c3b2c);border-color:rgba(46,229,168,.45);color:#d2fff0}
  button.stop{background:linear-gradient(135deg,#4c1927,#33111b);border-color:rgba(255,92,119,.45);color:#ffdbe1}
  button.ghost{background:rgba(255,255,255,.04);box-shadow:none}
  .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(195px,1fr));gap:14px}
  .kpi{
    background:linear-gradient(165deg,rgba(22,31,52,.86) 0%,rgba(14,20,34,.92) 100%);
    backdrop-filter:blur(14px);
    border:1px solid var(--line);border-radius:20px;padding:17px 19px;
    box-shadow:var(--shadow-sm);position:relative;overflow:hidden;
  }
  .kpi::before{
    content:"";position:absolute;inset:0 0 auto 0;height:1px;
    background:linear-gradient(90deg,transparent,rgba(255,255,255,.12),transparent);
  }
  .kpi .label{color:var(--muted);font-size:14px;font-weight:700}
  .kpi .value{font-size:29px;font-weight:900;margin-top:5px;font-variant-numeric:tabular-nums;letter-spacing:-.02em}
  .kpi .sub{color:var(--fg2);font-size:13.5px;font-weight:600;margin-top:5px;font-variant-numeric:tabular-nums}
  .up{color:var(--green)} .down{color:var(--red)} .flat{color:var(--fg2)} .brk{color:#d8bfff}
  .modebar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin-bottom:16px}
  .modebig{font-size:18.5px;font-weight:900;margin-right:4px}
  .controls{display:flex;flex-wrap:wrap;gap:11px;margin-bottom:6px}
  .hint{color:var(--muted);font-size:14.2px;font-weight:600;margin:12px 0 0;line-height:1.6}
  .guardgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(254px,1fr));gap:12px}
  .guard{
    background:rgba(19,28,47,.88);border:1px solid var(--line);border-radius:16px;
    padding:15px 16px;border-left-width:5px;box-shadow:var(--shadow-sm);
  }
  .guard.pass{border-left-color:#1f9d6f}
  .guard.block{border-left-color:#e0445e}
  .guard.unknown{border-left-color:#b89714}
  .guard.armed{border-left-color:#3b76e6}
  .guard.boost{border-left-color:#a855f7}
  .guard h3{margin:0 0 6px;font-size:16px;font-weight:800;display:flex;justify-content:space-between;gap:8px;align-items:center}
  .guard .st{font-size:12.5px;font-weight:800;padding:3px 10px;border-radius:999px;background:rgba(8,14,25,.85);border:1px solid var(--line2);color:var(--fg2);white-space:nowrap;flex:0 0 auto}
  .guard .num{font-size:20px;font-weight:900;font-variant-numeric:tabular-nums;margin:3px 0}
  .guard .desc{color:var(--muted);font-size:13.8px;line-height:1.52}
  .symgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(268px,1fr));gap:13px}
  .sym{
    background:linear-gradient(165deg,rgba(22,32,54,.88),rgba(13,20,35,.94));
    border:1px solid var(--line);border-radius:18px;padding:16px 17px;
    box-shadow:var(--shadow-sm);transition:transform .16s ease, border-color .16s ease;
  }
  .sym:hover{transform:translateY(-2px);border-color:var(--line2)}
  .sym.ready{border-color:rgba(46,229,168,.5);box-shadow:0 10px 26px -10px rgba(46,229,168,.24), 0 0 0 1px rgba(46,229,168,.18) inset}
  .sym.breakout{border-color:rgba(184,142,255,.55);box-shadow:0 10px 26px -10px rgba(184,142,255,.28), 0 0 0 1px rgba(184,142,255,.22) inset}
  .sym.held{border-color:rgba(84,148,255,.5)}
  .sym .head{display:flex;justify-content:space-between;align-items:baseline;gap:10px;margin-bottom:10px}
  .sym .tick{font-size:21px;font-weight:900;letter-spacing:.01em;display:flex;align-items:center;gap:7px}
  .sym .mode-pill{font-size:11.5px;font-weight:800;padding:2px 8px;border-radius:7px;background:rgba(84,148,255,.15);color:#a8c7ff;border:1px solid rgba(84,148,255,.3)}
  .sym .mode-pill.brk{background:rgba(184,142,255,.18);color:#e2ccff;border-color:rgba(184,142,255,.4)}
  .sym .px{font-size:20px;font-weight:900;font-variant-numeric:tabular-nums;text-align:right}
  .sym .chg{font-size:13.8px;font-weight:700;font-variant-numeric:tabular-nums}
  .kv{display:grid;grid-template-columns:1fr 1fr;gap:6px 14px;font-size:14.2px;color:var(--fg2);font-variant-numeric:tabular-nums}
  .kv div{display:flex;justify-content:space-between;gap:8px;border-bottom:1px dotted rgba(255,255,255,.1);padding-bottom:3px}
  .kv b{color:var(--fg);font-weight:800}
  .sym .state{
    margin-top:11px;font-size:13.5px;font-weight:800;
    display:inline-flex;align-items:center;gap:6px;padding:5px 11px;border-radius:10px;
    background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.07);
  }
  .sym .state.up{background:rgba(46,229,168,.14);color:#98f8d6;border-color:rgba(46,229,168,.32)}
  .sym .state.brk{background:rgba(184,142,255,.16);color:#e2ccff;border-color:rgba(184,142,255,.38)}
  .sym .state.warn{background:rgba(255,196,77,.14);color:#ffe299;border-color:rgba(255,196,77,.32)}
  .sym .state.down{background:rgba(255,92,119,.14);color:#ffa6b6;border-color:rgba(255,92,119,.32)}
  .bar{height:7px;border-radius:99px;background:rgba(255,255,255,.07);overflow:hidden;margin-top:10px}
  .bar > i{display:block;height:100%;background:linear-gradient(90deg,#3b82f6,#2ee5a8);border-radius:99px}
  ul.log{list-style:none;margin:0;padding:0;font-size:14.5px}
  ul.log li{display:grid;grid-template-columns:132px 74px 1fr;gap:10px;padding:9px 2px;border-bottom:1px solid rgba(255,255,255,.07);align-items:baseline}
  ul.log li .t{color:var(--muted);font-variant-numeric:tabular-nums;font-size:13px}
  ul.log li .m{color:var(--fg2)}
  ul.log li .s{font-weight:800;font-size:13px;letter-spacing:.02em}
  .empty{color:var(--muted);font-size:14.5px;font-weight:600;padding:10px 2px}
  .foot{color:var(--muted);font-size:13.5px;margin:12px 0 0;line-height:1.65}
  .pos{
    background:linear-gradient(165deg,rgba(22,32,54,.9),rgba(14,21,36,.95));
    border:1px solid var(--line2);border-radius:18px;padding:16px 18px;margin-bottom:12px;
    box-shadow:var(--shadow-sm);
  }
  .pos .head{display:flex;justify-content:space-between;align-items:baseline;gap:12px;flex-wrap:wrap}
  .pos .tick{font-size:21px;font-weight:900;display:flex;align-items:center;gap:8px}
  .pos .pnl{font-size:21px;font-weight:900;font-variant-numeric:tabular-nums}
  .pos .kv{grid-template-columns:1fr 1fr 1fr;margin-top:11px}
  .toast{
    pointer-events:none;
    position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(20px);
    background:rgba(14,22,38,.96);backdrop-filter:blur(12px);
    border:1px solid var(--line2);color:var(--fg);
    padding:13px 22px;border-radius:14px;font-weight:800;box-shadow:0 14px 36px rgba(0,0,0,.55);
    opacity:0;transition:all .22s ease;z-index:60;max-width:92vw;text-align:center;
  }
  .toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
  .toast.bad{border-color:rgba(255,92,119,.45);background:rgba(46,18,28,.96)}
  .toast.good{border-color:rgba(46,229,168,.45);background:rgba(14,44,35,.96)}
  footer{max-width:1280px;margin:0 auto;padding:12px clamp(14px,3vw,28px) 32px;color:var(--muted);font-size:13px;line-height:1.75}
  @media (max-width:860px){
    .panel.two{grid-template-columns:1fr}
    .cards{grid-template-columns:1fr 1fr}
    .kpi .value{font-size:25px}
    ul.log li{grid-template-columns:1fr;gap:2px}
    .pos .kv{grid-template-columns:1fr 1fr}
  }
  @media (max-width:520px){
    body{font-size:16px}
    .brand h1{font-size:20px}
    .cards{grid-template-columns:1fr 1fr;gap:10px}
    .kpi{padding:14px}
    .kpi .label{font-size:13px}
    .kpi .value{font-size:23px}
    .kpi .sub{font-size:12.5px}
    .kv{grid-template-columns:1fr}
    .controls button{flex:1 1 44%}
  }

  .marketbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:18px}
  .mkt{
    font:inherit;font-weight:800;font-size:15.5px;padding:11px 20px;border-radius:16px;
    border:1px solid var(--line2);background:var(--card2);color:var(--fg2);cursor:pointer;min-height:48px;
  }
  .mkt.on{
    background:linear-gradient(135deg,#2563eb,#0ea5e9);border-color:rgba(125,211,252,.55);color:#fff;
    box-shadow:0 10px 24px -8px rgba(14,165,233,.45);
  }
  .deposit{display:flex;flex-direction:column;gap:12px}
  .depositrow{display:grid;grid-template-columns:1fr 1fr;gap:12px}
  .pay{
    font:inherit;font-weight:800;font-size:17.5px;padding:18px;border-radius:18px;
    cursor:pointer;border:1px solid;text-align:left;line-height:1.28;
    box-shadow:0 12px 28px -10px rgba(0,0,0,.55), inset 0 1px 0 rgba(255,255,255,.18);
  }
  .pay small{display:block;font-size:12.8px;font-weight:700;opacity:.85;margin-top:5px}
  .pay.usd{background:linear-gradient(145deg,#157356,#0c4735);border-color:rgba(46,229,168,.45);color:#e0fff3}
  .pay.krw{background:linear-gradient(145deg,#43489c,#272b66);border-color:rgba(129,140,248,.48);color:#eef0ff}
  .modal-bg{
    position:fixed;inset:0;background:rgba(3,6,14,.76);
    backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
    z-index:60;display:none;align-items:center;justify-content:center;padding:18px;
  }
  .modal-bg.on{display:flex}
  .modal{
    width:min(520px,100%);
    background:linear-gradient(170deg,#162038,#0c1322);
    border:1px solid var(--line2);border-radius:24px;padding:24px;
    box-shadow:0 30px 80px rgba(0,0,0,.7);
  }
  .modal h3{margin:0 0 6px;font-size:22px;font-weight:900}
  .modal .hint{margin:0 0 14px}
  .modal label{display:block;color:var(--muted);font-size:13.5px;font-weight:800;margin:12px 0 6px}
  .modal input{
    width:100%;font:inherit;font-size:20px;font-weight:800;padding:13px 15px;border-radius:14px;
    background:#080e1a;border:1px solid var(--line2);color:var(--fg);
  }
  .preview{margin-top:14px;padding:15px;border:1px solid rgba(84,148,255,.28);border-radius:16px;background:#080e1a}
  .preview div{display:flex;justify-content:space-between;gap:10px;padding:7px 0;border-bottom:1px solid rgba(255,255,255,.07);font-size:14.5px;font-weight:700;color:var(--fg2)}
  .preview div:last-child{border-bottom:0}
  .preview b{color:#a8fbd9;font-size:16.5px}
  @media (max-width:680px){ .depositrow{grid-template-columns:1fr} }
  @media (max-width:380px){
    .cards{grid-template-columns:1fr}
  }
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <div class="logo">▲</div>
    <div>
      <h1>ALPHA SHIELD</h1>
      <p>v3.4 · 미국장 8종목 & 코스피 10종목 2슬롯 자동매매 · 투트랙(눌림 50% / 돌파 80%) · 봇 내장 대시보드</p>
    </div>
  </div>
  <div class="topmeta">
    <span id="clock">–</span>
    <span class="chip" id="conn"><span class="dot"></span><span>연결 중</span></span>
    <button id="refresh" class="ghost">새로고침</button>
  </div>
</header>

<main>
  <section class="marketbar" id="marketbar"></section>

  <section class="panel deposit">
    <h2>입금 확인 · 시드 자동 계산</h2>
    <div class="depositrow">
      <button class="pay usd" id="dep-usd">💵 달러 입금 확인<small>미국장 · USD · 눌림 50%+50% / 돌파 80%</small></button>
      <button class="pay krw" id="dep-krw">₩ 원화 입금 확인<small>코스피 · KRW · 정수 1주 주문 (눌림 50% / 돌파 80%)</small></button>
    </div>
    <p class="hint" id="depHint">입금은 수익이 아닙니다 — 원금(시드)에 더해 1차 매수금·돌파 매수금(80%)·슬롯 한도를 다시 계산합니다. 출금·현금화는 언제나 직접 하시면 됩니다.</p>
  </section>

  <div id="uspanel">
    <section class="modebar" id="modebar"></section>

    <section>
      <div class="cards" id="summary"></div>
    </section>

    <section class="panel">
      <h2>🇺🇸 미국장 운용 제어</h2>
      <div class="controls">
        <button id="btn-dry" class="go">백그라운드 시작 · dry-run</button>
        <button id="btn-paper" class="primary">백그라운드 시작 · paper</button>
        <button id="btn-once">1회 즉시 실행</button>
        <button id="btn-stop" class="stop">정지</button>
        <button id="btn-halt">킬스위치 ON</button>
        <button id="btn-live" disabled>실주문 전환 (잠김)</button>
      </div>
      <p class="hint" id="controlhint">–</p>
    </section>

    <section class="panel">
      <h2>다중 방어막 (v3.4)</h2>
      <div class="guardgrid" id="guards"></div>
      <p class="foot">매수는 fail-closed(확인 불가 → 정지), 매도는 fail-open(청산은 계속). 장중 입출금은 손익/MDD에서 자동 분리됩니다.</p>
    </section>

    <section class="panel">
      <h2>8종목 유니버스 판정</h2>
      <div class="symgrid" id="universe"></div>
      <p class="foot" id="universeFoot">–</p>
    </section>

    <section class="panel">
      <h2>보유 슬롯 (최대 2)</h2>
      <div id="positions"></div>
    </section>
  </div>

  <div id="krpanel" hidden>
    <section class="panel">
      <h2>🇰🇷 코스피 — 원화 동적 시드 (정수 1주 · 투트랙)</h2>
      <div class="cards" id="krsummary"></div>
      <p class="foot" id="krformula">–</p>
      <div class="controls" style="margin-top:12px">
        <input id="krCalc" type="number" min="0" step="100000" value="0" inputmode="numeric"
          style="font:inherit;font-size:18px;font-weight:800;padding:12px 14px;border-radius:12px;background:#080e1a;border:1px solid var(--line2);color:var(--fg);max-width:240px">
        <button class="ghost" data-krw="1000000">100만원</button>
        <button class="ghost" data-krw="3000000">300만원</button>
        <button class="ghost" data-krw="10000000">1,000만원</button>
      </div>
      <p class="hint" id="krCalcOut">–</p>
      <p class="foot" id="krsession">–</p>
    </section>

    <section class="panel">
      <h2>코스피 슬롯 (최대 2)</h2>
      <div id="krpositions"></div>
    </section>

    <section class="panel">
      <h2>코스피 10종목 판정</h2>
      <div class="symgrid" id="kruniverse"></div>
      <p class="foot" id="kruniverseFoot">–</p>
    </section>
  </div>

  <section class="panel two">
    <div>
      <h2>최근 주문</h2>
      <ul class="log" id="orders"></ul>
    </div>
    <div>
      <h2>알림 · 판정 로그</h2>
      <ul class="log" id="alerts"></ul>
    </div>
  </section>
</main>

<div class="modal-bg" id="depModal">
  <div class="modal" role="dialog" aria-modal="true" aria-labelledby="depTitle">
    <h3 id="depTitle">💵 달러 입금 확인</h3>
    <p class="hint" id="depSub">입금은 수익이 아닙니다 — 원금(시드)에 더해 1차 매수금·돌파 매수금·슬롯 한도를 다시 계산합니다.</p>
    <label for="depAmount" id="depLabel">금액 (USD)</label>
    <input id="depAmount" type="number" min="0" step="10" placeholder="0" inputmode="decimal">
    <label for="depNote">메모 (선택)</label>
    <input id="depNote" type="text" placeholder="예: 11월 추가 입금" style="font-size:16px;font-weight:700">
    <div class="preview" id="depPreview"></div>
    <div class="controls" style="margin-top:14px">
      <button class="ghost" id="depCancel">취소</button>
      <button class="primary" id="depOk">✓ 입금 확인</button>
    </div>
  </div>
</div>

<footer>
  <div>이 화면은 <b>127.0.0.1</b> 에만 열리는 로컬 대시보드입니다. 실주문은 <code>LIVE_ORDERS=true</code> 와 <code>state/ARMED</code> 파일이 모두 있을 때만 열립니다.</div>
  <div>전략 수치의 단일 출처는 <code>config/strategy.yaml</code> · <code>config/strategy_kr.yaml</code> · <code>config/guards.yaml</code> 입니다. 이 페이지는 투자 자문이 아닙니다.</div>
</footer>

<div class="toast" id="toast"></div>

<script>
(function(){
  "use strict";
  var TOKEN = "__TOKEN__";
  var state = null;
  var busy = false;

  function $(id){ return document.getElementById(id); }
  function el(tag, cls, text){
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined && text !== null) n.textContent = String(text);
    return n;
  }
  function num(v){ return (v === null || v === undefined || v === "") ? "–" : String(v); }
  function usd(v){
    if (v === null || v === undefined || v === "") return "–";
    var n = Number(v);
    if (isFinite(n)) return "$" + n.toLocaleString("en-US", {minimumFractionDigits:2, maximumFractionDigits:2});
    return "$" + v;
  }
  function pct(v, digits){
    if (v === null || v === undefined || v === "") return "–";
    var n = Number(v);
    if (!isFinite(n)) return v + "%";
    var d = (digits === undefined) ? 2 : digits;
    return (n > 0 ? "+" : "") + n.toFixed(d) + "%";
  }
  function cls(n){ return n > 0 ? "up" : (n < 0 ? "down" : "flat"); }
  function mag(v, digits){
    if (v === null || v === undefined || v === "") return "–";
    var n = Number(v);
    if (!isFinite(n)) return v + "%";
    return Math.abs(n).toFixed(digits === undefined ? 2 : digits) + "%";
  }
  function toast(msg, kind){
    var t = $("toast");
    t.textContent = msg;
    t.className = "toast show" + (kind ? " " + kind : "");
    clearTimeout(toast._t);
    toast._t = setTimeout(function(){ t.className = "toast"; }, 4200);
  }
  function chip(text, kind){
    var c = el("span", "chip " + (kind || ""));
    c.appendChild(el("span", "dot"));
    c.appendChild(el("span", null, text));
    return c;
  }
  function api(path, opts){
    opts = opts || {};
    opts.headers = Object.assign({"X-Alpha-Token": TOKEN, "Accept": "application/json"}, opts.headers || {});
    if (opts.body) opts.headers["Content-Type"] = "application/json";
    return fetch(path, opts).then(function(r){
      return r.json().catch(function(){ return {ok:false, error:"bad-json"}; }).then(function(body){
        if (!r.ok || body.ok === false) {
          var msg = body.detail || body.error || ("HTTP " + r.status);
          throw new Error(msg);
        }
        return body;
      });
    });
  }

  function renderMode(s){
    var box = $("modebar");
    box.textContent = "";
    var mode = s.runner && s.runner.state === "running" ? (s.runner.mode || s.mode) : s.mode;
    var label = { "dry-run":"DRY-RUN (주문 없음)", "paper":"PAPER (모의 체결)", "live":"LIVE (실주문)" }[mode] || mode;
    box.appendChild(el("span", "modebig", "현재 모드 · " + label));
    box.appendChild(chip(
      s.runner.state === "running" ? "루프 실행 중" : "루프 정지",
      s.runner.state === "running" ? "ok" : "calm"
    ));
    if (s.runner.cycles) box.appendChild(chip("완료 사이클 " + s.runner.cycles + "회", "calm"));
    box.appendChild(chip(
      s.safety.halted ? "킬스위치 ON" : "킬스위치 OFF",
      s.safety.halted ? "bad" : "ok"
    ));
    box.appendChild(chip(
      s.safety.live_allowed ? "실주문 잠금 해제" : "실주문 잠금",
      s.safety.live_allowed ? "warn" : "ok"
    ));
    var ks = s.kill_switch || {};
    box.appendChild(chip(
      ks.active ? "계좌 Kill Switch 발동 · " + (ks.reason || "정지") : "계좌 Kill Switch 대기",
      ks.active ? "bad" : "ok"
    ));
  }

  function kpi(label, value, sub, tone){
    var box = el("div", "kpi");
    box.appendChild(el("div", "label", label));
    var v = el("div", "value" + (tone ? " " + tone : ""), value);
    box.appendChild(v);
    if (sub) box.appendChild(el("div", "sub", sub));
    return box;
  }

  function renderSummary(s){
    var box = $("summary");
    box.textContent = "";
    var a = s.account || {}, t = s.today || {}, sl = s.slots || {}, sz = sl.sizing || {};
    var capUsd = (sl.tier || {}).cap_usd || sz.slot_cap_usd;
    var brkUsd = sz.breakout_entry_usd || (capUsd ? (Number(capUsd) * 0.8).toFixed(2) : null);
    box.appendChild(kpi("총자산", usd(a.equity_usd), "현금 " + usd(a.cash_usd) + " · 평가 " + usd(a.positions_value)));
    box.appendChild(kpi("현금", usd(a.cash_usd), "안전 버퍼 " + usd(a.buffer_usd) + " · 주문가능 " + usd(a.spendable_usd)));
    box.appendChild(kpi("안전 버퍼", usd(a.buffer_usd), "max(자산×15%, $55) 상시 보존"));
    box.appendChild(kpi("슬롯", (sl.used || 0) + " / " + (sl.total || 2),
      sl.free + "개 비어 있음 · 눌림 1차 " + usd((sl.tier || {}).entry_usd) + " · 돌파(80%) " + usd(brkUsd) + " · 상한 " + usd(capUsd)));
    var pnl = Number(t.pnl_usd || 0);
    box.appendChild(kpi("당일 손익", (pnl > 0 ? "+" : "") + usd(pnl), (t.equity_open ? "기준자산 " + usd(t.equity_open) : "당일 기준자산 미기록") + " · " + pct(t.pnl_pct), cls(pnl)));
    var safetyText = s.safety.live_allowed ? "잠금 해제됨" : "잠김";
    box.appendChild(kpi("실주문 잠금", safetyText, "LIVE_ORDERS " + (s.safety.live_orders_env ? "ON" : "OFF") + " · ARMED " + (s.safety.armed ? "있음" : "없음"), s.safety.live_allowed ? "down" : "flat"));
    if (s.session) box.appendChild(kpi("장 상태", s.session.label || "–", s.session.now_et + " ET · " + s.session.open_et + "~" + s.session.close_et));
  }

  function renderControls(s){
    var r = s.runner || {};
    var running = r.state === "running";
    $("btn-dry").disabled = running || busy;
    $("btn-paper").disabled = running || busy;
    $("btn-once").disabled = busy;
    $("btn-stop").disabled = !running || busy;
    $("btn-halt").disabled = busy;
    $("btn-halt").textContent = s.safety.halted ? "킬스위치 OFF" : "킬스위치 ON";
    $("btn-halt").className = s.safety.halted ? "go" : "stop";
    var liveBtn = $("btn-live");
    liveBtn.disabled = !s.safety.live_allowed || running || busy;
    liveBtn.textContent = s.safety.live_allowed
      ? (running ? "실주문 전환 (실행 중)" : "실주문 전환 (이중 잠금 해제됨)")
      : "실주문 전환 (잠김)";
    liveBtn.className = s.safety.live_allowed ? "stop" : "";
    var parts = [];
    if (r.last_error) parts.push("마지막 오류: " + r.last_error);
    if (r.last_cycle_at) parts.push("마지막 사이클: " + r.last_cycle_at);
    parts.push("사이클 간격 " + (r.interval_seconds || 300) + "초");
    if (!s.safety.live_allowed) parts.push("실주문은 LIVE_ORDERS=true + state/ARMED 가 모두 있어야 열립니다.");
    $("controlhint").textContent = parts.join(" · ");
  }

  function guardCard(title, g, numText, desc){
    var box = el("div", "guard " + (g.status || "unknown"));
    var h = el("h3");
    h.appendChild(el("span", null, title));
    h.appendChild(el("span", "st", ({pass:"통과", block:"차단", unknown:"확인 불가", armed:"대기", boost:"강화"})[g.status] || g.status));
    box.appendChild(h);
    if (numText) box.appendChild(el("div", "num", numText));
    if (desc) box.appendChild(el("div", "desc", desc));
    return box;
  }

  function renderGuards(s){
    var box = $("guards");
    box.textContent = "";
    var g = s.guards || {};
    var m = g.market || {};
    box.appendChild(guardCard("① 시장 (NQ·VIX)", m,
      "NQ " + pct(m.nq_change_pct, 2) + " · VIX " + num(m.vix),
      "차단 기준 NQ ≤ −" + num(m.nq_block_pct) + "% 또는 VIX ≥ " + num(m.vix_block)));
    var se = g.session || {};
    box.appendChild(guardCard("② 세션 (주문 가능 창)", se, se.label || "", se.detail || ""));
    var ev = g.events || {};
    box.appendChild(guardCard("③ 이벤트·공시", ev,
      (ev.blocked && ev.blocked.length ? "차단 " + ev.blocked.join(", ") : "차단 종목 없음"),
      ev.detail || ""));
    var nw = g.news || {};
    box.appendChild(guardCard("④ 뉴스", nw,
      (nw.blocked && nw.blocked.length ? "차단 " + nw.blocked.join(", ") : (nw.enabled ? "헤드라인 정상" : "가드 꺼짐")),
      nw.detail || ""));
    var mc = g.macro || {};
    var evs = (mc.today_events || []);
    box.appendChild(guardCard("⑤ 거시 (FOMC·CPI·NFP)", mc,
      evs.length ? "오늘 " + evs.join("·") : "오늘 발표 없음",
      (mc.detail || "") + (mc.next ? " · 다음 " + mc.next : "")));
    var dt = g.data || {};
    box.appendChild(guardCard("⑥ 데이터 안전장치", dt, dt.label || "",
      (dt.detail || "") + " · 매도는 직전 5분봉 대비 ±10% 급변 시 보조 시세 크로스체크"));
    var ac = g.account || {};
    box.appendChild(guardCard("⑦ 계좌 규정 (GFV·PDT)", ac, ac.label || "",
      ac.detail || ""));
    var ks = g.kill_switch || {};
    box.appendChild(guardCard("⑧ 계좌 Kill Switch", {
      status: ks.active ? "block" : "pass"
    }, ks.active ? (ks.reason || "발동") : "대기",
      ks.active
        ? "신규 주문 전면 정지(Safe Halt) · 원인 확인 후 수동 해제"
        : "일손실 -4.0% · MDD -12.0% · 5분 중복 주문 · API 3연속 오류 · 장부 불일치 시 즉시 정지 (입출금 보정)"));
  }

  var REASON = {
    "ok":"진입 조건 충족", "breakout":"거래량 돌파 충족",
    "breakout-overextended":"당일 과열(+5% 초과) 돌파 차단", "volume-dump-block":"대량음봉 급락 차단",
    "no-dip":"눌림 부족", "rsi-too-high":"RSI(2) 높음",
    "chase-block":"추격 차단(RSI≥70)", "below-sma-floor":"SMA200×0.95 미달",
    "abnormal-crash":"비정상 급락(당일 제외)",
    "rsi-unavailable":"RSI 결측", "sma200-unavailable":"SMA200 결측",
    "hod-unavailable":"장중고점 결측", "invalid-price":"가격 이상",
    "quote-missing":"시세 없음", "quote-stale":"시세 지연",
    "quote-timestamp-missing":"시세 시각 없음", "daily-bars-stale":"일봉 지연",
    "held":"보유 중", "no-data":"데이터 없음", "signal-pending":"신호 유효"
  };
  function reasonText(r){ return REASON[r] || r; }
  function stateTone(u){
    var r = u.reason || "";
    var lbl = u.status_label || "";
    if (u.status === "ready" && (u.entry_mode === "breakout" || r === "breakout" || lbl.indexOf("돌파 충족") !== -1)) return "brk";
    if (u.status === "ready") return "up";
    if (r === "breakout-overextended" || lbl.indexOf("과열") !== -1) return "warn";
    if (r === "volume-dump-block" || r === "abnormal-crash" || lbl.indexOf("차단") !== -1) return "down";
    return "flat";
  }

  function renderUniverse(s){
    var box = $("universe");
    box.textContent = "";
    var list = s.universe || [];
    if (!list.length) {
      box.appendChild(el("div", "empty", "시세를 아직 받지 못했습니다. 잠시 후 새로고침하세요."));
    }
    list.forEach(function(u){
      var isBrk = u.entry_mode === "breakout" || u.reason === "breakout";
      var cardCls = u.status === "ready" ? (isBrk ? "breakout" : "ready") : (u.held ? "held" : "");
      var card = el("div", "sym " + cardCls);
      var head = el("div", "head");
      var left = el("div");
      var tickRow = el("div", "tick", u.symbol);
      if (u.last_price !== null && u.last_price !== undefined){
        tickRow.appendChild(el("span", "mode-pill" + (isBrk ? " brk" : ""), isBrk ? "⚡돌파 80%" : "눌림 50%"));
      }
      left.appendChild(tickRow);
      left.appendChild(el("div", "chg " + cls(Number(u.change_pct)), pct(u.change_pct) + " · 가중 " + num(u.weight)));
      head.appendChild(left);
      var right = el("div", null);
      right.appendChild(el("div", "px", usd(u.last_price)));
      right.appendChild(el("div", "chg", "고점대비 " + pct(u.drawdown_pct)));
      head.appendChild(right);
      card.appendChild(head);

      var kv = el("div", "kv");
      function row(k, v){ var d = el("div"); d.appendChild(el("span", null, k)); d.appendChild(el("b", null, v)); kv.appendChild(d); }
      row("ATR(20)", mag(u.atr_pct));
      row("진입 임계", mag(u.threshold_pct));
      row("RSI(2)", num(u.rsi2));
      row("SMA200", usd(u.sma200));
      row("슬롯 점수", num(u.score));
      row("거래량(RVOL)", u.rvol ? "거래량 " + u.rvol + "x" : "–");
      card.appendChild(kv);

      var score = Number(u.score || 0);
      var bar = el("div", "bar");
      var fill = el("i");
      fill.style.width = Math.max(0, Math.min(100, score * 33)) + "%";
      bar.appendChild(fill);
      card.appendChild(bar);

      var st = el("div", "state");
      var label = u.status_label || reasonText(u.reason);
      st.textContent = (u.status === "ready" ? "● " : (u.held ? "◆ " : "○ ")) + label;
      st.className = "state " + stateTone(u);
      card.appendChild(st);
      box.appendChild(card);
    });
    var foot = s.universe_note || "";
    $("universeFoot").textContent = foot;
  }

  function renderPositions(s){
    var box = $("positions");
    box.textContent = "";
    var list = s.positions || [];
    if (!list.length) {
      box.appendChild(el("div", "empty", "보유 포지션 없음 — " + ((s.slots || {}).free || 0) + "슬롯 비어 있음 (눌림 50%+50% / 돌파 80%·손절 -3%·+3% 조기 트레일링 대기)"));
      return;
    }
    list.forEach(function(p){
      var isBrk = p.entry_mode === "breakout";
      var card = el("div", "pos");
      var head = el("div", "head");
      var l = el("div");
      var tickRow = el("div", "tick", p.symbol);
      tickRow.appendChild(el("span", "chip " + (isBrk ? "warn" : "ok"), isBrk ? "⚡ 돌파 (80%·물타기금지)" : "🛡️ 눌림목 (50%+50%)"));
      l.appendChild(tickRow);
      l.appendChild(el("div", "chg", "평단 " + usd(p.avg_price) + " → 현재 " + usd(p.last_price)));
      head.appendChild(l);
      var pnl = Number(p.pnl_pct || 0);
      head.appendChild(el("div", "pnl " + cls(pnl), pct(p.pnl_pct) + " (" + usd(p.pnl_usd) + ")"));
      card.appendChild(head);

      var kv = el("div", "kv");
      function row(k, v, tone){ var d = el("div"); d.appendChild(el("span", null, k)); var b = el("b", null, v); if (tone) b.className = tone; d.appendChild(b); kv.appendChild(d); }
      row("수량", p.qty);
      row("목표 익절", "+" + num(p.tp_target_pct) + "% · " + usd(p.tp_price));
      row("손절" + (isBrk ? "(돌파)" : ""), "−" + num(p.stop_loss_pct) + "% · " + usd(p.stop_price));
      row("물타기", isBrk ? "돌파 물타기 금지" : (p.add_count ? "1회 완료" : "가능"));
      row("조기 트레일링", p.trailing ? ("가동 중 · 고점 " + usd(p.trailing.high) + " / -" + num(p.trailing.stop_pct) + "%") : "+3.0% 도달 시 즉시 가동(-2.0%)");
      row("보유", p.trading_days + "거래일 / " + p.calendar_days + "일");
      row("진입 VIX", num(p.entry_vix));
      card.appendChild(kv);
      box.appendChild(card);
    });
  }

  function renderOrders(s){
    var ul = $("orders");
    ul.textContent = "";
    var list = s.orders || [];
    if (!list.length) { ul.appendChild(el("li", null, "주문 없음")); return; }
    list.forEach(function(o){
      var li = el("li");
      li.appendChild(el("span", "t", o.at_kst));
      var side = el("span", "s " + (o.side === "BUY" ? "up" : "down"), o.side === "BUY" ? "매수" : "매도");
      li.appendChild(side);
      li.appendChild(el("span", "m", o.symbol + " · " + o.status + " · " + (o.qty || "-") + "주 @ " + usd(o.avg_price) + " · " + (o.reason || "")));
      ul.appendChild(li);
    });
  }

  function renderAlerts(s){
    var ul = $("alerts");
    ul.textContent = "";
    var list = s.alerts || [];
    if (!list.length) { ul.appendChild(el("li", null, "알림 없음")); return; }
    list.forEach(function(a){
      var li = el("li");
      li.appendChild(el("span", "t", a.at_kst));
      li.appendChild(el("span", "s " + (a.level === "error" ? "down" : (a.level === "info" ? "up" : "flat")), a.level));
      li.appendChild(el("span", "m", a.message));
      ul.appendChild(li);
    });
  }


  /* ================= 시장 전환 · 입금 확인 · 코스피 ================= */
  var view = { market: "us", dep: { currency: "USD", amount: 0 } };

  function krwText(v, digits){
    if (v === null || v === undefined || v === "") return "0원";
    var n = Number(v);
    if (!isFinite(n)) return String(v) + "원";
    return n.toLocaleString("ko-KR", {minimumFractionDigits: digits || 0, maximumFractionDigits: digits || 0}) + "원";
  }
  function sizingKrw(equity){
    var total = Math.max(0, Math.round(Number(equity) || 0));
    var buffer = Math.max(Math.round(total * 0.15), 100000);
    var usable = Math.max(0, total - buffer);
    var slot = Math.round(usable / 2);
    var entry = Math.round(slot * 0.5);
    var breakout = Math.round(slot * 0.8);
    return {buffer: buffer, usable: usable, slotCap: slot, entry: entry, add: slot - entry, breakout: breakout};
  }

  function setMarket(m){
    view.market = m;
    document.querySelectorAll("#marketbar .mkt").forEach(function(b){
      b.className = "mkt" + (b.getAttribute("data-market") === m ? " on" : "");
    });
    $("uspanel").hidden = (m === "kr");
    $("krpanel").hidden = (m === "us");
  }
  function renderMarketbar(){
    var box = $("marketbar");
    if (box.childElementCount) return;
    [["us","🇺🇸 미국장"],["kr","🇰🇷 코스피"],["all","🌐 통합"]].forEach(function(pair){
      var b = el("button", "mkt", pair[1]);
      b.setAttribute("data-market", pair[0]);
      b.addEventListener("click", function(){ setMarket(pair[0]); });
      box.appendChild(b);
    });
    setMarket(view.market);
  }

  function kpiKrw(label, value, sub, tone){
    var box = el("div", "kpi");
    box.appendChild(el("div", "label", label));
    box.appendChild(el("div", "value" + (tone ? " " + tone : ""), value));
    if (sub) box.appendChild(el("div", "sub", sub));
    return box;
  }

  function renderKr(s){
    var kr = s.kr || {};
    var box = $("krsummary");
    box.textContent = "";
    if (!kr.enabled){
      box.appendChild(kpiKrw("코스피", "미설정", "config/strategy_kr.yaml 이 없습니다"));
      return;
    }
    var a = kr.account || {}, sl = kr.slots || {}, sz = sl.sizing || {};
    var equity = Number(a.equity_usd || 0), cash = Number(a.cash_usd || 0);
    var brkKrw = sz.breakout_entry_krw || Math.round(Number(sz.slot_cap_krw || 0) * 0.8);
    box.appendChild(kpiKrw("원화 총자산", krwText(equity), equity > 0 ? "시드" : "시작 전 (입금 확인 전)"));
    box.appendChild(kpiKrw("원화 예수금", krwText(cash), "주문 가능 " + krwText(Math.max(0, cash - Number(sz.buffer_krw || 0)))));
    box.appendChild(kpiKrw("안전 버퍼", krwText(sz.buffer_krw), "max(총자산 15%, 100,000원)"));
    box.appendChild(kpiKrw("자동 1회 매수금", krwText(sz.entry_krw),
      "돌파(80%) " + krwText(brkKrw) + " · 슬롯 " + krwText(sz.slot_cap_krw) + " · 물타기 " + krwText(sz.add_krw), "up"));
    box.appendChild(kpiKrw("슬롯", (sl.used || 0) + " / " + (sl.total || 2), (sl.free || 0) + "개 비어 있음 · 정수 1주"));
    var sess = kr.session || {};
    box.appendChild(kpiKrw("한국장", sess.label || "–", (sess.kst || "") + " · " + (sess.preemptive ? "선제 청산 구간" : "정수 1주 주문")));
    $("krformula").textContent = "버퍼 max(총자산 15%, 100,000원) → 운용가능 ÷ 2슬롯 → 눌림 1차 50% + 물타기 50% / 돌파 1회 80%(물타기 금지 · 손절 -3%) → "
      + "주문 수량 = floor(배정금액 ÷ 현재가). +3.0% 수익 시 즉시 조기 트레일링(-2.0%) 가동.";
    if (document.activeElement !== $("krCalc")) $("krCalc").value = String(Math.round(equity));
    updateKrCalc();
    $("krsession").textContent = "한국장 09:00~15:20 KST · 신규 매수 09:05~15:10 · 15:10~15:18 선제 청산 · "
      + "청산: +5%/+8% 익절 · +3% 조기 트레일링(-2%) · 손절 -5.0%/-3.5%/-3.0%(돌파) · 일손실 -2.5% 및 코스피 급락 가드 적용";

    var pbox = $("krpositions");
    pbox.textContent = "";
    var plist = kr.positions || [];
    if (!plist.length){
      pbox.appendChild(el("div", "empty", "보유 종목 없음 (대기 중) — " + (sl.free || 0) + "슬롯 비어 있음"));
    }
    plist.forEach(function(p){
      var isBrk = p.entry_mode === "breakout";
      var card = el("div", "pos");
      var head = el("div", "head");
      var l = el("div");
      var tickRow = el("div", "tick", p.symbol + " " + (p.name || ""));
      tickRow.appendChild(el("span", "chip " + (isBrk ? "warn" : "ok"), isBrk ? "⚡ 돌파 80%" : "🛡️ 눌림목 50%"));
      l.appendChild(tickRow);
      l.appendChild(el("div", "chg", "수량 " + p.qty + "주 · 평단 " + krwText(p.avg_price) + " → 현재 " + krwText(p.last_price)));
      head.appendChild(l);
      var pnl = Number(p.pnl_pct || 0);
      head.appendChild(el("div", "pnl " + cls(pnl), pct(p.pnl_pct) + " (" + krwText(p.pnl_usd) + ")"));
      card.appendChild(head);
      var kv = el("div", "kv");
      function row(k, v){ var d = el("div"); d.appendChild(el("span", null, k)); d.appendChild(el("b", null, v)); kv.appendChild(d); }
      row("목표 익절", "+" + num(p.tp_target_pct) + "% · " + krwText(p.tp_price));
      row("손절" + (isBrk ? "(돌파)" : ""), "−" + num(p.stop_loss_pct) + "% · " + krwText(p.stop_price));
      row("물타기", isBrk ? "돌파 물타기 금지" : (p.add_count ? "1회 완료" : "가능"));
      row("조기 트레일링", p.trailing ? ("가동 중 · 고점 " + krwText(p.trailing.high)) : "+3.0% 도달 시 즉시 가동(-2.0%)");
      row("보유", (p.trading_days || 0) + "거래일 / " + (p.calendar_days || 0) + "일");
      card.appendChild(kv);
      pbox.appendChild(card);
    });

    var ubox = $("kruniverse");
    ubox.textContent = "";
    (kr.universe || []).forEach(function(u){
      var isBrk = u.entry_mode === "breakout" || u.reason === "breakout";
      var cardCls = u.status === "ready" ? (isBrk ? "breakout" : "ready") : (u.held ? "held" : "");
      var card = el("div", "sym " + cardCls);
      var head = el("div", "head");
      var left = el("div");
      var tickRow = el("div", "tick", u.symbol);
      if (u.last_price !== null && u.last_price !== undefined){
        tickRow.appendChild(el("span", "mode-pill" + (isBrk ? " brk" : ""), isBrk ? "⚡돌파 80%" : "눌림 50%"));
      }
      left.appendChild(tickRow);
      left.appendChild(el("div", "chg " + cls(Number(u.change_pct)), (u.name || "") + " · " + pct(u.change_pct)));
      head.appendChild(left);
      var right = el("div", null);
      right.appendChild(el("div", "px", u.last_price === null || u.last_price === undefined ? "–" : krwText(u.last_price)));
      right.appendChild(el("div", "chg", "고점대비 " + pct(u.drawdown_pct)));
      head.appendChild(right);
      card.appendChild(head);
      var kv = el("div", "kv");
      function row2(k, v){ var d = el("div"); d.appendChild(el("span", null, k)); d.appendChild(el("b", null, v)); kv.appendChild(d); }
      row2("RSI(2)", num(u.rsi2));
      row2("진입 임계", mag(u.threshold_pct));
      row2("SMA200", u.sma200 ? krwText(u.sma200) : "–");
      row2("슬롯 점수", num(u.score));
      row2("거래량(RVOL)", u.rvol ? "거래량 " + u.rvol + "x" : "–");
      card.appendChild(kv);
      var st = el("div", "state", (u.status === "ready" ? "● " : (u.held ? "◆ " : "○ ")) + (u.status_label || "시작 전"));
      st.className = "state " + stateTone(u);
      card.appendChild(st);
      ubox.appendChild(card);
    });
    $("kruniverseFoot").textContent = kr.universe_note || "봇 미연결 · 시세 대기";
  }

  function updateKrCalc(){
    var v = Number($("krCalc").value || 0);
    var sz = sizingKrw(v);
    $("krCalcOut").textContent = v > 0
      ? "→ 눌림 1차 " + krwText(sz.entry) + " · 물타기 " + krwText(sz.add) + " · 돌파(80%) " + krwText(sz.breakout) + " · 슬롯 " + krwText(sz.slotCap) + " · 버퍼 " + krwText(sz.buffer)
      : "입금 확인 후 총자산이 잡히면 자동 계산됩니다.";
  }

  function openDeposit(currency){
    view.dep = { currency: currency, amount: 0 };
    var isUsd = currency === "USD";
    $("depTitle").textContent = isUsd ? "💵 달러 입금 확인" : "₩ 원화 입금 확인";
    $("depLabel").textContent = isUsd ? "금액 (USD)" : "금액 (원)";
    $("depAmount").placeholder = isUsd ? "예: 380" : "예: 1000000";
    $("depAmount").step = isUsd ? "10" : "100000";
    $("depAmount").value = "";
    $("depNote").value = "";
    renderDepPreview();
    $("depModal").className = "modal-bg on";
    setTimeout(function(){ $("depAmount").focus(); }, 60);
  }
  function renderDepPreview(){
    var currency = view.dep.currency;
    var isUsd = currency === "USD";
    var amount = Number($("depAmount").value || 0);
    view.dep.amount = amount;
    var kr = (state && state.kr) || {};
    var us = (state && state.account) || {};
    var base = isUsd ? Number(us.equity_usd || 0) : Number((kr.account || {}).equity_usd || 0);
    var after = base + amount;
    var box = $("depPreview");
    box.textContent = "";
    function line(k, v, big){
      var d = el("div");
      d.appendChild(el("span", null, k));
      var b = el("b", null, v);
      d.appendChild(b);
      if (big) b.style.fontSize = "19px";
      box.appendChild(d);
    }
    if (isUsd){
      var sz = (function(eq){
        var total = Math.max(0, Number(eq) || 0);
        var buffer = Math.max(total * 0.15, 55);
        var usable = Math.max(0, total - buffer);
        var slot = Math.round(usable / 2 * 100) / 100;
        return {
          buffer: buffer, slotCap: slot,
          entry: Math.round(slot * 0.5 * 100) / 100,
          add: Math.round(slot * 0.5 * 100) / 100,
          breakout: Math.round(slot * 0.8 * 100) / 100
        };
      })(after);
      line("통화", "💵 달러 (USD)");
      line("현재 시드", usd(base));
      line("확인 후 시드", usd(after), true);
      line("안전 버퍼 max(15%, $55)", usd(sz.buffer));
      line("슬롯 한도", usd(sz.slotCap));
      line("눌림 1차 (50%) / 물타기 (50%)", usd(sz.entry) + " / " + usd(sz.add));
      line("돌파 1회 (80% · 손절 -3%)", usd(sz.breakout));
    } else {
      var ksz = sizingKrw(after);
      line("통화", "₩ 원화 (KRW)");
      line("현재 시드", krwText(base));
      line("확인 후 시드", krwText(after), true);
      line("안전 버퍼 max(15%, 100,000원)", krwText(ksz.buffer));
      line("슬롯 한도", krwText(ksz.slotCap));
      line("눌림 1차 (50%) / 물타기 (50%)", krwText(ksz.entry) + " / " + krwText(ksz.add));
      line("돌파 1회 (80% · 손절 -3%)", krwText(ksz.breakout));
      line("삼성전자 예시(71,000원)", "눌림 " + Math.floor(ksz.entry / 71000) + "주 / 돌파 " + Math.floor(ksz.breakout / 71000) + "주");
    }
  }
  function submitDeposit(){
    var amount = Number(view.dep.amount || 0);
    if (!(amount > 0)) { toast("금액을 입력하세요", "bad"); return; }
    var payload = {
      currency: view.dep.currency, kind: "DEPOSIT",
      amount: String(amount), amount_usd: String(amount), note: $("depNote").value || ""
    };
    api("/api/cashflows", {method:"POST", body: JSON.stringify(payload)})
      .then(function(res){
        $("depModal").className = "modal-bg";
        toast(res.message || "입금을 기록했습니다.", "good");
        view.market = view.dep.currency === "KRW" ? "kr" : "us";
        setMarket(view.market);
        return load();
      })
      .catch(function(e){ toast("입금 실패: " + (e.message || e), "bad"); });
  }

  function render(s){
    state = s;
    $("clock").textContent = (s.clock || {}).kst || "–";
    var conn = $("conn");
    conn.className = "chip ok";
    conn.lastChild.textContent = "실시간 연결";
    renderMarketbar();
    renderMode(s); renderSummary(s); renderControls(s);
    renderGuards(s); renderUniverse(s); renderPositions(s);
    renderKr(s);
    renderOrders(s); renderAlerts(s);
  }

  function fail(err){
    var conn = $("conn");
    conn.className = "chip bad";
    if (conn.lastChild) conn.lastChild.textContent = "연결 끊김";
    toast("대시보드를 불러오지 못했습니다: " + (err && err.message ? err.message : err), "bad");
  }

  function load(){
    return api("/api/status").then(render).catch(fail);
  }

  function action(body, okMsg){
    if (busy) return;
    busy = true;
    renderControls(state || {runner:{}, safety:{}});
    api("/api/control", {method:"POST", body: JSON.stringify(body)})
      .then(function(res){
        toast(res.message || okMsg || "완료했습니다.", "good");
        return load();
      })
      .catch(function(e){ toast(e.message || "실행하지 못했습니다.", "bad"); })
      .then(function(){ busy = false; if (state) renderControls(state); });
  }

  function once(){
    if (busy) return;
    busy = true;
    renderControls(state || {runner:{}, safety:{}});
    api("/api/run-once", {method:"POST", body: JSON.stringify({})})
      .then(function(res){
        var r = res.report || {};
        toast("1회 실행 완료" + (r.skipped ? " · " + r.skipped : "") + (r.orders ? " · 주문 " + r.orders + "건" : ""));
        return load();
      })
      .catch(function(e){ toast(e.message || "실행하지 못했습니다.", "bad"); })
      .then(function(){ busy = false; if (state) renderControls(state); });
  }

  $("btn-dry").addEventListener("click", function(){ action({action:"start", mode:"dry-run"}, "dry-run 루프를 시작했습니다."); });
  $("btn-paper").addEventListener("click", function(){ action({action:"start", mode:"paper"}, "paper 루프를 시작했습니다."); });
  $("btn-live").addEventListener("click", function(){
    if (!confirm("실계좌 실주문 모드로 전환합니다. 계속할까요?")) return;
    action({action:"start", mode:"live"}, "live 루프를 시작했습니다.");
  });
  $("btn-stop").addEventListener("click", function(){ action({action:"stop"}, "루프를 정지했습니다."); });
  $("btn-once").addEventListener("click", once);
  $("btn-halt").addEventListener("click", function(){
    var on = !(state && state.safety && state.safety.halted);
    action({action: on ? "halt-on" : "halt-off"}, on ? "킬스위치를 켰습니다." : "킬스위치를 해제했습니다.");
  });
  $("refresh").addEventListener("click", function(){ load().then(function(){ toast("새로고침 완료", "good"); }).catch(function(){}); });
  $("dep-usd").addEventListener("click", function(){ openDeposit("USD"); });
  $("dep-krw").addEventListener("click", function(){ openDeposit("KRW"); });
  $("depAmount").addEventListener("input", renderDepPreview);
  $("depCancel").addEventListener("click", function(){ $("depModal").className = "modal-bg"; });
  $("depModal").addEventListener("click", function(e){ if (e.target === $("depModal")) $("depModal").className = "modal-bg"; });
  $("depOk").addEventListener("click", submitDeposit);
  $("krCalc").addEventListener("input", updateKrCalc);
  document.querySelectorAll("[data-krw]").forEach(function(b){
    b.addEventListener("click", function(){ $("krCalc").value = b.getAttribute("data-krw"); updateKrCalc(); });
  });

  load();
  setInterval(function(){ if (!document.hidden) load(); }, 10000);
})();
</script>
</body>
</html>
"""
