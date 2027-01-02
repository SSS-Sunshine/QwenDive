"""Admin Management, Key/Token/Model Consumption & Pain-Point Mining Dashboard HTML (`/admin`, `/admin/monitor`).

Security hardened:
  - Per-request cryptographic CSP nonce (`script-src 'nonce-__CSP_NONCE__'`), zero inline `onclick=` handlers.
  - Strict HTML escaping (`& < > " ' ` \\`) + event delegation via `data-*` attributes (immune to DOM XSS).
  - Zero external CDN dependencies (pure dark-mode HTML/CSS/JS, loads instantly behind self-signed HTTPS).
"""

MONITOR_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>QwenDive 管理控制台 · Key / Token / 模型消耗 & 监控</title>
<style>
  :root {
    --bg: #090d16; --panel: #111827; --panel2: #0d1424; --border: #1e293b;
    --text: #e2e8f0; --muted: #94a3b8; --accent: #38bdf8; --accent2: #818cf8;
    --green: #34d399; --amber: #fbbf24; --red: #f87171;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); font-size: 13px; }
  header {
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    padding: 12px 20px; background: rgba(17,24,39,.96); border-bottom: 1px solid var(--border);
    position: sticky; top: 0; z-index: 20;
  }
  .brand { display: flex; align-items: center; gap: 10px; font-weight: 700; font-size: 15px; }
  .dot { width: 10px; height: 10px; border-radius: 50%; background: var(--green); box-shadow: 0 0 10px var(--green); }
  .controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  input, select, button {
    background: var(--panel2); color: var(--text); border: 1px solid var(--border);
    border-radius: 8px; padding: 6px 10px; font-size: 12.5px; outline: none;
  }
  input:focus, select:focus { border-color: var(--accent); }
  button { cursor: pointer; font-weight: 600; transition: .15s; }
  button:hover { border-color: var(--accent); color: #fff; }
  button.primary { background: linear-gradient(135deg, #2563eb, #0284c7); border-color: transparent; color: #fff; }
  button.primary:hover { filter: brightness(1.1); }
  button.danger { background: rgba(248,113,113,.14); border-color: rgba(248,113,113,.45); color: #fecaca; }
  button.danger:hover { background: rgba(248,113,113,.25); }
  button.success { background: rgba(52,211,153,.14); border-color: rgba(52,211,153,.45); color: #a7f3d0; }
  button.sm { padding: 3px 8px; font-size: 11.5px; border-radius: 6px; }
  button:disabled { opacity: .5; cursor: not-allowed; }
  .nav-tabs {
    display: flex; gap: 6px; padding: 10px 20px 0; border-bottom: 1px solid var(--border);
    background: var(--panel2); flex-wrap: wrap;
  }
  .tab-btn {
    background: transparent; border: none; border-bottom: 2px solid transparent; border-radius: 6px 6px 0 0;
    padding: 8px 14px; color: var(--muted); font-weight: 600; font-size: 13px;
  }
  .tab-btn.active { color: var(--accent); border-bottom-color: var(--accent); background: rgba(56,189,248,.08); }
  .tab-pane { display: none; }
  .tab-pane.active { display: block; }
  main { padding: 16px 20px 44px; max-width: 1560px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }
  .kpi { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 14px 16px; }
  .kpi .lbl { color: var(--muted); font-size: 12px; }
  .kpi .val { font-size: 24px; font-weight: 700; margin-top: 6px; letter-spacing: -.3px; }
  .kpi .sub { color: var(--muted); font-size: 11.5px; margin-top: 4px; }
  .grid2 { display: grid; grid-template-columns: 1.15fr 1fr; gap: 14px; }
  @media (max-width: 1060px) { .grid2 { grid-template-columns: 1fr; } }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
  .card-h {
    display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
    padding: 11px 15px; border-bottom: 1px solid var(--border); font-weight: 600; font-size: 13.5px;
  }
  .card-b { padding: 12px 15px; }
  .tbl-wrap { overflow-x: auto; max-height: 540px; overflow-y: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 12.2px; }
  th, td { padding: 8px 10px; border-bottom: 1px solid rgba(30,41,59,.75); text-align: left; vertical-align: top; }
  th { color: var(--muted); font-weight: 600; position: sticky; top: 0; background: var(--panel); z-index: 2; white-space: nowrap; }
  tr:hover td { background: rgba(56,189,248,.05); }
  tr.pain-hi td { background: rgba(248,113,113,.08); }
  .badge { display: inline-block; padding: 2px 7px; border-radius: 99px; font-size: 11px; font-weight: 600; margin: 1px 2px 1px 0; white-space: nowrap; }
  .badge.ok { background: rgba(52,211,153,.15); color: var(--green); }
  .badge.warn { background: rgba(251,191,36,.16); color: var(--amber); }
  .badge.danger { background: rgba(248,113,113,.18); color: var(--red); }
  .badge.info { background: rgba(56,189,248,.16); color: var(--accent); }
  .badge.purple { background: rgba(129,140,248,.18); color: var(--accent2); }
  .badge.muted { background: rgba(148,163,184,.14); color: var(--muted); }
  .pill { display: inline-block; padding: 2px 6px; border-radius: 6px; font-size: 11px; margin: 1px 3px 1px 0; }
  .pill-p0 { background: rgba(248,113,113,.2); color: #fecaca; border: 1px solid rgba(248,113,113,.4); }
  .pill-p1 { background: rgba(251,191,36,.16); color: #fde68a; border: 1px solid rgba(251,191,36,.35); }
  .pill-p2 { background: rgba(56,189,248,.15); color: #bae6fd; border: 1px solid rgba(56,189,248,.35); }
  .mono { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 11.5px; }
  .bar-row { display: flex; align-items: center; gap: 10px; margin: 7px 0; }
  .bar-lbl { width: 175px; font-size: 12px; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .bar-track { flex: 1; height: 9px; background: #1e293b; border-radius: 99px; overflow: hidden; }
  .bar-fill { height: 100%; background: linear-gradient(90deg, var(--accent), var(--accent2)); border-radius: 99px; }
  .bar-fill.pain { background: linear-gradient(90deg, var(--amber), var(--red)); }
  .bar-num { width: 88px; text-align: right; font-weight: 600; color: var(--muted); font-size: 11.5px; }
  .mini-prog { width: 96px; height: 6px; background: #1e293b; border-radius: 99px; overflow: hidden; margin-top: 3px; }
  .mini-prog > div { height: 100%; background: linear-gradient(90deg, var(--green), var(--accent)); }
  .mini-prog.high > div { background: linear-gradient(90deg, var(--amber), var(--red)); }
  .chart-wrap { display: flex; align-items: flex-end; gap: 6px; height: 150px; padding: 14px 4px 4px; overflow-x: auto; }
  .chart-col { flex: 1; min-width: 34px; display: flex; flex-direction: column; align-items: center; gap: 4px; height: 100%; justify-content: flex-end; }
  .chart-val { font-size: 10px; color: var(--muted); white-space: nowrap; }
  .chart-bar-wrap { width: 100%; max-width: 28px; height: 98px; background: rgba(30,41,59,.6); border-radius: 5px 5px 2px 2px; display: flex; flex-direction: column; justify-content: flex-end; overflow: hidden; }
  .chart-bar-p { background: var(--accent); width: 100%; }
  .chart-bar-c { background: var(--accent2); width: 100%; }
  .chart-lbl { font-size: 10px; color: var(--muted); white-space: nowrap; }
  .form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; align-items: end; }
  .field label { display: block; font-size: 11.5px; color: var(--muted); margin-bottom: 4px; }
  .field input { width: 100%; }
  .created-banner {
    margin-top: 10px; padding: 10px 14px; border-radius: 10px;
    background: rgba(52,211,153,.12); border: 1px solid rgba(52,211,153,.4);
    display: none; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  }
  .report-box {
    white-space: pre-wrap; line-height: 1.65; font-size: 12.8px; color: #dbeafe;
    background: var(--panel2); border: 1px solid var(--border); border-radius: 10px;
    padding: 14px; max-height: 460px; overflow-y: auto;
  }
  .link-sid { color: var(--muted); cursor: pointer; text-decoration: underline; background: none; border: none; padding: 0; font: inherit; }
  .link-sid:hover { color: var(--accent); }
  .overlay {
    position: fixed; inset: 0; background: rgba(2,6,23,.9); backdrop-filter: blur(6px);
    display: flex; align-items: center; justify-content: center; z-index: 100;
  }
  .login-card {
    width: 390px; max-width: 92vw; background: var(--panel); border: 1px solid var(--border);
    border-radius: 14px; padding: 24px; box-shadow: 0 20px 60px rgba(0,0,0,.55);
  }
  .login-card h2 { margin: 0 0 6px; font-size: 17px; }
  .login-card p { margin: 0 0 14px; color: var(--muted); font-size: 12.5px; line-height: 1.5; }
  .login-card input { width: 100%; padding: 9px 11px; margin-bottom: 12px; }
  .drawer {
    position: fixed; top: 0; right: -640px; width: 620px; max-width: 95vw; height: 100vh;
    background: var(--panel); border-left: 1px solid var(--border); z-index: 50;
    transition: right .22s ease; display: flex; flex-direction: column;
  }
  .drawer.open { right: 0; }
  .drawer-h { padding: 13px 16px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; font-weight: 700; }
  .drawer-b { padding: 12px 16px; overflow-y: auto; flex: 1; }
  .modal-bg {
    position: fixed; inset: 0; background: rgba(2,6,23,.86); z-index: 200;
    display: none; align-items: center; justify-content: center; padding: 20px;
  }
  .modal-bg.open { display: flex; }
  .modal-box {
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    max-width: 92vw; max-height: 90vh; padding: 16px; display: flex; flex-direction: column; gap: 10px;
    min-width: 340px;
  }
  .toast {
    position: fixed; bottom: 20px; right: 20px; background: #0f172a; border: 1px solid var(--accent);
    color: #fff; padding: 9px 14px; border-radius: 10px; font-size: 12.5px; z-index: 300;
    box-shadow: 0 10px 30px rgba(0,0,0,.45); display: none;
  }
</style>
</head>
<body>

<div id="loginOverlay" class="overlay">
  <div class="login-card">
    <h2>🛡️ QwenDive 网关管理台</h2>
    <p>仅限管理员访问。请输入服务端 <code>QWENDIVE_ADMIN_TOKEN</code>（未单独设置时为 <code>QWENDIVE_TOKEN</code>），凭据仅存于当前标签页 <code>sessionStorage</code>。</p>
    <input id="tokInput" type="password" placeholder="输入管理员密钥..." autocomplete="off" />
    <div id="loginErr" style="color:var(--red);font-size:12px;margin-bottom:10px;"></div>
    <button id="loginBtn" class="primary" style="width:100%;padding:9px;">登录管理控制台</button>
  </div>
</div>

<header>
  <div class="brand">
    <span class="dot"></span>
    <span>QwenDive 网关控制台</span>
    <span id="liveBadge" class="badge info">未登录</span>
  </div>
  <div class="controls">
    <select id="hoursSel">
      <option value="1">最近 1 小时</option>
      <option value="6">最近 6 小时</option>
      <option value="24" selected>最近 24 小时</option>
      <option value="72">最近 3 天</option>
      <option value="168">最近 7 天</option>
      <option value="720">最近 30 天</option>
    </select>
    <button id="refreshBtn">🔄 刷新</button>
    <button id="logoutBtn" title="退出管理员登录">退出</button>
  </div>
</header>

<nav class="nav-tabs" id="navTabs">
  <button class="tab-btn active" data-tab="overview">📊 Token 与模型消耗</button>
  <button class="tab-btn" data-tab="keys">🔑 Key / 体验码管理</button>
  <button class="tab-btn" data-tab="events">💬 实时对话与痛点</button>
  <button class="tab-btn" data-tab="sessions">🧵 会话回放 & AI 诊断</button>
</nav>

<main>
  <!-- TAB 1: OVERVIEW & TOKEN / MODEL CONSUMPTION -->
  <section id="tab-overview" class="tab-pane active">
    <div style="display:flex;flex-direction:column;gap:16px;">
      <section class="kpis" id="usageKpiRow"></section>

      <section class="grid2">
        <div class="card">
          <div class="card-h">
            <span>🧠 模型消耗统计（Calls / Prompt / Completion / Total Tokens）</span>
            <span id="modelTotalBadge" class="badge purple">—</span>
          </div>
          <div class="tbl-wrap" style="max-height:300px;">
            <table>
              <thead>
                <tr>
                  <th>模型</th>
                  <th>状态 / 副本</th>
                  <th>调用次数</th>
                  <th>Prompt Tokens</th>
                  <th>Completion Tokens</th>
                  <th>Total Tokens</th>
                  <th>平均延迟</th>
                </tr>
              </thead>
              <tbody id="modelTbl"></tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-h">
            <span>📈 Token 消耗趋势</span>
            <span style="font-size:11px;color:var(--muted);">
              <span style="color:var(--accent);">■</span> Prompt &nbsp;
              <span style="color:var(--accent2);">■</span> Completion
            </span>
          </div>
          <div class="card-b">
            <div id="tokenChart" class="chart-wrap"></div>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-h">
          <span>👤 按 Key / 用户 Token 消耗排行</span>
          <span id="userUsageBadge" class="badge info">—</span>
        </div>
        <div class="tbl-wrap" style="max-height:360px;">
          <table>
            <thead>
              <tr>
                <th>用户 / Key 标签</th>
                <th>Key 标识</th>
                <th>调用数</th>
                <th>Prompt Tokens</th>
                <th>Completion Tokens</th>
                <th>Total Tokens</th>
                <th>使用模型</th>
                <th>平均延迟</th>
                <th>最后活跃</th>
              </tr>
            </thead>
            <tbody id="userUsageTbl"></tbody>
          </table>
        </div>
      </section>

      <section class="card">
        <div class="card-h">
          <span>⚡ 最近模型调用明细（Token 账本）</span>
          <span class="badge muted" title="精确值来自 vLLM stream usage，估算值来自提前截断或 SkyCUA">精确 / 估算标记</span>
        </div>
        <div class="tbl-wrap" style="max-height:320px;">
          <table>
            <thead>
              <tr>
                <th>时间</th>
                <th>用户</th>
                <th>模型</th>
                <th>通道</th>
                <th>Prompt</th>
                <th>Completion</th>
                <th>Total</th>
                <th>耗时</th>
                <th>状态</th>
              </tr>
            </thead>
            <tbody id="recentCallsTbl"></tbody>
          </table>
        </div>
      </section>
    </div>
  </section>

  <!-- TAB 2: KEY / INVITE MANAGEMENT -->
  <section id="tab-keys" class="tab-pane">
    <div style="display:flex;flex-direction:column;gap:16px;">
      <section class="card">
        <div class="card-h">
          <span>➕ 签发新 Key / 体验码</span>
          <span class="badge ok">即时生效 · 0600 安全落盘</span>
        </div>
        <div class="card-b">
          <div class="form-grid">
            <div class="field"><label>标签 / 用户名 *</label><input id="newLbl" placeholder="如 pub-11 或 Alice" /></div>
            <div class="field"><label>前缀</label><input id="newPrefix" value="qd-beta" /></div>
            <div class="field"><label>有效天数（0=永久）</label><input id="newDays" type="number" value="30" min="0" max="3650" /></div>
            <div class="field"><label>每日额度（0=无限）</label><input id="newQuota" type="number" value="500" min="0" max="100000" /></div>
            <div class="field"><label>RPM 限速（次/分）</label><input id="newRpm" type="number" value="30" min="0" max="600" /></div>
            <div class="field"><label>最大会话 / 并发路数</label><div style="display:flex;gap:6px;"><input id="newSess" type="number" value="4" min="1" max="16" title="最大会话" /><input id="newLanes" type="number" value="8" min="1" max="8" title="并发路数" /></div></div>
            <div class="field"><label>备注</label><input id="newNote" placeholder="可选备注" /></div>
            <div class="field"><button id="createKeyBtn" class="primary" style="width:100%;padding:7px 12px;">✨ 生成 Key</button></div>
          </div>
          <div id="createdBanner" class="created-banner">
            <div>
              <strong style="color:var(--green);">✅ 已创建新体验码：</strong>
              <span id="createdCodeText" class="mono" style="font-size:13px;color:#fff;"></span>
            </div>
            <button id="copyCreatedBtn" class="sm success">📋 复制完整 Key</button>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-h">
          <span>🔑 全部 Key / 体验码与配额消耗</span>
          <span id="keysCountBadge" class="badge info">0 个 Key</span>
        </div>
        <div class="tbl-wrap">
          <table>
            <thead>
              <tr>
                <th>标签 / User ID</th>
                <th>Key（脱敏）</th>
                <th>状态</th>
                <th>在线 / 并发</th>
                <th>今日配额</th>
                <th>当前 RPM</th>
                <th>窗口内 Token 消耗</th>
                <th>到期时间</th>
                <th>备注</th>
                <th>管理操作</th>
              </tr>
            </thead>
            <tbody id="keysTbl"></tbody>
          </table>
        </div>
      </section>
    </div>
  </section>

  <!-- TAB 3: LIVE EVENTS & PAIN MINING -->
  <section id="tab-events" class="tab-pane">
    <div style="display:flex;flex-direction:column;gap:16px;">
      <section class="kpis" id="kpiRow"></section>

      <section class="grid2">
        <div class="card">
          <div class="card-h"><span>🔥 痛点分类分布</span><span id="painRateBadge" class="badge warn">—</span></div>
          <div class="card-b" id="painBars"></div>
        </div>
        <div class="card">
          <div class="card-h"><span>👥 活跃用户 & 客户端版本</span><span class="badge info">按痛点/活跃排序</span></div>
          <div class="tbl-wrap" style="max-height:260px;">
            <table>
              <thead><tr><th>用户</th><th>客户端版本</th><th>对话</th><th>步数</th><th>痛点</th><th>不满</th><th>最近活跃</th></tr></thead>
              <tbody id="userTbl"></tbody>
            </table>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-h">
          <span>💬 实时对话与操作审计流</span>
          <div class="controls">
            <select id="userSel"><option value="">全部用户</option></select>
            <input id="qInput" placeholder="搜索关键词/吐槽..." style="width:165px;" />
            <label style="display:flex;align-items:center;gap:4px;font-size:12px;color:var(--muted);cursor:pointer;">
              <input id="painOnlyChk" type="checkbox" /> 仅看痛点
            </label>
          </div>
        </div>
        <div class="tbl-wrap">
          <table>
            <thead>
              <tr>
                <th style="width:92px;">时间</th>
                <th style="width:140px;">用户 / 客户端版本</th>
                <th style="width:96px;">类型 / 通道</th>
                <th>用户原话 / 模型动作 / 回复</th>
                <th style="width:105px;">耗时 / UIA</th>
                <th style="width:210px;">痛点标签</th>
              </tr>
            </thead>
            <tbody id="evTbl"></tbody>
          </table>
        </div>
      </section>
    </div>
  </section>

  <!-- TAB 4: SESSIONS & AI DIAGNOSIS -->
  <section id="tab-sessions" class="tab-pane">
    <div style="display:flex;flex-direction:column;gap:16px;">
      <section class="card">
        <div class="card-h">
          <span>🤖 AI 自动化痛点诊断报告</span>
          <div class="controls">
            <span id="repMeta" style="font-size:11.5px;color:var(--muted);">尚未生成</span>
            <button id="analyzeBtn" class="primary sm">⚡ AI 一键诊断痛点</button>
          </div>
        </div>
        <div class="card-b">
          <div id="reportBox" class="report-box">点击右上角「AI 一键诊断痛点」，服务端将自动聚类当前时间窗口内的真实用户原话与失败步骤，输出 P0/P1 痛点清单与工程修复建议。</div>
        </div>
      </section>

      <section class="card">
        <div class="card-h"><span>🧵 最近会话列表（点击回放完整上下文）</span></div>
        <div class="tbl-wrap" style="max-height:420px;">
          <table>
            <thead><tr><th>Session ID</th><th>用户</th><th>客户端版本</th><th>开始时间</th><th>时长</th><th>对话数</th><th>操作步数</th><th>痛点数</th><th>最高风险</th><th>操作</th></tr></thead>
            <tbody id="sessTbl"></tbody>
          </table>
        </div>
      </section>
    </div>
  </section>
</main>

<div id="sessDrawer" class="drawer">
  <div class="drawer-h">
    <span id="drawerTitle">会话回放</span>
    <button id="closeDrawerBtn" class="sm">✕ 关闭</button>
  </div>
  <div id="drawerBody" class="drawer-b"></div>
</div>

<div id="mediaModal" class="modal-bg">
  <div class="modal-box">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
      <span id="mediaTitle" style="font-weight:700;color:var(--accent);"></span>
      <button id="closeMediaBtn" class="sm">✕ 关闭</button>
    </div>
    <div id="mediaBody" style="overflow:auto;text-align:center;"></div>
  </div>
</div>

<div id="editKeyModal" class="modal-bg">
  <div class="modal-box" style="width:420px;">
    <div style="display:flex;justify-content:space-between;align-items:center;">
      <span id="editKeyTitle" style="font-weight:700;color:var(--accent);">编辑 Key 配额</span>
      <button id="closeEditKeyBtn" class="sm">✕</button>
    </div>
    <input id="editTarget" type="hidden" />
    <div class="field"><label>每日额度（0=无限）</label><input id="editQuota" type="number" min="0" max="100000" /></div>
    <div class="field"><label>RPM 限速（次/分，0=无限）</label><input id="editRpm" type="number" min="0" max="600" /></div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
      <div class="field"><label>最大会话数</label><input id="editSess" type="number" min="1" max="16" /></div>
      <div class="field"><label>最大并发路数</label><input id="editLanes" type="number" min="1" max="8" /></div>
    </div>
    <div class="field"><label>重新设定有效期（天，留空不改，0=永久）</label><input id="editDays" type="number" placeholder="留空不修改" min="0" max="3650" /></div>
    <div class="field"><label>备注</label><input id="editNote" /></div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:6px;">
      <button id="cancelEditKeyBtn">取消</button>
      <button id="saveEditKeyBtn" class="primary">💾 保存修改</button>
    </div>
  </div>
</div>

<div id="toast" class="toast"></div>

<script nonce="__CSP_NONCE__">
const PAIN_NAME = {
  anger_profanity: "🤬 强烈不满",
  local_shortcut_misfire: "⚡ 快捷误抢",
  step_spin_loop: "🌀 多步空转",
  exec_failure: "💥 执行失败",
  correction_reprompt: "🔁 纠错重来",
  self_verify_fail: "❌ 自检失败",
  false_ignore: "🔇 疑似误忽略",
  asr_suspect: "🎤 听错/残句",
  high_latency: "🐢 响应过慢"
};

let TOKEN = sessionStorage.getItem("qd_admin_token") || "";
let timer = null;
let _lastMediaBlobUrl = null;
let _keysCache = [];
let _lastCreatedCode = "";

function esc(s) {
  return String(s ?? "").replace(/[&<>"'`\\]/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;", "\\": "&#92;"
  }[c]));
}

function fmtNum(n) {
  const v = Number(n || 0);
  if (v >= 1_000_000) return (v / 1_000_000).toFixed(2) + "M";
  if (v >= 10_000) return (v / 1_000).toFixed(1) + "K";
  return v.toLocaleString("en-US");
}

function fmtExp(ts) {
  const v = Number(ts || 0);
  if (!v) return '<span class="badge muted">永久</span>';
  const d = new Date(v * 1000);
  const str = d.toISOString().slice(0, 10);
  return Date.now() >= v * 1000
    ? `<span class="badge danger">已过期 ${esc(str)}</span>`
    : `<span class="mono">${esc(str)}</span>`;
}

function showToast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.style.display = "block";
  clearTimeout(t._tid);
  t._tid = setTimeout(() => { t.style.display = "none"; }, 2600);
}

function verBadge(v) {
  const s = String(v || "").trim();
  if (!s) return '<span class="badge muted" title="旧版客户端未上报版本号">legacy</span>';
  const lbl = s.startsWith("v") ? s : ("v" + s);
  return `<span class="badge info">${esc(lbl)}</span>`;
}

async function api(path, opts = {}) {
  const headers = Object.assign({ "Authorization": "Bearer " + TOKEN }, opts.headers || {});
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  if (res.status === 401 || res.status === 403) {
    sessionStorage.removeItem("qd_admin_token");
    TOKEN = "";
    document.getElementById("loginOverlay").style.display = "flex";
    throw new Error("管理员鉴权失败，请重新输入密钥");
  }
  if (res.status === 429) {
    const j = await res.json().catch(() => ({}));
    throw new Error(j.error || "请求过于频繁，请稍后重试");
  }
  return await res.json();
}

function renderPills(tags, reason) {
  if (!tags || !tags.length) return '<span style="color:#475569">—</span>';
  const pills = tags.map(t => {
    const cls = (t === "anger_profanity" || t === "local_shortcut_misfire" || t === "exec_failure") ? "pill-p0"
      : (t === "step_spin_loop" || t === "correction_reprompt" || t === "self_verify_fail") ? "pill-p1" : "pill-p2";
    return `<span class="pill ${cls}">${esc(PAIN_NAME[t] || t)}</span>`;
  }).join("");
  return pills + (reason ? `<div style="color:var(--muted);font-size:11px;margin-top:2px;">${esc(reason)}</div>` : "");
}

function renderTokenChart(timeline) {
  const box = document.getElementById("tokenChart");
  if (!timeline || !timeline.length) {
    box.innerHTML = '<div style="color:var(--muted);margin:auto;">当前时间窗口暂无模型调用记录</div>';
    return;
  }
  const items = timeline.slice(-24);
  const maxT = Math.max(1, ...items.map(b => Number(b.total_tokens || 0)));
  box.innerHTML = items.map(b => {
    const tot = Number(b.total_tokens || 0);
    const pt = Number(b.prompt_tokens || 0);
    const ct = Number(b.completion_tokens || 0);
    const pH = Math.round(96 * pt / maxT);
    const cH = Math.max(tot > 0 && ct > 0 ? 2 : 0, Math.round(96 * ct / maxT));
    return `
      <div class="chart-col" title="${esc(b.label)} · ${b.calls}次 · Prompt ${fmtNum(pt)} / Completion ${fmtNum(ct)}">
        <div class="chart-val">${esc(fmtNum(tot))}</div>
        <div class="chart-bar-wrap">
          <div class="chart-bar-c" style="height:${cH}px;"></div>
          <div class="chart-bar-p" style="height:${pH}px;"></div>
        </div>
        <div class="chart-lbl">${esc(String(b.label || "").slice(-5))}</div>
      </div>
    `;
  }).join("");
}

function renderUsageAndKeys(st, usage, health) {
  const t = usage.totals || {};
  const keys = usage.keys || [];
  _keysCache = keys;
  const activeKeys = keys.filter(k => k.enabled && !k.expired).length;
  const errPct = t.calls ? ((100 * (t.error_calls || 0)) / t.calls).toFixed(1) : "0.0";
  const mHealth = (health && health.models_health) || {};
  const healthyCount = Object.values(mHealth).filter(Boolean).length;
  const totalModels = Object.keys(mHealth).length || (usage.models_live || []).length;

  document.getElementById("usageKpiRow").innerHTML = `
    <div class="kpi"><div class="lbl">窗口内总 Token 消耗</div><div class="val" style="color:var(--accent)">${esc(fmtNum(t.total_tokens))}</div><div class="sub">Prompt ${esc(fmtNum(t.prompt_tokens))} · Completion ${esc(fmtNum(t.completion_tokens))}</div></div>
    <div class="kpi"><div class="lbl">模型调用总次数</div><div class="val">${esc(fmtNum(t.calls))}</div><div class="sub">平均延迟 ${Math.round(t.avg_latency_ms || 0)}ms · 异常率 ${errPct}%</div></div>
    <div class="kpi"><div class="lbl">在线会话 / 席位</div><div class="val" style="color:var(--green)">${st.active_ws_sessions || 0} / ${st.max_concurrent_sessions || 0}</div><div class="sub">VLM 并发 ${st.vlm_inflight || 0} / ${st.max_inflight_vlm || 0}</div></div>
    <div class="kpi"><div class="lbl">有效 Key / 体验码</div><div class="val" style="color:var(--accent2)">${activeKeys} / ${keys.length}</div><div class="sub">今日全服调用 ${esc(fmtNum(keys.reduce((s, k) => s + Number(k.daily_used || 0), 0)))} 次</div></div>
    <div class="kpi"><div class="lbl">模型后端健康度</div><div class="val" style="color:${healthyCount === totalModels ? 'var(--green)' : 'var(--amber)'}">${healthyCount} / ${totalModels}</div><div class="sub">默认：${esc(st.vlm_model || "")}</div></div>
  `;

  const models = usage.models_live || [];
  document.getElementById("modelTotalBadge").textContent = `${models.length} 个模型`;
  document.getElementById("modelTbl").innerHTML = models.length ? models.map(m => {
    const ok = mHealth[m.model] !== false;
    const estBadge = m.estimated_calls > 0 ? `<span class="badge muted" title="其中 ${m.estimated_calls} 次为估算值">含估算</span>` : "";
    return `
      <tr>
        <td><strong>${esc(m.model)}</strong> ${m.is_default ? '<span class="badge info">默认</span>' : ""} ${estBadge}</td>
        <td><span class="badge ${ok ? 'ok' : 'danger'}">${ok ? '健康' : '离线'}</span> <span class="mono" style="color:var(--muted);">${m.backends}副本 · 并发${m.inflight}</span></td>
        <td class="mono">${esc(fmtNum(m.calls))}${m.error_calls ? ` <span style="color:var(--red)">(${m.error_calls}错)</span>` : ""}</td>
        <td class="mono">${esc(fmtNum(m.prompt_tokens))}</td>
        <td class="mono">${esc(fmtNum(m.completion_tokens))}</td>
        <td class="mono" style="font-weight:700;color:var(--accent);">${esc(fmtNum(m.total_tokens))}</td>
        <td class="mono">${Math.round(m.avg_latency_ms || 0)}ms</td>
      </tr>
    `;
  }).join("") : '<tr><td colspan="7" style="color:var(--muted)">暂无模型记录</td></tr>';

  renderTokenChart(usage.timeline || []);

  const byUser = usage.by_user || [];
  document.getElementById("userUsageBadge").textContent = `${byUser.length} 位活跃用户`;
  document.getElementById("userUsageTbl").innerHTML = byUser.length ? byUser.map(u => `
    <tr>
      <td><strong>${esc(u.user_label)}</strong><div class="mono" style="color:var(--muted);">${esc(u.user_id)}</div></td>
      <td class="mono">${esc(u.token_hash ? u.token_hash.slice(0, 12) : "—")}</td>
      <td class="mono">${esc(fmtNum(u.calls))}${u.error_calls ? ` <span style="color:var(--red)">(${u.error_calls}错)</span>` : ""}</td>
      <td class="mono">${esc(fmtNum(u.prompt_tokens))}</td>
      <td class="mono">${esc(fmtNum(u.completion_tokens))}</td>
      <td class="mono" style="font-weight:700;color:var(--accent);">${esc(fmtNum(u.total_tokens))}</td>
      <td>${(u.models_used || []).map(m => `<span class="badge purple">${esc(m)}</span>`).join("") || "—"}</td>
      <td class="mono">${Math.round(u.avg_latency_ms || 0)}ms</td>
      <td class="mono">${esc(u.last_seen)}</td>
    </tr>
  `).join("") : '<tr><td colspan="9" style="color:var(--muted)">当前时间窗口暂无 Token 消耗记录（新对话开始后将自动记账）</td></tr>';

  const recents = usage.recent_calls || [];
  document.getElementById("recentCallsTbl").innerHTML = recents.length ? recents.map(c => `
    <tr>
      <td class="mono">${esc(c.time_str)}</td>
      <td><strong>${esc(c.user_label)}</strong></td>
      <td class="mono">${esc(c.model)}</td>
      <td><span class="badge info">${esc(c.track || "vlm")}</span></td>
      <td class="mono">${esc(fmtNum(c.prompt_tokens))}</td>
      <td class="mono">${esc(fmtNum(c.completion_tokens))}</td>
      <td class="mono" style="font-weight:600;">${esc(fmtNum(c.total_tokens))}</td>
      <td class="mono">${Math.round(c.latency_ms || 0)}ms</td>
      <td>${c.ok ? '<span class="badge ok">OK</span>' : '<span class="badge danger">ERR</span>'}${c.estimated ? '<span class="badge muted">估</span>' : '<span class="badge info">实</span>'}</td>
    </tr>
  `).join("") : '<tr><td colspan="9" style="color:var(--muted)">暂无调用记录</td></tr>';

  document.getElementById("keysCountBadge").textContent = `${keys.length} 个 Key（${activeKeys} 个可用）`;
  document.getElementById("keysTbl").innerHTML = keys.length ? keys.map(k => {
    const statusBadge = !k.enabled
      ? '<span class="badge danger">已停用</span>'
      : (k.expired ? '<span class="badge warn">已过期</span>' : '<span class="badge ok">正常</span>');
    const qMax = Number(k.daily_quota || 0);
    const qUsed = Number(k.daily_used || 0);
    const qPct = qMax > 0 ? Math.min(100, Math.round(100 * qUsed / qMax)) : 0;
    const quotaHtml = qMax > 0
      ? `<div class="mono">${qUsed} / ${qMax}</div><div class="mini-prog ${qPct >= 85 ? 'high' : ''}"><div style="width:${qPct}%"></div></div>`
      : `<div class="mono">${qUsed} / ∞</div>`;
    return `
      <tr>
        <td><strong>${esc(k.label)}</strong><div class="mono" style="color:var(--muted);">${esc(k.user_id)}</div></td>
        <td class="mono">${esc(k.code)}</td>
        <td>${statusBadge}</td>
        <td class="mono">${k.active_sessions || 0}/${k.max_sessions} · ${k.max_lanes}路</td>
        <td>${quotaHtml}</td>
        <td class="mono">${k.rpm_used || 0} / ${k.rpm_limit || "∞"}</td>
        <td>
          <div class="mono" style="font-weight:700;color:var(--accent);">${esc(fmtNum(k.window_total_tokens))} tok</div>
          <div class="mono" style="color:var(--muted);font-size:11px;">${esc(fmtNum(k.window_calls))}次 (P:${esc(fmtNum(k.window_prompt_tokens))}/C:${esc(fmtNum(k.window_completion_tokens))})</div>
        </td>
        <td>${fmtExp(k.expires_at)}</td>
        <td style="color:var(--muted);max-width:140px;word-break:break-word;">${esc(k.note || "—")}</td>
        <td style="white-space:nowrap;">
          <button class="sm" data-action="edit-key" data-uid="${esc(k.user_id)}">⚙️ 配额</button>
          ${k.enabled
            ? `<button class="sm danger" data-action="toggle-key" data-uid="${esc(k.user_id)}" data-enable="0">停用</button>`
            : `<button class="sm success" data-action="toggle-key" data-uid="${esc(k.user_id)}" data-enable="1">启用</button>`}
        </td>
      </tr>
    `;
  }).join("") : '<tr><td colspan="10" style="color:var(--muted)">暂无体验码，请在上方新建</td></tr>';
}

async function refreshAll() {
  if (!TOKEN) return;
  const hours = document.getElementById("hoursSel").value;
  const user = document.getElementById("userSel").value;
  const painOnly = document.getElementById("painOnlyChk").checked ? "1" : "0";
  const q = encodeURIComponent(document.getElementById("qInput").value.trim());

  const [st, health, usage, sum, evs, sess, reps] = await Promise.all([
    api("/api/admin/status"),
    api("/api/health"),
    api(`/api/admin/usage?hours=${hours}`),
    api(`/api/admin/telemetry/summary?hours=${hours}`),
    api(`/api/admin/telemetry/events?hours=${hours}&user=${encodeURIComponent(user)}&pain_only=${painOnly}&q=${q}&limit=200`),
    api(`/api/admin/telemetry/sessions?hours=${hours}&limit=60`),
    api(`/api/admin/telemetry/reports?limit=5`)
  ]);

  document.getElementById("liveBadge").textContent =
    `在线 ${st.active_ws_sessions}/${st.max_concurrent_sessions} · VLM并发 ${st.vlm_inflight}/${st.max_inflight_vlm} · ${fmtNum((usage.totals || {}).total_tokens)} tok`;

  renderUsageAndKeys(st, usage, health);

  const svText = sum.self_verify_pass_rate_pct == null ? "—" : (sum.self_verify_pass_rate_pct + "%");
  document.getElementById("kpiRow").innerHTML = `
    <div class="kpi"><div class="lbl">窗口内对话条数</div><div class="val">${sum.utterances || 0}</div><div class="sub">${sum.unique_users || 0} 人 · ${sum.unique_sessions || 0} 会话</div></div>
    <div class="kpi"><div class="lbl">痛点触发 / 占比</div><div class="val" style="color:var(--amber)">${sum.pain_events || 0}</div><div class="sub">触发率 ${sum.pain_rate_pct || 0}%</div></div>
    <div class="kpi"><div class="lbl">🤬 强烈不满告警</div><div class="val" style="color:var(--red)">${sum.anger_events || 0}</div><div class="sub">骂人 / 明显吐槽</div></div>
    <div class="kpi"><div class="lbl">视觉自检通过率</div><div class="val" style="color:var(--accent)">${svText}</div><div class="sub">共核验 ${sum.self_verify_total || 0} 次 · 📸${sum.media_screenshots || 0} 🔊${sum.media_audios || 0}</div></div>
    <div class="kpi"><div class="lbl">平均 / P90 单步耗时</div><div class="val">${sum.avg_step_ms || 0}ms</div><div class="sub">P90: ${sum.p90_step_ms || 0}ms</div></div>
  `;

  document.getElementById("painRateBadge").textContent = `总痛点 ${sum.pain_events || 0}`;
  const brk = sum.pain_breakdown || [];
  const maxC = Math.max(1, ...brk.map(b => b.count));
  document.getElementById("painBars").innerHTML = brk.length ? brk.map(b => `
    <div class="bar-row">
      <div class="bar-lbl">${esc(b.label)}</div>
      <div class="bar-track"><div class="bar-fill pain" style="width:${Math.round(100*b.count/maxC)}%"></div></div>
      <div class="bar-num">${b.count}</div>
    </div>
  `).join("") : '<div style="color:var(--muted)">该时间窗口暂无痛点告警 🎉</div>';

  const curSel = document.getElementById("userSel").value;
  const users = sum.users || [];
  document.getElementById("userSel").innerHTML = '<option value="">全部用户</option>' +
    users.map(u => `<option value="${esc(u.user)}" ${u.user===curSel?"selected":""}>${esc(u.user)} (${u.utterances})</option>`).join("");

  document.getElementById("userTbl").innerHTML = users.map(u => `
    <tr>
      <td><strong>${esc(u.user)}</strong></td>
      <td>${verBadge(u.client_version)}</td>
      <td>${u.utterances}</td>
      <td>${u.turn_steps}</td>
      <td style="color:${u.pain_events?'var(--amber)':'var(--muted)'}">${u.pain_events}</td>
      <td style="color:${u.anger_events?'var(--red)':'var(--muted)'}">${u.anger_events}</td>
      <td class="mono">${esc(u.last_seen)}</td>
    </tr>
  `).join("") || '<tr><td colspan="7" style="color:var(--muted)">暂无数据</td></tr>';

  document.getElementById("evTbl").innerHTML = (evs.events || []).map(e => {
    const hi = (e.pain_score || 0) >= 80 ? "pain-hi" : "";
    const fg = e.foreground_title ? `<div style="color:var(--muted);font-size:11px;">🪟 ${esc(e.foreground_title)}</div>` : "";
    const rep = e.reply_text ? `<div style="color:#93c5fd;font-size:11.5px;margin-top:2px;">🤖 ${esc(e.reply_text)}</div>` : "";
    const acts = e.actions_json ? `<div class="mono" style="color:#a7f3d0;font-size:11px;margin-top:2px;">⚙️ ${esc(e.actions_json.slice(0,180))}</div>` : "";
    const sv = e.self_verify_msg ? `<div style="color:${e.self_verify_ok?'var(--green)':'var(--red)'};font-size:11.5px;margin-top:2px;">${e.self_verify_ok?'✅':'❌'} 自检: ${esc(e.self_verify_msg)}</div>` : "";
    const mediaBtns = (e.screenshot_rel || e.audio_rel) ? `<div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap;">`
      + (e.screenshot_rel ? `<button class="sm" data-action="open-media" data-rel="${esc(e.screenshot_rel)}" data-kind="img" data-title="${esc(e.time_str + ' · ' + e.user_label)}">📸 原图</button>` : "")
      + (e.audio_rel ? `<button class="sm" data-action="open-media" data-rel="${esc(e.audio_rel)}" data-kind="audio" data-title="${esc(e.time_str + ' · ' + e.user_label)}">🔊 原声</button>` : "")
      + `</div>` : "";
    const lat = (e.llm_ms || e.exec_ms) ? `${Math.round(e.llm_ms||0)}+${Math.round(e.exec_ms||0)}ms` : (e.asr_ms ? `ASR ${Math.round(e.asr_ms)}ms` : "—");
    const uia = e.uia_count != null ? `<div style="color:var(--muted);font-size:11px;">uia=${e.uia_count} ${e.done===1?'✓done':(e.done===0?'…cont':'')}</div>` : "";
    const mdl = e.model ? `<div class="mono" style="color:var(--accent2);font-size:10.5px;">${esc(e.model)}</div>` : "";
    return `
      <tr class="${hi}">
        <td class="mono">${esc(e.time_str)}</td>
        <td><strong>${esc(e.user_label)}</strong> <span style="margin-left:2px;">${verBadge(e.client_version)}</span><div><button class="link-sid mono" data-action="open-session" data-sid="${esc(e.session_id)}">${esc((e.session_id||"").slice(0,12))}</button></div></td>
        <td><span class="badge info">${esc(e.event_type)}</span>${e.track ? `<div class="mono" style="color:var(--amber);margin-top:2px;">${esc(e.track.toUpperCase())}${e.step?` #${e.turn_id}.${e.step}`:''}</div>`:""}${mdl}</td>
        <td><div style="font-weight:600;">${esc(e.asr_text || "—")}</div>${fg}${acts}${rep}${sv}${mediaBtns}</td>
        <td class="mono">${lat}${uia}</td>
        <td>${renderPills(e.pain_tags, e.pain_reason)}</td>
      </tr>
    `;
  }).join("") || '<tr><td colspan="6" style="color:var(--muted)">暂无符合条件的记录</td></tr>';

  document.getElementById("sessTbl").innerHTML = (sess.sessions || []).map(s => `
    <tr>
      <td class="mono">${esc(s.session_id)}</td>
      <td><strong>${esc(s.user_label)}</strong></td>
      <td>${verBadge(s.client_version)}</td>
      <td class="mono">${esc(s.start_str)}</td>
      <td class="mono">${s.duration_s}s</td>
      <td>${s.utterances}</td>
      <td>${s.turn_steps}</td>
      <td style="color:${s.pain_events?'var(--amber)':'var(--muted)'}">${s.pain_events}</td>
      <td>${s.max_pain_score >= 80 ? '<span class="badge danger">高危 ' + s.max_pain_score + '</span>' : (s.max_pain_score > 0 ? '<span class="badge warn">' + s.max_pain_score + '</span>' : '<span class="badge ok">正常</span>')}</td>
      <td><button class="sm" data-action="open-session" data-sid="${esc(s.session_id)}">回放</button></td>
    </tr>
  `).join("") || '<tr><td colspan="10" style="color:var(--muted)">暂无会话</td></tr>';

  if (reps.reports && reps.reports.length) {
    const r = reps.reports[0];
    document.getElementById("repMeta").textContent = `#${r.id} · ${r.created_str} · ${r.model_used}`;
    document.getElementById("reportBox").textContent = r.report_md;
  }
}

async function openSession(sid) {
  if (!sid) return;
  const d = await api(`/api/admin/telemetry/session/${encodeURIComponent(sid)}`);
  document.getElementById("drawerTitle").textContent = `🧵 会话回放: ${sid} (${(d.events||[]).length} 条)`;
  document.getElementById("drawerBody").innerHTML = (d.events || []).map(e => `
    <div style="border-bottom:1px solid var(--border);padding:8px 0;">
      <div style="display:flex;justify-content:space-between;font-size:11.5px;color:var(--muted);">
        <span class="mono">${esc(e.time_str)} · <b>${esc(e.event_type)}</b> ${esc((e.track||"").toUpperCase())} ${e.step?`#${e.turn_id}.${e.step}`:''}</span>
        <span>${renderPills(e.pain_tags, "")}</span>
      </div>
      ${e.asr_text ? `<div style="margin-top:3px;font-weight:600;">🗣️ ${esc(e.asr_text)}</div>` : ""}
      ${e.actions_json ? `<div class="mono" style="color:#a7f3d0;margin-top:2px;">⚙️ ${esc(e.actions_json.slice(0,260))}</div>` : ""}
      ${e.reply_text ? `<div style="color:#93c5fd;margin-top:2px;">🤖 ${esc(e.reply_text)}</div>` : ""}
      ${e.self_verify_msg ? `<div style="color:${e.self_verify_ok?'var(--green)':'var(--red)'};margin-top:2px;">${e.self_verify_ok?'✅':'❌'} ${esc(e.self_verify_msg)}</div>` : ""}
      ${e.pain_reason ? `<div style="color:var(--amber);font-size:11px;margin-top:2px;">⚠️ ${esc(e.pain_reason)}</div>` : ""}
      ${(e.screenshot_rel || e.audio_rel) ? `<div style="margin-top:4px;display:flex;gap:6px;">`
        + (e.screenshot_rel ? `<button class="sm" data-action="open-media" data-rel="${esc(e.screenshot_rel)}" data-kind="img" data-title="${esc(e.time_str)}">📸 查看原图</button>` : "")
        + (e.audio_rel ? `<button class="sm" data-action="open-media" data-rel="${esc(e.audio_rel)}" data-kind="audio" data-title="${esc(e.time_str)}">🔊 播放原声</button>` : "")
        + `</div>` : ""}
    </div>
  `).join("");
  document.getElementById("sessDrawer").classList.add("open");
}

async function openMedia(rel, kind, title) {
  const modal = document.getElementById("mediaModal");
  document.getElementById("mediaTitle").textContent = (kind === "img" ? "📸 原始截图 · " : "🔊 原始录音 · ") + title;
  const body = document.getElementById("mediaBody");
  body.textContent = "加载中…";
  modal.classList.add("open");
  try {
    const safeRel = String(rel || "").split("/").map(encodeURIComponent).join("/");
    const r = await fetch(`/api/admin/telemetry/media/${safeRel}`, { headers: { Authorization: "Bearer " + TOKEN } });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const blob = await r.blob();
    if (_lastMediaBlobUrl) URL.revokeObjectURL(_lastMediaBlobUrl);
    _lastMediaBlobUrl = URL.createObjectURL(blob);
    body.innerHTML = "";
    if (kind === "img") {
      const img = document.createElement("img");
      img.src = _lastMediaBlobUrl;
      img.style.cssText = "max-width:86vw;max-height:78vh;border-radius:8px;border:1px solid var(--border);";
      body.appendChild(img);
    } else {
      const aud = document.createElement("audio");
      aud.controls = true;
      aud.autoplay = true;
      aud.src = _lastMediaBlobUrl;
      aud.style.cssText = "width:420px;max-width:80vw;";
      body.appendChild(aud);
    }
  } catch (err) {
    body.innerHTML = `<div style="color:var(--red);padding:16px;">加载失败：${esc(err.message)}</div>`;
  }
}

function openEditKeyModal(uid) {
  const k = _keysCache.find(x => x.user_id === uid);
  if (!k) return;
  document.getElementById("editKeyTitle").textContent = `⚙️ 调整 Key 配额 · ${k.label}`;
  document.getElementById("editTarget").value = k.user_id;
  document.getElementById("editQuota").value = k.daily_quota;
  document.getElementById("editRpm").value = k.rpm_limit;
  document.getElementById("editSess").value = k.max_sessions;
  document.getElementById("editLanes").value = k.max_lanes;
  document.getElementById("editDays").value = "";
  document.getElementById("editNote").value = k.note || "";
  document.getElementById("editKeyModal").classList.add("open");
}

// Single safe event-delegation listener (ZERO inline onclick attributes!)
document.addEventListener("click", async (ev) => {
  const btn = ev.target.closest("[data-action], [data-tab]");
  if (!btn) return;
  const tab = btn.getAttribute("data-tab");
  if (tab) {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".tab-pane").forEach(p => p.classList.toggle("active", p.id === "tab-" + tab));
    return;
  }
  const act = btn.getAttribute("data-action");
  if (act === "open-session") {
    openSession(btn.getAttribute("data-sid") || "");
  } else if (act === "open-media") {
    openMedia(btn.getAttribute("data-rel") || "", btn.getAttribute("data-kind") || "img", btn.getAttribute("data-title") || "");
  } else if (act === "edit-key") {
    openEditKeyModal(btn.getAttribute("data-uid") || "");
  } else if (act === "toggle-key") {
    const uid = btn.getAttribute("data-uid") || "";
    const en = btn.getAttribute("data-enable") === "1";
    try {
      const res = await api("/api/admin/invites/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: uid, enabled: en })
      });
      if (res.ok) {
        showToast(en ? `已启用 ${uid}` : `已停用 ${uid}`);
        refreshAll();
      } else {
        showToast("操作失败：" + (res.error || ""));
      }
    } catch (e) { showToast(e.message); }
  }
});

document.getElementById("createKeyBtn").addEventListener("click", async () => {
  const label = document.getElementById("newLbl").value.trim();
  if (!label) { showToast("请先填写标签 / 用户名"); return; }
  const btn = document.getElementById("createKeyBtn");
  btn.disabled = true;
  try {
    const res = await api("/api/admin/invites", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        label,
        prefix: document.getElementById("newPrefix").value.trim() || "qd-beta",
        days: Number(document.getElementById("newDays").value || 0),
        daily_quota: Number(document.getElementById("newQuota").value || 0),
        rpm_limit: Number(document.getElementById("newRpm").value || 0),
        max_sessions: Number(document.getElementById("newSess").value || 4),
        max_lanes: Number(document.getElementById("newLanes").value || 8),
        note: document.getElementById("newNote").value.trim()
      })
    });
    if (res.ok && res.invite) {
      _lastCreatedCode = res.invite.code || "";
      document.getElementById("createdCodeText").textContent = _lastCreatedCode;
      document.getElementById("createdBanner").style.display = "flex";
      document.getElementById("newLbl").value = "";
      document.getElementById("newNote").value = "";
      showToast(`已签发新 Key（${res.invite.label}）`);
      refreshAll();
    } else {
      showToast("创建失败：" + (res.error || "未知错误"));
    }
  } catch (e) {
    showToast("创建失败：" + e.message);
  } finally {
    btn.disabled = false;
  }
});

document.getElementById("copyCreatedBtn").addEventListener("click", async () => {
  if (!_lastCreatedCode) return;
  try {
    await navigator.clipboard.writeText(_lastCreatedCode);
    showToast("已复制到剪贴板");
  } catch (_) {
    showToast("请手动选中复制");
  }
});

document.getElementById("saveEditKeyBtn").addEventListener("click", async () => {
  const payload = {
    target: document.getElementById("editTarget").value,
    daily_quota: Number(document.getElementById("editQuota").value || 0),
    rpm_limit: Number(document.getElementById("editRpm").value || 0),
    max_sessions: Number(document.getElementById("editSess").value || 4),
    max_lanes: Number(document.getElementById("editLanes").value || 8),
    note: document.getElementById("editNote").value.trim()
  };
  const daysRaw = document.getElementById("editDays").value.trim();
  if (daysRaw !== "") payload.days = Number(daysRaw);
  try {
    const res = await api("/api/admin/invites/update", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    if (res.ok) {
      document.getElementById("editKeyModal").classList.remove("open");
      showToast("Key 配额已更新");
      refreshAll();
    } else {
      showToast("保存失败：" + (res.error || ""));
    }
  } catch (e) { showToast(e.message); }
});

document.getElementById("closeDrawerBtn").addEventListener("click", () => document.getElementById("sessDrawer").classList.remove("open"));
document.getElementById("closeMediaBtn").addEventListener("click", () => document.getElementById("mediaModal").classList.remove("open"));
document.getElementById("mediaModal").addEventListener("click", (ev) => { if (ev.target.id === "mediaModal") ev.currentTarget.classList.remove("open"); });
document.getElementById("closeEditKeyBtn").addEventListener("click", () => document.getElementById("editKeyModal").classList.remove("open"));
document.getElementById("cancelEditKeyBtn").addEventListener("click", () => document.getElementById("editKeyModal").classList.remove("open"));

document.getElementById("loginBtn").addEventListener("click", async () => {
  const v = document.getElementById("tokInput").value.trim();
  if (!v) return;
  TOKEN = v;
  try {
    await api("/api/admin/status");
    sessionStorage.setItem("qd_admin_token", v);
    document.getElementById("loginOverlay").style.display = "none";
    document.getElementById("loginErr").textContent = "";
    refreshAll();
  } catch (e) {
    document.getElementById("loginErr").textContent = e.message || "密钥无效，请核对管理员密钥";
  }
});
document.getElementById("tokInput").addEventListener("keydown", e => { if (e.key === "Enter") document.getElementById("loginBtn").click(); });
document.getElementById("logoutBtn").addEventListener("click", () => {
  sessionStorage.removeItem("qd_admin_token");
  TOKEN = "";
  document.getElementById("loginOverlay").style.display = "flex";
});
document.getElementById("refreshBtn").addEventListener("click", refreshAll);
["hoursSel", "userSel", "painOnlyChk"].forEach(id => document.getElementById(id).addEventListener("change", refreshAll));
document.getElementById("qInput").addEventListener("keydown", e => { if (e.key === "Enter") refreshAll(); });

document.getElementById("analyzeBtn").addEventListener("click", async () => {
  const btn = document.getElementById("analyzeBtn");
  btn.disabled = true;
  btn.textContent = "⏳ AI 正在分析真实对话...";
  try {
    const hours = Number(document.getElementById("hoursSel").value || 24);
    const res = await api("/api/admin/telemetry/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ hours })
    });
    if (res.ok && res.report) {
      document.getElementById("repMeta").textContent = `#${res.report.id} · ${res.report.created_str} · ${res.report.model_used}`;
      document.getElementById("reportBox").textContent = res.report.report_md;
    } else {
      document.getElementById("reportBox").textContent = "分析失败：" + (res.error || "未知错误");
    }
  } catch (e) {
    document.getElementById("reportBox").textContent = "请求异常：" + e.message;
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ AI 一键诊断痛点";
  }
});

if (TOKEN) {
  document.getElementById("loginOverlay").style.display = "none";
  refreshAll().catch(() => {});
}
timer = setInterval(() => { if (TOKEN) refreshAll().catch(() => {}); }, 8000);
</script>
</body>
</html>
"""
