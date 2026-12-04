"""봇 내장 웹 대시보드의 화면(HTML/CSS/JS) — 올인원 콕핏 에디션.

`web.py` 가 이 문자열을 그대로 내보내고 `__TOKEN__` 자리에 CSRF 토큰을 넣는다.
외부 CDN 없이 단독으로 뜨도록 폰트는 시스템 폰트 스택을 쓴다(Pretendard 가 설치돼 있으면 우선).
"""

PAGE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#050811">
<meta name="robots" content="noindex, nofollow">
<title>ALPHA SHIELD v3.4 · 올인원 봇 콕핏</title>
<script>
(function(){
  try {
    var t = localStorage.getItem("alpha_theme") || "night";
    document.documentElement.setAttribute("data-theme", t);
    if (t === "day") {
      var m = document.querySelector('meta[name="theme-color"]');
      if (m) m.setAttribute("content", "#FAF7F2");
    }
  } catch(e) {}
})();
</script>
<style>
  :root, [data-theme="night"]{
    --bg:#050811; --bg2:#090f1d;
    --card:rgba(17,24,40,.84); --card2:rgba(22,31,52,.88); --line:rgba(255,255,255,.085); --line2:rgba(255,255,255,.15);
    --fg:#f6f9ff; --fg2:#d5dfef; --muted:#adb9cd;
    --green:#26e6a6; --red:#ff526d; --amber:#ffc44d; --blue:#4e8cff; --violet:#b88eff;
    --shadow:0 20px 50px -15px rgba(0,0,0,.66), inset 0 1px 0 0 rgba(255,255,255,.09);
    --shadow-sm:0 10px 26px -10px rgba(0,0,0,.5), inset 0 1px 0 0 rgba(255,255,255,.06);
  }
  /* 피클 오피스 감성 데이 모드 (Day Mode - 웜 아이보리 & 포슬린 파스텔) */
  [data-theme="day"]{
    --bg:#FAF7F2; --bg2:#F3ECE1;
    --card:#FFFFFF; --card2:#FBF9F4; --line:rgba(135,120,100,.14); --line2:rgba(135,120,100,.22);
    --fg:#2C2621; --fg2:#4A423A; --muted:#665F55;
    --green:#3D7B52; --red:#D64253; --amber:#B8721D; --blue:#3E6FA8; --violet:#7354A8;
    --shadow:0 14px 34px -10px rgba(120,105,85,.10), 0 2px 8px rgba(120,105,85,.04), inset 0 1px 0 0 rgba(255,255,255,.9);
    --shadow-sm:0 8px 20px -6px rgba(120,105,85,.08), 0 1px 4px rgba(120,105,85,.03), inset 0 1px 0 0 rgba(255,255,255,.9);
  }
  [data-theme="day"] body{
    background:
      radial-gradient(1100px 580px at 12% -10%, rgba(230,157,69,.10) 0%, rgba(250,247,242,0) 60%),
      radial-gradient(940px 520px at 92% -6%, rgba(77,107,83,.09) 0%, rgba(250,247,242,0) 62%),
      radial-gradient(820px 500px at 50% 106%, rgba(115,84,168,.06) 0%, rgba(250,247,242,0) 68%),
      var(--bg);
    background-attachment:fixed;
    color:var(--fg);
  }
  [data-theme="day"] .topbar{
    background:rgba(250,247,242,.92); border-bottom-color:var(--line);
  }
  [data-theme="day"] .time-card{
    background:#FFFFFF; border-color:var(--line2); box-shadow:var(--shadow-sm);
  }
  [data-theme="day"] .tc-clock{
    background:linear-gradient(180deg,#2A2420 20%,#4D453E 100%);
    -webkit-background-clip:text;background-clip:text;color:transparent;
  }
  [data-theme="day"] .panel{
    background:#FFFFFF; border-color:var(--line); box-shadow:var(--shadow);
  }
  [data-theme="day"] .panel::before{
    background:linear-gradient(90deg,transparent,rgba(220,210,195,.4),transparent);
  }
  [data-theme="day"] .card{
    background:#FBF9F4; border-color:var(--line);
  }
  [data-theme="day"] .card:hover{
    border-color:var(--line2); box-shadow:var(--shadow-sm);
  }
  [data-theme="day"] .mstatus.open{
    color:#14683C; border-color:rgba(22,163,74,.55); background:#E9F7EE;
    box-shadow:0 6px 18px -6px rgba(22,163,74,.45);
  }
  [data-theme="day"] .mstatus.open .led{
    --mk-glow:rgba(22,163,74,.60); --mk-ring:rgba(22,163,74,.34);
    background:radial-gradient(circle at 32% 28%,#eafff1 0%,#22C55E 55%,#16A34A 100%);
  }
  [data-theme="day"] .mstatus.open .led::after{border-color:#16A34A}
  [data-theme="day"] .mstatus.ext{
    color:#1E40AF; border-color:rgba(37,99,235,.55); background:#E8F0FE;
    box-shadow:0 6px 18px -6px rgba(37,99,235,.42);
  }
  [data-theme="day"] .mstatus.ext .led{
    --mk-glow:rgba(37,99,235,.62); --mk-ring:rgba(37,99,235,.36);
    background:radial-gradient(circle at 32% 28%,#eef4ff 0%,#3B82F6 55%,#2563EB 100%);
  }
  [data-theme="day"] .mstatus.ext .led::after{border-color:#2563EB}
  [data-theme="day"] .mstatus.closed{
    color:#665E55; border-color:var(--line2); background:#F3EDE3;
  }
  [data-theme="day"] .mstatus.closed .led{
    background:#9CA3AF; box-shadow:0 0 0 3px rgba(156,163,175,.22); animation:none;
  }
  [data-theme="day"] .cockpit-dock{
    background:rgba(250,247,242,.92); border-bottom-color:var(--line);
  }
  [data-theme="day"] .marketbar{
    background:#EFE8DC; border-color:var(--line2);
  }
  [data-theme="day"] .mktbtn{
    color:var(--muted);
  }
  [data-theme="day"] .mktbtn.on{
    background:#FFFFFF; color:var(--fg); box-shadow:0 2px 8px rgba(120,105,85,.12);
  }
  [data-theme="day"] .pay.usd{
    background:linear-gradient(145deg,#3D7B54 0%,#2A5A3C 100%); border-color:#4D9668; color:#fff;
  }
  [data-theme="day"] .pay.krw{
    background:linear-gradient(145deg,#4A6BAA 0%,#344F82 100%); border-color:#6688CD; color:#fff;
  }
  [data-theme="day"] .modal{
    background:#FFFFFF; border-color:var(--line2); box-shadow:0 24px 60px -15px rgba(100,85,65,.25);
  }
  [data-theme="day"] .bot-bar{
    background:#FFFFFF; border-color:var(--line2);
  }
  [data-theme="day"] .bot-toggle.running{
    background:linear-gradient(135deg,#B82C3D 0%,#8E1F2D 100%); border-color:#D64253; color:#fff;
  }
  [data-theme="day"] .bot-toggle.stopped{
    background:linear-gradient(135deg,#3D7B52 0%,#295537 100%); border-color:#4EA06B; color:#fff;
  }
  [data-theme="day"] .chip{
    background:#FFFFFF; border-color:var(--line2); color:var(--fg2);
  }
  [data-theme="day"] button.ghost{
    background:#FBF9F4; border-color:var(--line2); color:var(--fg2);
  }
  [data-theme="day"] button.ghost:hover{
    background:#EFEAE0; color:var(--fg);
  }
  [data-theme="day"] .bot-iv-input{
    background:#FBF9F4; color:var(--fg); border-color:var(--line2);
  }
  [data-theme="day"] .bot-iv-chip{
    background:#FBF9F4; color:var(--fg2); border-color:var(--line);
  }
  [data-theme="day"] .bot-iv-chip:hover{
    background:#EFEAE0;
  }
  [data-theme="day"] .tag.dim{
    background:#F0EAE0; color:var(--muted); border-color:var(--line);
  }
  [data-theme="day"] .tag.brk{
    background:#F5EFFF; color:#6D4E9F; border-color:#E3D5FC;
  }
  [data-theme="day"] .tag.pull{
    background:#EEF3FA; color:#3E6FA8; border-color:#D4E2F4;
  }
  /* ☀️ 데이 모드 전면 가독성 보정 — 다크 표면이 남아 있던 컴포넌트 전부를 밝은 표면 + 진한 글자로 */
  [data-theme="day"] .mstatus{
    background:#F3EDE3; border-color:var(--line2); color:var(--fg2);
  }
  [data-theme="day"] .mkt-toggle{
    background:#FAF7F2; border-color:var(--line2); color:var(--muted);
  }
  [data-theme="day"] .mkt-toggle:hover{
    background:#F2EBDF; color:var(--fg); border-color:var(--fg2);
  }
  [data-theme="day"] .mkt-toggle.open{
    background:#EEF3FA; color:#2F5584; border-color:rgba(62,111,168,.45);
  }
  [data-theme="day"] .kpi{
    background:#FFFFFF; border-color:var(--line);
  }
  [data-theme="day"] .pos{
    background:#FBF9F4; border-color:rgba(62,111,168,.35);
  }
  [data-theme="day"] .sym{
    background:#FBF9F4;
  }
  [data-theme="day"] .sym .state{
    background:#F3EDE3; border-color:var(--line2); color:var(--fg2);
  }
  [data-theme="day"] .guard{
    background:#FBF9F4; border-color:var(--line);
  }
  [data-theme="day"] details.fold{
    background:#FFFFFF; border-color:var(--line2); box-shadow:var(--shadow-sm);
  }
  [data-theme="day"] details.fold[open]{
    background:#FFFFFF; border-color:rgba(62,111,168,.38);
  }
  [data-theme="day"] details.fold > summary{
    color:var(--fg2);
  }
  [data-theme="day"] details.fold > summary > span:last-child{
    background:#E7EFFA; border-color:rgba(62,111,168,.35); color:#2F5584;
  }
  [data-theme="day"] ul.log li{
    border-bottom-color:var(--line);
  }
  [data-theme="day"] .preview{
    background:#FBF9F4; border-color:rgba(62,111,168,.26);
  }
  [data-theme="day"] .preview div{
    border-bottom-color:var(--line);
  }
  [data-theme="day"] .preview b{
    color:#2C6A44;
  }
  [data-theme="day"] .dev-badge{
    background:#EAF1FA; color:#335C91; border-color:rgba(62,111,168,.32);
  }
  [data-theme="day"] .modal-bg{
    background:rgba(64,54,44,.40);
  }
  [data-theme="day"] .modal input{
    background:#FBF9F4; border-color:var(--line2); color:var(--fg);
  }
  [data-theme="day"] .qchip{
    background:#F3EDE3; border-color:var(--line2); color:var(--fg2);
  }
  [data-theme="day"] .toast{
    background:#FFFFFF; border-color:var(--line2); color:var(--fg);
    box-shadow:0 14px 36px rgba(110,95,75,.22);
  }
  [data-theme="day"] .toast.bad{
    background:#FDECEE; border-color:rgba(214,66,83,.45); color:#A82A39;
  }
  [data-theme="day"] .toast.good{
    background:#E9F3EC; border-color:rgba(61,123,82,.45); color:#2C6A44;
  }
  [data-theme="day"] .gauge-track{
    background:linear-gradient(90deg,rgba(214,66,83,.45) 0%,rgba(135,120,100,.22) 42%,rgba(61,123,82,.45) 100%);
  }
  [data-theme="day"] .gauge-dot{
    background:#2C2621; border-color:var(--green);
    box-shadow:0 0 0 2px rgba(255,255,255,.95), 0 0 8px rgba(61,123,82,.5);
  }
  [data-theme="day"] button.go{
    background:linear-gradient(135deg,#3D7B52,#2A5A3C); border-color:#4D9668; color:#fff;
  }
  [data-theme="day"] button.stop{
    background:linear-gradient(135deg,#B82C3D,#8E1F2D); border-color:#D64253; color:#fff;
  }
  [data-theme="day"] .theme-toggle{
    background:#FFFFFF; border-color:var(--line2); color:var(--fg2);
    box-shadow:0 2px 8px rgba(120,105,85,.08);
  }
  /* 테마 전환 버튼 */
  .theme-toggle{
    display:inline-flex; align-items:center; gap:6px; cursor:pointer;
    border:1px solid var(--line2); background:rgba(17,24,40,.88);
    backdrop-filter:blur(12px); -webkit-backdrop-filter:blur(12px);
    border-radius:999px; padding:6px 12px; font-size:14px;
    color:var(--fg2); font-weight:800; box-shadow:var(--shadow-sm);
    transition:all .2s cubic-bezier(.2,.8,.2,1); font-family:inherit; user-select:none;
  }
  .theme-toggle:hover{
    border-color:rgba(255,255,255,.3); color:var(--fg); transform:translateY(-1px);
  }
  [data-theme="day"] .theme-toggle{
    background:#FFFFFF; border-color:var(--line2); color:var(--fg2);
    box-shadow:0 2px 8px rgba(120,105,85,.08);
  }
  [data-theme="day"] .theme-toggle:hover{
    border-color:var(--fg2); color:var(--fg); background:#FDFBF7;
  }
  .theme-toggle .theme-icon{font-size:14.7px;line-height:1;display:inline-block;transition:transform .25s ease}
  .theme-toggle:hover .theme-icon{transform:rotate(18deg) scale(1.1)}
  *{box-sizing:border-box;word-break:keep-all}
  html,body{margin:0;padding:0}
  body{
    background:
      radial-gradient(1100px 580px at 12% -10%, rgba(78,140,255,.14) 0%, rgba(5,8,17,0) 60%),
      radial-gradient(940px 520px at 92% -6%, rgba(184,142,255,.12) 0%, rgba(5,8,17,0) 62%),
      radial-gradient(820px 500px at 50% 106%, rgba(38,230,166,.07) 0%, rgba(5,8,17,0) 68%),
      var(--bg);
    background-attachment:fixed;
    color:var(--fg);
    font-family:Pretendard,"Pretendard Variable",-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Malgun Gothic","Noto Sans KR","Segoe UI",Roboto,sans-serif;
    font-size:17px; font-weight:500; line-height:1.56; -webkit-text-size-adjust:100%;
    padding-bottom:48px;
    font-variant-numeric:tabular-nums;
    letter-spacing:-.012em;
  }
  .topbar{
    position:sticky; top:0; z-index:30; display:flex; flex-wrap:wrap; gap:12px;
    align-items:center; justify-content:space-between;
    padding:13px clamp(14px,3vw,30px);
    background:rgba(5,8,17,.88); backdrop-filter:blur(18px); -webkit-backdrop-filter:blur(18px);
    border-bottom:1px solid var(--line);
  }
  .brand{display:flex; align-items:center; gap:13px}
  .logo{
    width:44px;height:44px;border-radius:14px;display:grid;place-items:center;
    background:conic-gradient(from 210deg,#3b82f6,#06b6d4 35%,#8b5cf6 70%,#3b82f6);
    color:#fff;font-size:20px;font-weight:900;
    box-shadow:0 10px 26px -6px rgba(59,130,246,.45), inset 0 1px 1px rgba(255,255,255,.35);
  }
  .brand h1{margin:0;font-size:22.5px;letter-spacing:.02em;font-weight:900}
  .brand p{margin:1px 0 0;color:var(--muted);font-size:14px;font-weight:700}
  .topmeta{display:flex;align-items:center;gap:9px;flex-wrap:wrap}
  #clock{color:var(--fg2);font-size:15px;font-weight:800;display:none}
  main{max-width:1220px;margin:0 auto;padding:16px clamp(12px,3vw,26px) 0}

  /* 듀얼 시각 & 미장/국장 자동 점등 보드 */
  .time-board{
    display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:14px;
  }
  .time-card{
    background:linear-gradient(165deg,rgba(20,29,48,.92) 0%,rgba(12,17,30,.96) 100%);
    border:1px solid var(--line2);border-radius:20px;padding:13px 18px;
    box-shadow:var(--shadow-sm);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:nowrap;
  }
  .tc-left{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1 1 auto}
  .tc-label{color:var(--muted);font-size:clamp(11.5px,3.2vw,13.5px);font-weight:800;display:flex;align-items:center;gap:6px;white-space:nowrap}
  .tc-clock{
    font-size:clamp(23px,5.8vw,34px);font-weight:900;letter-spacing:-.03em;line-height:1.05;
    background:linear-gradient(180deg,#ffffff 35%,#b8c6e0 100%);
    -webkit-background-clip:text;background-clip:text;color:transparent;white-space:nowrap;
  }
  .tc-date{color:var(--fg2);font-size:inherit;font-weight:700}
  .tc-right{display:flex;flex-direction:column;align-items:flex-end;justify-content:center;gap:4px;flex:0 0 auto;min-width:105px}
  .idx-mini{font-size:clamp(11px,2.8vw,12.5px);font-weight:800;color:var(--muted);display:inline-flex;align-items:center;gap:5px;white-space:nowrap;text-align:right}
  .idx-mini b{font-weight:900}
  .mstatus{
    display:inline-flex;align-items:center;gap:7px;border-radius:12px;padding:6px 12px;
    font-size:clamp(11.5px,3vw,14.5px);font-weight:900;letter-spacing:-.015em;
    border:1px solid var(--line2);background:rgba(255,255,255,.05);color:var(--fg2);white-space:nowrap;
  }
  /* 장 상태 LED 공통 — 10px 원 + 바깥 링 확산(::after) */
  .mstatus .led{
    width:10px;height:10px;border-radius:50%;flex:0 0 auto;position:relative;
    background:#9CA3AF;box-shadow:0 0 0 3px rgba(156,163,175,.16);animation:none;
  }
  .mstatus .led::after{content:"";position:absolute;inset:0;border-radius:50%;opacity:0;pointer-events:none}
  .mstatus.open .led{--mk-glow:rgba(34,197,94,.95);--mk-ring:rgba(34,197,94,.55)}
  .mstatus.ext .led{--mk-glow:rgba(59,130,246,.95);--mk-ring:rgba(59,130,246,.55)}
  /* 정규장 개장 = 선명한 녹색 점등 */
  .mstatus.open{
    color:#d9ffe7;border-color:rgba(34,197,94,.62);
    background:linear-gradient(135deg,rgba(9,56,31,.92),rgba(4,30,17,.96));
    box-shadow:0 8px 24px -8px rgba(34,197,94,.55);
  }
  .mstatus.open .led{
    background:radial-gradient(circle at 32% 28%,#b9ffd2 0%,#22C55E 55%,#16A34A 100%);
    animation:mkGlow 1.5s infinite cubic-bezier(.4,0,.6,1);
  }
  .mstatus.open .led::after{border:2px solid #22C55E;animation:mkRing 1.5s infinite ease-out}
  /* 프리마켓 / 애프터마켓 = 선명한 파란색 점등 */
  .mstatus.ext{
    color:#DCE9FF;border-color:rgba(59,130,246,.62);
    background:linear-gradient(135deg,rgba(17,45,98,.92),rgba(9,25,58,.96));
    box-shadow:0 8px 24px -8px rgba(59,130,246,.55);
  }
  .mstatus.ext .led{
    background:radial-gradient(circle at 32% 28%,#c7ddff 0%,#3B82F6 55%,#2563EB 100%);
    animation:mkGlow 1.5s infinite cubic-bezier(.4,0,.6,1);
  }
  .mstatus.ext .led::after{border:2px solid #3B82F6;animation:mkRing 1.5s infinite ease-out}
  /* 휴장 / 장마감 = 차분한 회색, 점멸 없이 정지 */
  .mstatus.closed{color:#b5bfd1;border-color:rgba(255,255,255,.12);background:rgba(20,26,40,.82)}
  .mstatus.closed .led{background:#9CA3AF;box-shadow:0 0 0 3px rgba(156,163,175,.14);animation:none}
  .mstatus.closed .led::after{animation:none;opacity:0}
  @keyframes mkGlow{
    0%,100%{transform:scale(1);box-shadow:0 0 0 3px var(--mk-ring),0 0 10px 1px var(--mk-glow);opacity:1}
    50%{transform:scale(1.18);box-shadow:0 0 0 6px var(--mk-ring),0 0 20px 5px var(--mk-glow);opacity:.92}
  }
  @keyframes mkRing{
    0%{transform:scale(.9);opacity:.9}
    70%{opacity:.22}
    100%{transform:scale(2.9);opacity:0}
  }
  @media (max-width:720px){
    .time-board{grid-template-columns:1fr;gap:9px}
    .time-card{padding:12px 14px;flex-wrap:nowrap!important}
    .mstatus{padding:5px 10px;font-size:clamp(11.5px,2.9vw,13px)}
  }
  section{margin-bottom:15px}
  h2{font-size:17.5px;font-weight:900;margin:0 0 11px;letter-spacing:-.01em;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}

  .panel{
    background:linear-gradient(165deg,rgba(20,29,48,.86) 0%,rgba(12,17,30,.93) 100%);
    backdrop-filter:blur(16px); -webkit-backdrop-filter:blur(16px);
    border:1px solid var(--line);border-radius:22px;padding:17px clamp(14px,2vw,22px);
    box-shadow:var(--shadow);position:relative;overflow:hidden;
  }
  .panel::before{
    content:"";position:absolute;inset:0 0 auto 0;height:1px;
    background:linear-gradient(90deg,transparent,rgba(255,255,255,.15),transparent);pointer-events:none;
  }
  .panel.two{display:grid;grid-template-columns:1fr 1fr;gap:18px}

  /* 상단 마켓 도크 & 펀치형 입금 버튼 */
  .cockpit-dock{
    display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:14px;
  }
  .marketbar{
    display:inline-flex;gap:4px;padding:4px;
    border:1px solid var(--line2);background:rgba(11,16,28,.92);border-radius:16px;
  }
  [hidden]{display:none !important}
  .mkt{
    font:inherit;font-weight:800;font-size:15.2px;padding:8px 16px;border-radius:12px;
    border:0;background:transparent;color:var(--muted);cursor:pointer;min-height:38px;
  }
  .mkt.on{
    background:linear-gradient(135deg,#2563eb,#0ea5e9);color:#fff;
    box-shadow:0 6px 18px -6px rgba(14,165,233,.5);
  }
  .mkt-toggle{
    font:inherit;font-weight:800;font-size:13.5px;padding:6px 11px;border-radius:11px;
    border:1px dashed var(--line2);background:rgba(255,255,255,.03);color:var(--muted);
    cursor:pointer;min-height:34px;white-space:nowrap;
  }
  .mkt-toggle:hover{color:var(--fg);border-color:rgba(148,163,184,.45)}
  .mkt-toggle.open{border-style:solid;color:var(--sky);border-color:rgba(56,189,248,.4)}
  .depositrow{display:flex;gap:8px;flex-wrap:wrap}
  .pay{
    font:inherit;font-weight:800;font-size:15px;padding:8px 15px;border-radius:13px;
    cursor:pointer;border:1px solid;display:inline-flex;align-items:center;gap:7px;min-height:42px;
    box-shadow:var(--shadow-sm);
  }
  .pay.usd{background:linear-gradient(145deg,#147557,#0b4735);border-color:rgba(38,230,166,.45);color:#e0fff3}
  .pay.krw{background:linear-gradient(145deg,#43489e,#262a66);border-color:rgba(129,140,248,.48);color:#eef0ff}

  @keyframes botPulse{
    0%,100%{transform:scale(1);opacity:1}
    50%{transform:scale(1.22);opacity:.72}
  }
  .chip{
    display:inline-flex;align-items:center;gap:7px;border-radius:999px;
    padding:4px 11px;font-size:14px;font-weight:800;border:1px solid var(--line2);
    background:var(--card2);color:var(--fg2);white-space:nowrap;
  }
  .chip .dot{width:7px;height:7px;border-radius:50%;background:var(--muted)}
  .chip.ok{color:#b4fce1;border-color:rgba(38,230,166,.38);background:rgba(14,52,40,.85)}
  .chip.ok .dot{background:var(--green);box-shadow:0 0 8px var(--green);animation:botPulse 1.6s infinite}
  .chip.warn{color:#ffe7ae;border-color:rgba(255,196,77,.38);background:rgba(56,42,14,.85)}
  .chip.warn .dot{background:var(--amber);box-shadow:0 0 8px var(--amber)}
  .chip.bad{color:#ffd3da;border-color:rgba(255,82,109,.4);background:rgba(58,20,32,.85)}
  .chip.bad .dot{background:var(--red);box-shadow:0 0 8px var(--red)}
  .chip.calm .dot{background:var(--blue)}

  button{
    font:inherit;font-weight:800;border-radius:11px;border:1px solid var(--line2);
    background:var(--card2);color:var(--fg);padding:8px 15px;cursor:pointer;
    transition:transform .12s ease, filter .15s ease, border-color .15s ease; min-height:40px;
  }
  button:hover:not(:disabled){filter:brightness(1.12);transform:translateY(-1px);border-color:rgba(255,255,255,.26)}
  button:active:not(:disabled){transform:translateY(1px)}
  button:disabled{opacity:.42;cursor:not-allowed}
  button.primary{background:linear-gradient(135deg,#2563eb,#1d4ed8);border-color:rgba(96,165,250,.55);color:#fff}
  button.go{background:linear-gradient(135deg,#12543f,#0c3b2c);border-color:rgba(38,230,166,.45);color:#d2fff0}
  button.stop{background:linear-gradient(135deg,#4c1927,#33111b);border-color:rgba(255,82,109,.45);color:#ffdbe1}
  button.ghost{background:rgba(255,255,255,.04);box-shadow:none}

  .modebar{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
  .modebig{font-size:16.7px;font-weight:900;margin-right:4px}

  .cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:11px}
  .kpi{
    background:linear-gradient(165deg,rgba(21,30,50,.86) 0%,rgba(13,19,33,.92) 100%);
    border:1px solid var(--line);border-radius:18px;padding:13px 15px;box-shadow:var(--shadow-sm);
  }
  .kpi .label{color:var(--muted);font-size:14px;font-weight:800}
  .kpi .value{font-size:25px;font-weight:900;margin-top:3px;letter-spacing:-.02em}
  .kpi .sub{color:var(--fg2);font-size:13.5px;font-weight:700;margin-top:3px}
  .up{color:var(--green)} .down{color:var(--red)} .flat{color:var(--fg2)} .brk{color:#d8bfff}

  /* 보유 슬롯: 라이브 타겟 게이지 */
  .pos{
    background:linear-gradient(165deg,rgba(23,33,56,.92),rgba(13,19,33,.96));
    border:1px solid rgba(96,165,250,.35);border-radius:18px;padding:14px 16px;margin-bottom:10px;
  }
  .pos .head{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}
  .pos .tick{font-size:19.5px;font-weight:900;display:flex;align-items:center;gap:8px}
  .pos .pnl{font-size:19.5px;font-weight:900}
  .gauge-track{
    position:relative;height:8px;border-radius:99px;margin:10px 0 6px;
    background:linear-gradient(90deg,rgba(255,82,109,.45) 0%,rgba(255,255,255,.12) 42%,rgba(38,230,166,.45) 100%);
  }
  .gauge-dot{
    position:absolute;top:50%;width:14px;height:14px;border-radius:50%;
    transform:translate(-50%,-50%);background:#fff;border:3px solid var(--green);
    box-shadow:0 0 10px rgba(38,230,166,.8);
  }
  .pos .kv{display:grid;grid-template-columns:repeat(3,1fr);gap:6px 12px;margin-top:8px;font-size:14.3px;color:var(--fg2)}

  /* 스마트 시그널 보드 (타점 임박순 + 근접도 게이지 + 클릭 시 상세) */
  .symgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}
  .sym{
    background:linear-gradient(165deg,rgba(21,30,52,.88),rgba(12,18,32,.94));
    border:1px solid var(--line);border-radius:16px;padding:12px 14px;cursor:pointer;
    box-shadow:var(--shadow-sm);transition:transform .15s ease, border-color .15s ease;
  }
  .sym:hover{transform:translateY(-1.5px);border-color:var(--line2)}
  .sym.ready{border-color:rgba(38,230,166,.55);box-shadow:0 10px 26px -10px rgba(38,230,166,.26), 0 0 0 1px rgba(38,230,166,.2) inset}
  .sym.breakout{border-color:rgba(184,142,255,.6);box-shadow:0 10px 26px -10px rgba(184,142,255,.3), 0 0 0 1px rgba(184,142,255,.22) inset}
  .sym.held{border-color:rgba(78,140,255,.5)}
  .sym .head{display:flex;justify-content:space-between;align-items:baseline;gap:8px;margin-bottom:5px}
  .sym .tick{font-size:18.5px;font-weight:900;display:flex;align-items:center;gap:6px}
  .sym .mode-pill{font-size:12px;font-weight:800;padding:2px 6px;border-radius:6px;background:rgba(78,140,255,.15);color:#a8c7ff;border:1px solid rgba(78,140,255,.3)}
  .sym .mode-pill.brk{background:rgba(184,142,255,.18);color:#e2ccff;border-color:rgba(184,142,255,.4)}
  .sym .px{font-size:18px;font-weight:900;text-align:right}
  .prox-bar{height:4px;border-radius:99px;background:rgba(255,255,255,.06);overflow:hidden;margin:6px 0}
  .prox-bar i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,#3b82f6,#26e6a6)}
  .sym.breakout .prox-bar i{background:linear-gradient(90deg,#8b5cf6,#ec4899)}
  .sym .core-line{
    display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;
    font-size:13.7px;color:var(--muted);font-weight:800;
  }
  .sym .core-line b{color:var(--fg);font-weight:800}
  .sym .kv{
    display:none;grid-template-columns:1fr 1fr;gap:4px 12px;font-size:13.7px;color:var(--fg2);
    margin-top:8px;padding-top:7px;border-top:1px dashed rgba(255,255,255,.12);
  }
  .sym.open .kv{display:grid}
  .kv div{display:flex;justify-content:space-between;gap:8px}
  .kv b{color:var(--fg);font-weight:800}
  .sym .state{
    font-size:13px;font-weight:800;
    display:inline-flex;align-items:center;gap:4px;padding:2px 8px;border-radius:7px;
    background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.07);
  }
  .sym .state.up{background:rgba(38,230,166,.15);color:#98f8d6;border-color:rgba(38,230,166,.35)}
  .sym .state.brk{background:rgba(184,142,255,.18);color:#e2ccff;border-color:rgba(184,142,255,.4)}
  .sym .state.warn{background:rgba(255,196,77,.15);color:#ffe299;border-color:rgba(255,196,77,.35)}
  .sym .state.down{background:rgba(255,82,109,.15);color:#ffa6b6;border-color:rgba(255,82,109,.35)}

  /* 접기/펼치기(Details Drawer) */
  details.fold{
    margin-bottom:14px;border:1px solid var(--line2);border-radius:18px;
    background:rgba(13,19,33,.82);backdrop-filter:blur(14px);overflow:hidden;
  }
  details.fold[open]{border-color:rgba(78,140,255,.38);background:rgba(16,23,40,.92)}
  details.fold > summary{
    list-style:none;cursor:pointer;padding:12px 16px;
    display:flex;align-items:center;justify-content:space-between;gap:10px;
    font-size:15.2px;font-weight:800;color:var(--fg2);user-select:none;
  }
  details.fold > summary > span:last-child{
    font-size:13.5px;font-weight:800;color:#a8c3ff;
    padding:3px 10px;border-radius:999px;background:rgba(78,140,255,.14);border:1px solid rgba(78,140,255,.3);
    white-space:nowrap;flex:0 0 auto;
  }
  details.fold > summary::-webkit-details-marker{display:none}
  details.fold > summary:hover{color:#fff;background:rgba(255,255,255,.02)}
  details.fold > .fold-body{padding:14px 18px 18px;border-top:1px solid var(--line)}

  .controls{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:4px}
  .hint{color:var(--muted);font-size:14.3px;font-weight:700;margin:8px 0 0;line-height:1.55}
  .guardgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(235px,1fr));gap:10px}
  .guard{
    background:rgba(18,26,45,.88);border:1px solid var(--line);border-radius:14px;
    padding:12px 14px;border-left-width:5px;
  }
  .guard.pass{border-left-color:#1f9d6f}
  .guard.block{border-left-color:#e0445e}
  .guard.unknown{border-left-color:#b89714}
  .guard.armed{border-left-color:#3b76e6}
  .guard.boost{border-left-color:#a855f7}
  .guard h3{margin:0 0 4px;font-size:15.7px;font-weight:800;display:flex;justify-content:space-between;gap:8px;align-items:center}
  .guard .st{font-size:13px;font-weight:800;padding:2px 8px;border-radius:999px;background:rgba(8,14,25,.85);border:1px solid var(--line2);color:var(--fg2)}
  .guard .num{font-size:18px;font-weight:900;margin:2px 0}
  .guard .desc{color:var(--muted);font-size:13.7px;line-height:1.45}

  ul.log{list-style:none;margin:0;padding:0;font-size:14.4px}
  ul.log li{display:grid;grid-template-columns:122px 64px 1fr;gap:8px;padding:7px 2px;border-bottom:1px solid rgba(255,255,255,.06);align-items:baseline}
  ul.log li .t{color:var(--muted);font-size:13.5px}
  ul.log li .m{color:var(--fg2)}
  ul.log li .s{font-weight:800;font-size:13.5px}
  .empty{color:var(--muted);font-size:14.4px;font-weight:700;padding:4px 2px}
  .foot{color:var(--muted);font-size:13.7px;margin:9px 0 0;line-height:1.55}

  /* PC / 스마트폰 자동 감지 모달 & 바텀 시트 */
  .modal-bg{
    position:fixed;inset:0;background:rgba(2,5,12,.78);
    backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);
    z-index:60;display:none;align-items:center;justify-content:center;padding:20px;
  }
  .modal-bg.on{display:flex}
  .modal{
    width:min(620px,96vw);max-height:88vh;overflow-y:auto;
    background:linear-gradient(170deg,#17223a,#0c1220);
    border:1px solid rgba(110,155,255,.3);border-radius:24px;padding:22px 24px;
    box-shadow:0 32px 84px rgba(0,0,0,.78), inset 0 1px 0 rgba(255,255,255,.15);
  }
  .modal-grid{display:grid;grid-template-columns:1.05fr 1fr;gap:16px;align-items:start}
  html[data-device="mobile"] .modal-bg{align-items:flex-end;padding:0}
  html[data-device="mobile"] .modal{
    width:100%;max-width:100%;max-height:88dvh;
    border-radius:26px 26px 0 0;border-bottom:0;
    padding:16px 18px calc(20px + env(safe-area-inset-bottom, 0px));
  }
  html[data-device="mobile"] .modal-grid{grid-template-columns:1fr;gap:10px}
  @media (max-width:720px){
    .modal-bg{align-items:flex-end;padding:0}
    .modal{
      width:100%;max-width:100%;max-height:88dvh;
      border-radius:26px 26px 0 0;border-bottom:0;
      padding:16px 18px calc(20px + env(safe-area-inset-bottom, 0px));
    }
    .modal-grid{grid-template-columns:1fr;gap:10px}
    .cockpit-dock{flex-direction:column;align-items:stretch}
    .marketbar{width:100%;display:grid;grid-template-columns:repeat(3,1fr)}
    [hidden]{display:none !important}
  .mkt{text-align:center;padding:8px 4px;font-size:14.2px}
    .depositrow{width:100%;display:grid;grid-template-columns:1fr 1fr}
    .pay{justify-content:center;font-size:14.2px;padding:9px 8px;white-space:nowrap}
    .symgrid{grid-template-columns:1fr}
    .pos .head{flex-direction:column;align-items:flex-start;gap:4px}
    .pos .kv{grid-template-columns:1fr}
  }
  .modal h3{margin:0 0 4px;font-size:20.5px;font-weight:900;display:flex;align-items:center;justify-content:space-between;gap:8px}
  .dev-badge{font-size:12.5px;font-weight:800;padding:2px 8px;border-radius:999px;background:rgba(78,140,255,.15);color:#a8c7ff;border:1px solid rgba(78,140,255,.32)}
  .modal .hint{margin:0 0 12px}
  .modal label{display:block;color:var(--muted);font-size:14px;font-weight:800;margin:6px 0 5px}
  .modal input{
    width:100%;font:inherit;font-size:22px;font-weight:900;padding:11px 14px;border-radius:13px;
    background:#070c17;border:1px solid var(--line2);color:var(--fg);
  }
  .quick-chips{display:flex;gap:6px;flex-wrap:wrap;margin:8px 0 10px}
  .qchip{
    border:1px solid var(--line2);background:rgba(255,255,255,.05);color:var(--fg2);
    font:inherit;font-size:13.5px;font-weight:800;padding:5px 11px;border-radius:999px;cursor:pointer;min-height:32px;
  }
  .preview{margin-top:0;padding:13px;border:1px solid rgba(78,140,255,.28);border-radius:15px;background:#070c17}
  .preview div{display:flex;flex-direction:column;align-items:flex-start;gap:2px;padding:6px 0;border-bottom:1px solid rgba(255,255,255,.06);font-size:14px;font-weight:800;color:var(--muted)}
  @media (min-width:520px){
    .preview div{flex-direction:row;justify-content:space-between;align-items:baseline;gap:8px;font-size:14.4px;color:var(--fg2)}
  }
  .preview div:last-child{border-bottom:0}
  .preview b{color:#a8fbd9;font-size:15.7px}

  .toast{
    pointer-events:none;
    position:fixed;left:50%;bottom:26px;transform:translateX(-50%) translateY(20px);
    background:rgba(14,22,38,.96);backdrop-filter:blur(12px);
    border:1px solid var(--line2);color:var(--fg);
    padding:11px 18px;border-radius:13px;font-weight:800;box-shadow:0 14px 36px rgba(0,0,0,.55);
    opacity:0;transition:all .22s ease;z-index:60;max-width:92vw;text-align:center;
  }
  .toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
  .toast.bad{border-color:rgba(255,82,109,.45);background:rgba(46,18,28,.96)}
  .toast.good{border-color:rgba(38,230,166,.45);background:rgba(14,44,35,.96)}
  footer{max-width:1220px;margin:0 auto;padding:8px clamp(14px,3vw,26px) 28px;color:var(--muted);font-size:13.5px;line-height:1.7}

  @media (max-width:860px){
    .panel.two{grid-template-columns:1fr}
    .cards{grid-template-columns:1fr 1fr}
    ul.log li{grid-template-columns:1fr;gap:2px}
    .pos .kv{grid-template-columns:1fr 1fr}
  }
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <div class="logo">▲</div>
    <div>
      <h1>ALPHA SHIELD</h1>
      <p>v3.4 올인원 콕핏 · 미국장 10종목 & 코스피 10종목 2슬롯 자동매매 · 투트랙(눌림 50% / 돌파 80%)</p>
    </div>
  </div>
  <div class="topmeta">
    <button class="theme-toggle" id="themeToggleBtn" type="button" aria-label="테마 전환" title="낮/밤 모드 전환">
      <span class="theme-icon" id="themeIcon">🌙</span>
      <span class="theme-text" id="themeText">Night</span>
    </button>
    <span id="clock">–</span>
    <span class="chip" id="conn"><span class="dot"></span><span>연결 중</span></span>
    <button id="refresh" class="ghost">새로고침</button>
  </div>
</header>

<main>
  <!-- 우리나라 시각 + 국장 상태 + 코스피 지수 / 미국 시각 + 미장 상태 + 나스닥 지수 -->
  <div class="time-board">
    <div class="time-card">
      <div class="tc-left">
        <span class="tc-label">🇰🇷 한국 시각 (KST) · <span class="tc-date" id="koDate">—</span></span>
        <span class="tc-clock" id="krClock">--:--:--</span>
      </div>
      <div class="tc-right">
        <span class="mstatus closed" id="krMarketBadge">
          <span class="led"></span>
          <span id="krMarketText">🇰🇷 국장 시작전</span>
        </span>
        <span class="idx-mini" id="kospiMini">코스피 —</span>
      </div>
    </div>
    <div class="time-card">
      <div class="tc-left">
        <span class="tc-label">🇺🇸 미국 동부 (ET) · <span class="tc-date" id="etDate">—</span></span>
        <span class="tc-clock" id="usClock">--:--:--</span>
      </div>
      <div class="tc-right">
        <span class="mstatus closed" id="usMarketBadge">
          <span class="led"></span>
          <span id="usMarketText">🇺🇸 미장 시작전</span>
        </span>
        <span class="idx-mini" id="nasdaqMini">나스닥 —</span>
      </div>
    </div>
  </div>

  <div class="cockpit-dock">
    <div class="marketbar" id="marketbar"></div>
    <div class="depositrow">
      <button class="pay usd" id="dep-usd">💵 달러 입금 확인</button>
      <button class="pay krw" id="dep-krw">₩ 원화 입금 확인</button>
    </div>
  </div>

  <div id="uspanel">
    <section class="modebar" id="modebar"></section>

    <section>
      <div class="cards" id="summary"></div>
    </section>

    <section class="panel">
      <h2><span>보유 슬롯 (최대 2)</span><span class="muted" style="font-size:13.5px">눌림 50%+50% / 돌파 80%(손절 -3%) · +3% 조기 트레일링</span></h2>
      <div id="positions"></div>
    </section>

    <section class="panel">
      <h2><span>10종목 유니버스 판정</span><span class="muted" style="font-size:13.5px">타점 임박순 자동 정렬 · 카드 클릭 시 상세</span></h2>
      <div class="symgrid" id="universe"></div>
      <p class="foot" id="universeFoot">–</p>
    </section>

    <details class="fold">
      <summary>
        <span>⚙️ 🇺🇸 미국장 운용 제어 & 다중 방어막 (8대 가드)</span>
        <span style="font-size:13.5px;color:var(--muted)">▾ 펼치기</span>
      </summary>
      <div class="fold-body">
        <div class="controls">
          <button id="btn-dry" class="go">백그라운드 시작 · dry-run</button>
          <button id="btn-paper" class="primary">백그라운드 시작 · paper</button>
          <button id="btn-once">1회 즉시 실행</button>
          <button id="btn-stop" class="stop">정지</button>
          <button id="btn-halt">킬스위치 ON</button>
          <button id="btn-ks-reset" class="stop" hidden>계좌 Kill Switch 해제</button>
          <button id="btn-live" disabled>실주문 전환 (잠김)</button>
        </div>
        <p class="hint" id="controlhint" style="margin-bottom:14px">–</p>
        <div class="guardgrid" id="guards"></div>
        <p class="foot">매수는 fail-closed(확인 불가 → 정지), 매도는 fail-open(청산은 계속). 장중 입출금은 손익/MDD에서 자동 분리됩니다.</p>
      </div>
    </details>
  </div>

  <div id="krpanel" hidden>
    <section>
      <div class="cards" id="krsummary"></div>
    </section>

    <section class="panel">
      <h2><span>코스피 슬롯 (최대 2)</span><span class="muted" style="font-size:13.5px">정수 1주 · 눌림 50% / 돌파 80%</span></h2>
      <div id="krpositions"></div>
    </section>

    <section class="panel">
      <h2><span>코스피 10종목 판정</span><span class="muted" style="font-size:13.5px">타점 임박순 자동 정렬 · 카드 클릭 시 상세</span></h2>
      <div class="symgrid" id="kruniverse"></div>
      <p class="foot" id="kruniverseFoot">–</p>
    </section>

    <details class="fold">
      <summary>
        <span>📐 🇰🇷 원화 동적 시드 계산기 & 세션 규칙</span>
        <span style="font-size:13.5px;color:var(--muted)">▾ 펼치기</span>
      </summary>
      <div class="fold-body">
        <p class="foot" id="krformula" style="margin-top:0">–</p>
        <div class="controls" style="margin-top:10px">
          <input id="krCalc" type="number" min="0" step="100000" value="0" inputmode="numeric"
            style="font:inherit;font-size:16.2px;font-weight:800;padding:8px 12px;border-radius:10px;background:var(--card2);border:1px solid var(--line2);color:var(--fg);max-width:200px">
          <button class="ghost" data-krw="1000000">100만원</button>
          <button class="ghost" data-krw="3000000">300만원</button>
          <button class="ghost" data-krw="10000000">1,000만원</button>
        </div>
        <p class="hint" id="krCalcOut">–</p>
        <p class="foot" id="krsession">–</p>
      </div>
    </details>
  </div>

  <details class="fold">
    <summary>
      <span>📋 최근 주문 & 알림·판정 로그</span>
      <span style="font-size:13.5px;color:var(--muted)">▾ 펼치기</span>
    </summary>
    <div class="fold-body">
      <div class="panel two" style="padding:0;background:none;border:0;box-shadow:none">
        <div>
          <h2>최근 주문</h2>
          <ul class="log" id="orders"></ul>
        </div>
        <div>
          <h2>알림 · 판정 로그</h2>
          <ul class="log" id="alerts"></ul>
        </div>
      </div>
    </div>
  </details>
</main>

<div class="modal-bg" id="depModal">
  <div class="modal" role="dialog" aria-modal="true" aria-labelledby="depTitle">
    <h3><span id="depTitle">💵 달러 입금 확인</span><span class="dev-badge" id="deviceBadge">💻 PC 뷰</span></h3>
    <p class="hint" id="depSub">입금은 수익이 아닙니다 — 퀵 칩을 누르거나 금액을 입력하면 배분 금액이 실시간 갱신됩니다.</p>
    <div class="modal-grid">
      <div>
        <label for="depAmount" id="depLabel">금액 (USD)</label>
        <input id="depAmount" type="number" min="0" step="10" placeholder="0" inputmode="decimal">
        <div class="quick-chips" id="depQuickChips"></div>
        <input id="depNote" type="text" placeholder="메모 (선택, 예: 11월 추가 입금)" style="font-size:14.7px;font-weight:700;margin-top:4px">
      </div>
      <div>
        <div class="preview" id="depPreview"></div>
        <div class="controls" style="margin-top:12px;justify-content:flex-end">
          <button class="ghost" id="depCancel">취소</button>
          <button class="primary" id="depOk">✓ 원탭 입금 확인</button>
        </div>
      </div>
    </div>
  </div>
</div>

<footer>
  <div>이 화면은 <b>127.0.0.1</b> 에만 열리는 로컬 대시보드입니다. 실주문은 <code>LIVE_ORDERS=true</code> 와 <code>state/ARMED</code> 파일이 모두 있을 때만 열립니다.</div>
  <div>전략 수치의 단일 출처는 <code>config/strategy.yaml</code> · <code>config/strategy_kr.yaml</code> · <code>config/guards.yaml</code> 입니다.</div>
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
  function clamp(v, a, b){ return Math.max(a, Math.min(b, v)); }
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
    box.appendChild(kpi("주문가능 현금", usd(a.spendable_usd), "현금 " + usd(a.cash_usd) + " − 버퍼 " + usd(a.buffer_usd)));
    box.appendChild(kpi("슬롯 · 1회 매수금", (sl.used || 0) + " / " + (sl.total || 2),
      "눌림 1차 " + usd((sl.tier || {}).entry_usd) + " · 돌파(80%) " + usd(brkUsd)));
    var pnl = Number(t.pnl_usd || 0);
    box.appendChild(kpi("당일 손익", (pnl > 0 ? "+" : "") + usd(pnl), (t.equity_open ? "기준 " + usd(t.equity_open) : "기준 미기록") + " · " + pct(t.pnl_pct), cls(pnl)));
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
    var ksBtn = $("btn-ks-reset");
    var ksActive = !!(s.kill_switch && s.kill_switch.active);
    ksBtn.hidden = !ksActive;
    ksBtn.disabled = busy;
    ksBtn.textContent = "계좌 Kill Switch 해제" + (s.kill_switch && s.kill_switch.reason ? " · " + s.kill_switch.reason : "");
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
    "breakout-below-vwap":"VWAP 하단 돌파 차단",
    "breakout-overextended":"당일 과열(+5% 초과) 돌파 차단", "volume-dump-block":"대량음봉 급락 차단",
    "no-dip":"눌림 부족", "rsi-too-high":"RSI(2) 높음",
    "chase-block":"추격 차단(RSI≥70)", "below-sma-floor":"SMA200×0.93 미달",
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
  function signalProximity(u){
    if (u.status === "ready") return 100;
    if (u.held) return 95;
    if (u.last_price === null || u.last_price === undefined) return 0;
    var dd = Math.abs(Math.min(0, Number(u.drawdown_pct || 0)));
    var th = Math.max(0.5, Math.abs(Number(u.threshold_pct || 1.5)));
    var dipRatio = clamp((dd / th) * 60, 0, 60);
    var rsi = (u.rsi2 === null || u.rsi2 === undefined) ? 50 : Number(u.rsi2);
    var rsiScore = rsi <= 30 ? 30 : clamp(((50 - rsi) / 35) * 25, 0, 25);
    var rvol = Number(u.rvol || 0);
    var brkScore = rvol >= 2.0 ? clamp((rvol / 2.5) * 75, 0, 88) : 0;
    return Math.round(Math.max(dipRatio + rsiScore, brkScore));
  }

  function renderUniverse(s){
    var box = $("universe");
    box.textContent = "";
    var list = (s.universe || []).slice().sort(function(a, b){ return signalProximity(b) - signalProximity(a); });
    if (!list.length) {
      box.appendChild(el("div", "empty", "시세를 아직 받지 못했습니다. 잠시 후 새로고침하세요."));
    }
    list.forEach(function(u){
      var isBrk = u.entry_mode === "breakout" || u.reason === "breakout";
      var cardCls = u.status === "ready" ? (isBrk ? "breakout" : "ready") : (u.held ? "held" : "");
      var card = el("div", "sym " + cardCls);
      card.addEventListener("click", function(){ card.classList.toggle("open"); });

      var head = el("div", "head");
      var left = el("div");
      var tickRow = el("div", "tick", u.symbol);
      if (u.last_price !== null && u.last_price !== undefined){
        tickRow.appendChild(el("span", "mode-pill" + (isBrk ? " brk" : ""), isBrk ? "⚡돌파 80%" : "눌림 50%"));
      }
      left.appendChild(tickRow);
      head.appendChild(left);
      var right = el("div", null);
      right.appendChild(el("div", "px", usd(u.last_price) + " (" + pct(u.change_pct) + ")"));
      head.appendChild(right);
      card.appendChild(head);

      var pBar = el("div", "prox-bar");
      var pFill = el("i");
      pFill.style.width = signalProximity(u) + "%";
      pBar.appendChild(pFill);
      card.appendChild(pBar);

      var core = el("div", "core-line");
      var metrics = el("span");
      metrics.innerHTML = "낙폭 <b>" + pct(u.drawdown_pct) + "</b> · RSI <b>" + num(u.rsi2) + "</b>" + (u.rvol ? " · RVOL <b>" + u.rvol + "x</b>" : "");
      core.appendChild(metrics);
      var label = u.status_label || reasonText(u.reason);
      var st = el("span", "state " + stateTone(u), (u.status === "ready" ? "● " : (u.held ? "◆ " : "○ ")) + label);
      core.appendChild(st);
      card.appendChild(core);

      if (u.ext_change_pct !== null && u.ext_change_pct !== undefined){
        var extTag = u.ext_session === "pre" ? "프리마켓" : (u.ext_session === "post" ? "애프터마켓" : "야간장");
        var extLine = el("div", "core-line");
        extLine.innerHTML = extTag + " <b>" + usd(u.ext_price) + " (" + pct(u.ext_change_pct) + ")</b>" + (u.gap_blocked ? " · <b>갭차단</b>" : "");
        card.appendChild(extLine);
      }

      var kv = el("div", "kv");
      function row(k, v){ var d = el("div"); d.appendChild(el("span", null, k)); d.appendChild(el("b", null, v)); kv.appendChild(d); }
      row("ATR(20)", mag(u.atr_pct));
      row("진입 임계", mag(u.threshold_pct));
      row("SMA200", usd(u.sma200));
      row("슬롯 점수", num(u.score));
      card.appendChild(kv);

      box.appendChild(card);
    });
    var ext = s.extended || {};
    var extNote = (ext.label && ext.label !== "정규장")
      ? ext.label + " 기준 · " + (ext.index_symbol || "QQQ") + " " + pct(ext.index_gap_pct)
        + (ext.blocked && ext.blocked.length ? " · 갭차단 " + ext.blocked.slice(0, 4).join(" ") : "") + " · "
      : "";
    $("universeFoot").textContent = extNote + (s.universe_note || "");
  }

  function renderPositions(s){
    var box = $("positions");
    box.textContent = "";
    var list = s.positions || [];
    if (!list.length) {
      box.appendChild(el("div", "empty", "📡 보유 포지션 없음 — " + ((s.slots || {}).free || 0) + "슬롯 타점 스캔 중 (눌림 50%+50% / 돌파 80%·손절 -3%)"));
      return;
    }
    list.forEach(function(p){
      var isBrk = p.entry_mode === "breakout";
      var card = el("div", "pos");
      var head = el("div", "head");
      var l = el("div");
      var tickRow = el("div", "tick", p.symbol);
      tickRow.appendChild(el("span", "chip " + (isBrk ? "warn" : "ok"), isBrk ? "⚡ 돌파 80%" : "🛡️ 눌림목 50%"));
      l.appendChild(tickRow);
      l.appendChild(el("div", "chg", "수량 " + p.qty + "주 · 평단 " + usd(p.avg_price) + " → 현재 " + usd(p.last_price)));
      head.appendChild(l);
      var pnl = Number(p.pnl_pct || 0);
      head.appendChild(el("div", "pnl " + cls(pnl), pct(p.pnl_pct) + " (" + usd(p.pnl_usd) + ")"));
      card.appendChild(head);

      var stopPct = -Math.abs(Number(p.stop_loss_pct || (isBrk ? 3 : 5)));
      var tpPct = Number(p.tp_target_pct || 8);
      var span = Math.abs(stopPct) + tpPct;
      var dotLeft = clamp(((pnl - stopPct) / Math.max(span, 1)) * 100, 3, 97);
      var track = el("div", "gauge-track");
      var dot = el("span", "gauge-dot");
      dot.style.left = dotLeft + "%";
      track.appendChild(dot);
      card.appendChild(track);

      var kv = el("div", "kv");
      function row(k, v){ var d = el("div"); d.appendChild(el("span", null, k)); d.appendChild(el("b", null, v)); kv.appendChild(d); }
      row("목표 익절", "+" + num(p.tp_target_pct) + "% · " + usd(p.tp_price));
      row("손절" + (isBrk ? "(돌파)" : ""), "−" + num(p.stop_loss_pct) + "% · " + usd(p.stop_price));
      row("조기 트레일링", p.trailing ? ("가동 중 · 고점 " + usd(p.trailing.high)) : "+3.0% 도달 시 즉시 가동(-2%)");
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

  var view = {
    market: "us",
    showKr: (function(){ try { return localStorage.getItem("alpha_show_kr") === "1"; } catch (e) { return false; } })(),
    dep: { currency: "USD", amount: 0 }
  };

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
    document.querySelectorAll("#marketbar .mkt[data-market]").forEach(function(b){
      b.className = "mkt" + (b.getAttribute("data-market") === m ? " on" : "");
    });
    $("uspanel").hidden = (m === "kr");
    $("krpanel").hidden = (m === "us");
  }
  function applyKrVisibility(){
    var show = !!view.showKr;
    document.querySelectorAll('#marketbar .mkt[data-market="kr"], #marketbar .mkt[data-market="all"]').forEach(function(b){
      b.hidden = !show;
    });
    if ($("dep-krw")) $("dep-krw").hidden = !show;
    var tbtn = $("krToggleBtn");
    if (tbtn){
      tbtn.textContent = show ? "코스피 접기" : "🇰🇷 코스피 +";
      tbtn.title = show ? "코스피·통합 탭 숨기기" : "코스피·통합 탭 펼치기";
      tbtn.className = "mkt-toggle" + (show ? " open" : "");
    }
    if (!show && view.market !== "us"){
      setMarket("us");
    }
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
    var tbtn = el("button", "mkt-toggle", "🇰🇷 코스피 +");
    tbtn.id = "krToggleBtn";
    tbtn.type = "button";
    tbtn.addEventListener("click", function(){
      view.showKr = !view.showKr;
      try { localStorage.setItem("alpha_show_kr", view.showKr ? "1" : "0"); } catch (e) {}
      applyKrVisibility();
    });
    box.appendChild(tbtn);
    setMarket(view.market);
    applyKrVisibility();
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
    box.appendChild(kpiKrw("주문가능 원화", krwText(Math.max(0, cash - Number(sz.buffer_krw || 0))), "예수금 " + krwText(cash) + " − 버퍼 " + krwText(sz.buffer_krw)));
    box.appendChild(kpiKrw("슬롯 · 1회 매수금", (sl.used || 0) + " / " + (sl.total || 2),
      "눌림 1차 " + krwText(sz.entry_krw) + " · 돌파(80%) " + krwText(brkKrw), "up"));
    var sess = kr.session || {};
    box.appendChild(kpiKrw("한국장", sess.label || "–", (sess.kst || "") + " · 정수 1주"));
    $("krformula").textContent = "버퍼 max(총자산 15%, 100,000원) → 운용가능 ÷ 2슬롯 → 눌림 1차 50% + 물타기 50% / 돌파 1회 80%(물타기 금지 · 손절 -3%) → "
      + "주문 수량 = floor(배정금액 ÷ 현재가). +3.0% 수익 시 즉시 조기 트레일링(-2.0%) 가동.";
    if (document.activeElement !== $("krCalc")) $("krCalc").value = String(Math.round(equity));
    updateKrCalc();
    $("krsession").textContent = "한국장 09:00~15:20 KST · 신규 매수 09:05~15:10 · 15:10~15:18 선제 청산 · 일손실 -2.5% 및 코스피 급락 가드 적용";

    var pbox = $("krpositions");
    pbox.textContent = "";
    var plist = kr.positions || [];
    if (!plist.length){
      pbox.appendChild(el("div", "empty", "📡 보유 종목 없음 — " + (sl.free || 0) + "슬롯 타점 스캔 대기 중"));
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
      row("조기 트레일링", p.trailing ? ("가동 중 · 고점 " + krwText(p.trailing.high)) : "+3.0% 도달 시 즉시 가동(-2%)");
      card.appendChild(kv);
      pbox.appendChild(card);
    });

    var ubox = $("kruniverse");
    ubox.textContent = "";
    var klist = (kr.universe || []).slice().sort(function(a, b){ return signalProximity(b) - signalProximity(a); });
    klist.forEach(function(u){
      var isBrk = u.entry_mode === "breakout" || u.reason === "breakout";
      var cardCls = u.status === "ready" ? (isBrk ? "breakout" : "ready") : (u.held ? "held" : "");
      var card = el("div", "sym " + cardCls);
      card.addEventListener("click", function(){ card.classList.toggle("open"); });

      var head = el("div", "head");
      var left = el("div");
      var tickRow = el("div", "tick", u.symbol + " " + (u.name || ""));
      if (u.last_price !== null && u.last_price !== undefined){
        tickRow.appendChild(el("span", "mode-pill" + (isBrk ? " brk" : ""), isBrk ? "⚡돌파" : "눌림"));
      }
      left.appendChild(tickRow);
      head.appendChild(left);
      var right = el("div", null);
      right.appendChild(el("div", "px", (u.last_price == null ? "–" : krwText(u.last_price)) + " (" + pct(u.change_pct) + ")"));
      head.appendChild(right);
      card.appendChild(head);

      var pBar = el("div", "prox-bar");
      var pFill = el("i");
      pFill.style.width = signalProximity(u) + "%";
      pBar.appendChild(pFill);
      card.appendChild(pBar);

      var core = el("div", "core-line");
      var metrics = el("span");
      metrics.innerHTML = "낙폭 <b>" + pct(u.drawdown_pct) + "</b> · RSI <b>" + num(u.rsi2) + "</b>" + (u.rvol ? " · RVOL <b>" + u.rvol + "x</b>" : "");
      core.appendChild(metrics);
      var st = el("span", "state " + stateTone(u), (u.status === "ready" ? "● " : (u.held ? "◆ " : "○ ")) + (u.status_label || "시작 전"));
      core.appendChild(st);
      card.appendChild(core);

      var kv = el("div", "kv");
      function row2(k, v){ var d = el("div"); d.appendChild(el("span", null, k)); d.appendChild(el("b", null, v)); kv.appendChild(d); }
      row2("진입 임계", mag(u.threshold_pct));
      row2("SMA200", u.sma200 ? krwText(u.sma200) : "–");
      row2("슬롯 점수", num(u.score));
      row2("거래량(RVOL)", u.rvol ? u.rvol + "x" : "–");
      card.appendChild(kv);

      ubox.appendChild(card);
    });
    $("kruniverseFoot").textContent = kr.universe_note || "봇 미연결 · 시세 대기";
  }

  function updateKrCalc(){
    var v = Number($("krCalc").value || 0);
    var sz = sizingKrw(v);
    $("krCalcOut").textContent = v > 0
      ? "→ 눌림 1차 " + krwText(sz.entry) + " · 물타기 " + krwText(sz.add) + " · 돌파(80%) " + krwText(sz.breakout) + " · 슬롯 " + krwText(sz.slotCap)
      : "입금 확인 후 총자산이 잡히면 자동 계산됩니다.";
  }

  function renderQuickChips(currency){
    var isUsd = currency === "USD";
    var presets = isUsd
      ? [[100,"+$100"],[380,"+$380"],[500,"+$500"],[1000,"+$1,000"]]
      : [[100000,"+10만"],[500000,"+50만"],[1000000,"+100만"],[3000000,"+300만"]];
    var box = $("depQuickChips");
    box.textContent = "";
    presets.forEach(function(pair){
      var b = el("button", "qchip", pair[1]);
      b.type = "button";
      b.addEventListener("click", function(){
        var cur = Number($("depAmount").value || 0);
        $("depAmount").value = String(cur + pair[0]);
        renderDepPreview();
      });
      box.appendChild(b);
    });
    var clr = el("button", "qchip", "초기화");
    clr.type = "button";
    clr.addEventListener("click", function(){ $("depAmount").value = ""; renderDepPreview(); });
    box.appendChild(clr);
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
    renderQuickChips(currency);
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
      if (big) b.style.fontSize = "17px";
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
      line("현재 시드 → 확인 후 시드", usd(base) + " → " + usd(after), true);
      line("안전 버퍼 / 슬롯 한도", usd(sz.buffer) + " / " + usd(sz.slotCap));
      line("🛡️ 눌림 1차(50%) / 물타기(50%)", usd(sz.entry) + " / " + usd(sz.add));
      line("⚡ 돌파 1회(80% · 손절 -3%)", usd(sz.breakout));
    } else {
      var ksz = sizingKrw(after);
      line("현재 시드 → 확인 후 시드", krwText(base) + " → " + krwText(after), true);
      line("안전 버퍼 / 슬롯 한도", krwText(ksz.buffer) + " / " + krwText(ksz.slotCap));
      line("🛡️ 눌림 1차(50%) / 물타기(50%)", krwText(ksz.entry) + " / " + krwText(ksz.add));
      line("⚡ 돌파 1회(80% · 손절 -3%)", krwText(ksz.breakout));
      line("삼성전자(71,000원) 주문 주수", "눌림 " + Math.floor(ksz.entry / 71000) + "주 / 돌파 " + Math.floor(ksz.breakout / 71000) + "주");
    }
  }
  function submitDeposit(){
    var amount = Number(view.dep.amount || 0);
    if (!(amount > 0)) { toast("금액을 입력하거나 퀵 칩을 눌러 주세요", "bad"); return; }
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
    renderIndices(s);
    renderOrders(s); renderAlerts(s);
  }

  var WEEK_EN = {Sun:"일",Mon:"월",Tue:"화",Wed:"수",Thu:"목",Fri:"금",Sat:"토"};
  function zoneParts(tz){
    var f = new Intl.DateTimeFormat("en-US",{timeZone:tz,hour12:false,
      year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",weekday:"short"});
    var p = {};
    f.formatToParts(new Date()).forEach(function(it){ p[it.type] = it.value; });
    p.hour = String(Number(p.hour) % 24).padStart(2,"0");
    p.minute = String(p.minute || "00").padStart(2,"0");
    p.second = String(p.second || "00").padStart(2,"0");
    return p;
  }
  function krSessionState(k){
    var mins = Number(k.hour)*60 + Number(k.minute);
    var weekend = k.weekday === "Sat" || k.weekday === "Sun";
    if (weekend) return {text:"🇰🇷 국장 휴장", cls:"closed"};
    if (mins >= 7*60 && mins < 8*60) return {text:"🇰🇷 국장 시작전", cls:"closed"};
    if (mins >= 8*60 && mins < 9*60) return {text:"🇰🇷 국장 프리마켓", cls:"ext"};
    if (mins >= 9*60 && mins < 15*60+30) return {text:"🇰🇷 국장 장중", cls:"open"};
    if (mins >= 15*60+30 && mins < 20*60) return {text:"🇰🇷 국장 애프터마켓", cls:"ext"};
    return {text:"🇰🇷 국장 장마감", cls:"closed"};
  }
  function usSessionState(e){
    var mins = Number(e.hour)*60 + Number(e.minute);
    var weekend = e.weekday === "Sat" || e.weekday === "Sun";
    if (weekend) return {text:"🇺🇸 미장 휴장", cls:"closed"};
    if (mins >= 4*60 && mins < 9*60+30) return {text:"🇺🇸 미장 프리마켓", cls:"ext"};
    if (mins >= 9*60+30 && mins < 16*60) return {text:"🇺🇸 미장 장중", cls:"open"};
    if (mins >= 16*60 && mins < 20*60) return {text:"🇺🇸 미장 애프터마켓", cls:"ext"};
    if (mins >= 20*60) return {text:"🇺🇸 미장 장마감", cls:"closed"};
    return {text:"🇺🇸 미장 시작전", cls:"closed"};
  }
  function tickClocks(){
    var k = zoneParts("Asia/Seoul");
    var e = zoneParts("America/New_York");
    if ($("krClock")) $("krClock").textContent = k.hour + ":" + k.minute + ":" + k.second;
    if ($("usClock")) $("usClock").textContent = e.hour + ":" + e.minute + ":" + e.second;
    if ($("koDate")) $("koDate").textContent = Number(k.month) + "월 " + Number(k.day) + "일 (" + (WEEK_EN[k.weekday]||"") + ")";
    if ($("etDate")) $("etDate").textContent = Number(e.month) + "월 " + Number(e.day) + "일 (" + (WEEK_EN[e.weekday]||"") + ")";
    var ks = krSessionState(k);
    var us = usSessionState(e);
    if ($("krMarketBadge")) $("krMarketBadge").className = "mstatus " + ks.cls;
    if ($("krMarketText")) $("krMarketText").textContent = ks.text;
    if ($("usMarketBadge")) $("usMarketBadge").className = "mstatus " + us.cls;
    if ($("usMarketText")) $("usMarketText").textContent = us.text;
  }
  function detectDeviceMode(){
    var w = window.innerWidth || document.documentElement.clientWidth || 1024;
    var h = window.innerHeight || document.documentElement.clientHeight || 768;
    var coarse = window.matchMedia && window.matchMedia("(pointer: coarse)").matches;
    var uaMobile = /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || "");
    var isMobile = w <= 720 || (coarse && w <= 920) || (uaMobile && h > w);
    document.documentElement.setAttribute("data-device", isMobile ? "mobile" : "desktop");
    if ($("deviceBadge")) $("deviceBadge").textContent = isMobile ? "📱 스마트폰 9:16" : "💻 PC 와이드";
  }
  detectDeviceMode();
  window.addEventListener("resize", detectDeviceMode);

  tickClocks();
  setInterval(tickClocks, 1000);

  function renderIndices(s){
    var gm = (s.guards && s.guards.market) || {};
    var kr = s.kr || {};
    var krIdx = kr.index || {};
    var nqChg = gm.nq_change_pct !== null && gm.nq_change_pct !== undefined ? Number(gm.nq_change_pct) : null;
    var nqPx = gm.nq_price !== null && gm.nq_price !== undefined ? Number(gm.nq_price) : null;
    if ($("nasdaqMini")){
      if (nqChg !== null && isFinite(nqChg)){
        var tone = nqChg > 0 ? "down" : (nqChg < 0 ? "brk" : "flat");
        var arrow = nqChg > 0 ? "▲" : (nqChg < 0 ? "▼" : "—");
        var pxTxt = (nqPx !== null && isFinite(nqPx)) ? nqPx.toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2}) + " " : "";
        $("nasdaqMini").innerHTML = "나스닥 " + pxTxt + "<b style='color:" + (nqChg>0?"#ff526d":nqChg<0?"#4e8cff":"var(--muted)") + "'>" + arrow + " " + pct(nqChg, 2) + "</b>";
      } else {
        $("nasdaqMini").textContent = "나스닥 전일대비 –";
      }
    }
    var ksChg = krIdx.change_pct !== null && krIdx.change_pct !== undefined ? Number(krIdx.change_pct) : null;
    var ksPx = krIdx.price !== null && krIdx.price !== undefined ? Number(krIdx.price) : null;
    if ($("kospiMini")){
      if (ksChg !== null && isFinite(ksChg)){
        var kArrow = ksChg > 0 ? "▲" : (ksChg < 0 ? "▼" : "—");
        var kPxTxt = (ksPx !== null && isFinite(ksPx)) ? ksPx.toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2}) + " " : "";
        $("kospiMini").innerHTML = "코스피 " + kPxTxt + "<b style='color:" + (ksChg>0?"#ff526d":ksChg<0?"#4e8cff":"var(--muted)") + "'>" + kArrow + " " + pct(ksChg, 2) + "</b>";
      } else {
        $("kospiMini").textContent = "코스피 전일대비 –";
      }
    }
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
  $("btn-ks-reset").addEventListener("click", function(){
    if (!confirm("계좌 Kill Switch(Safe Halt)를 해제할까요? 해제하면 봇이 다시 신규 주문을 낼 수 있습니다.")) return;
    action({action: "halt-off"}, "계좌 Kill Switch를 해제했습니다.");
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

  function getStoredTheme(){
    try { return localStorage.getItem("alpha_theme") || "night"; } catch(e){ return "night"; }
  }
  function applyTheme(theme){
    var isDay = theme === "day";
    document.documentElement.setAttribute("data-theme", isDay ? "day" : "night");
    var metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) metaTheme.setAttribute("content", isDay ? "#FAF7F2" : "#050811");
    var icon = $("themeIcon");
    var text = $("themeText");
    if (icon) icon.textContent = isDay ? "☀️" : "🌙";
    if (text) text.textContent = isDay ? "Day" : "Night";
    try { localStorage.setItem("alpha_theme", isDay ? "day" : "night"); } catch(e){}
  }
  function toggleTheme(){
    var cur = document.documentElement.getAttribute("data-theme") || "night";
    applyTheme(cur === "day" ? "night" : "day");
  }
  if ($("themeToggleBtn")) $("themeToggleBtn").addEventListener("click", toggleTheme);
  applyTheme(getStoredTheme());

  load();
  setInterval(function(){ if (!document.hidden) load(); }, 10000);
})();
</script>
</body>
</html>
"""
