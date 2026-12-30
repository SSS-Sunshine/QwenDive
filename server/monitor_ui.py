"""Self-contained dark-mode Admin Monitor Dashboard HTML served at `GET /admin/monitor`.

Zero external JS/CSS CDN dependencies so it loads instantaneously inside restricted/intranet
environments and authenticates strictly via admin `Authorization: Bearer <QWENDIVE_TOKEN>`.
"""
from __future__ import annotations

MONITOR_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>QwenDive · 实时用户对话监控与痛点挖掘后台</title>
<style>
  :root {
    --bg: #0b0f19; --card: #111827; --card2: #161f32; --border: #1f2937;
    --text: #e5e7eb; --muted: #94a3b8; --accent: #38bdf8;
    --green: #34d399; --amber: #fbbf24; --red: #f87171; --purple: #a78bfa;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, "Microsoft YaHei UI", "PingFang SC", sans-serif; background: var(--bg); color: var(--text); font-size: 13px; }
  header { display: flex; align-items: center; justify-content: space-between; padding: 12px 20px; background: #0f172a; border-bottom: 1px solid var(--border); position: sticky; top: 0; z-index: 20; gap: 12px; flex-wrap: wrap; }
  .brand { font-size: 16px; font-weight: 700; color: var(--accent); display: flex; align-items: center; gap: 8px; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; font-weight: 600; background: #1e293b; color: var(--muted); }
  .badge.ok { background: rgba(52,211,153,.15); color: var(--green); }
  .badge.warn { background: rgba(251,191,36,.15); color: var(--amber); }
  .badge.danger { background: rgba(248,113,113,.18); color: var(--red); }
  .badge.info { background: rgba(56,189,248,.15); color: var(--accent); }
  .controls { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  select, input, button { background: #1e293b; color: var(--text); border: 1px solid #334155; border-radius: 8px; padding: 6px 10px; font-size: 12.5px; }
  button { cursor: pointer; font-weight: 600; }
  button:hover { background: #334155; }
  button.primary { background: #0284c7; border-color: #0284c7; color: #fff; }
  button.primary:hover { background: #0369a1; }
  button:disabled { opacity: .55; cursor: not-allowed; }
  main { max-width: 1480px; margin: 0 auto; padding: 16px 20px 40px; }
  .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 12px; margin-bottom: 16px; }
  .kpi { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; }
  .kpi .lbl { color: var(--muted); font-size: 12px; }
  .kpi .val { font-size: 24px; font-weight: 700; margin-top: 4px; }
  .kpi .sub { color: var(--muted); font-size: 11px; margin-top: 2px; }
  .grid2 { display: grid; grid-template-columns: 1fr 1.35fr; gap: 14px; margin-bottom: 16px; }
  @media (max-width: 980px) { .grid2 { grid-template-columns: 1fr; } }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px; }
  .card h3 { margin: 0 0 10px; font-size: 14px; display: flex; justify-content: space-between; align-items: center; }
  .bar-row { display: flex; align-items: center; gap: 8px; margin-bottom: 7px; }
  .bar-lbl { width: 150px; flex-shrink: 0; font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .bar-track { flex: 1; height: 10px; background: #1e293b; border-radius: 6px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 6px; background: linear-gradient(90deg, #f59e0b, #ef4444); }
  .bar-num { width: 34px; text-align: right; color: var(--muted); font-variant-numeric: tabular-nums; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); vertical-align: top; }
  th { color: var(--muted); font-weight: 600; position: sticky; top: 0; background: var(--card); }
  tr:hover td { background: rgba(56,189,248,.05); }
  tr.pain-hi td { background: rgba(248,113,113,.08); }
  .mono { font-family: Consolas, Menlo, monospace; font-size: 11.5px; }
  .scroll-box { max-height: 520px; overflow: auto; }
  .pill { display: inline-block; padding: 1px 6px; border-radius: 6px; font-size: 11px; margin: 1px 3px 1px 0; white-space: nowrap; }
  .pill-p0 { background: rgba(239,68,68,.22); color: #fca5a5; border: 1px solid rgba(239,68,68,.4); }
  .pill-p1 { background: rgba(245,158,11,.2); color: #fcd34d; border: 1px solid rgba(245,158,11,.35); }
  .pill-p2 { background: rgba(56,189,248,.16); color: #7dd3fc; border: 1px solid rgba(56,189,248,.3); }
  .report-box { background: #0f172a; border: 1px solid #334155; border-radius: 10px; padding: 14px 16px; white-space: pre-wrap; line-height: 1.62; max-height: 460px; overflow: auto; font-size: 13px; }
  #loginOverlay { position: fixed; inset: 0; background: rgba(6,10,18,.92); display: flex; align-items: center; justify-content: center; z-index: 50; }
  .login-card { width: 420px; max-width: 92vw; background: var(--card); border: 1px solid #334155; border-radius: 14px; padding: 24px; }
  .login-card h2 { margin: 0 0 8px; color: var(--accent); font-size: 18px; }
  .login-card p { margin: 0 0 14px; color: var(--muted); font-size: 12.5px; }
  .login-card input { width: 100%; margin-bottom: 12px; padding: 10px 12px; }
  .tabs { display: flex; gap: 6px; margin-bottom: 12px; }
  .tab { padding: 6px 12px; border-radius: 8px; background: #1e293b; color: var(--muted); cursor: pointer; font-weight: 600; }
  .tab.active { background: #0284c7; color: #fff; }
  .drawer { position: fixed; right: 0; top: 0; bottom: 0; width: 620px; max-width: 96vw; background: #0f172a; border-left: 1px solid #334155; z-index: 40; padding: 16px; display: none; flex-direction: column; box-shadow: -8px 0 30px rgba(0,0,0,.5); }
  .drawer.open { display: flex; }
</style>
</head>
<body>
<div id="loginOverlay">
  <div class="login-card">
    <h2>🛡️ QwenDive 后台监控与痛点挖掘</h2>
    <p>仅限管理员访问。请输入服务端 <code>QWENDIVE_TOKEN</code>（或 <code>QWENDIVE_ADMIN_TOKEN</code>），凭据仅保存在当前浏览器会话。</p>
    <input id="tokInput" type="password" placeholder="粘贴管理员密钥..." autocomplete="off" />
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
      <span id="loginErr" style="color:var(--red);font-size:12px;"></span>
      <button class="primary" id="loginBtn">验证进入</button>
    </div>
  </div>
</div>

<header>
  <div class="brand">
    <span>☁️ QwenDive 实时对话监控 & 痛点雷达</span>
    <span class="badge ok" id="liveBadge">连接中...</span>
  </div>
  <div class="controls">
    <select id="hoursSel">
      <option value="1">最近 1 小时</option>
      <option value="6">最近 6 小时</option>
      <option value="24" selected>最近 24 小时</option>
      <option value="168">最近 7 天</option>
    </select>
    <select id="userSel"><option value="">全部用户</option></select>
    <label style="display:flex;align-items:center;gap:4px;font-size:12px;color:var(--muted);">
      <input type="checkbox" id="painOnlyChk" /> 仅看痛点
    </label>
    <input id="qInput" placeholder="搜索对话/报错/窗口..." style="width:170px;" />
    <button id="refreshBtn">🔄 刷新</button>
    <label style="display:flex;align-items:center;gap:4px;font-size:12px;color:var(--muted);">
      <input type="checkbox" id="autoChk" checked /> 5s自动
    </label>
    <button class="primary" id="analyzeBtn">🧠 AI 一键挖掘痛点</button>
    <button id="logoutBtn" title="退出登录">退出</button>
  </div>
</header>

<main>
  <div class="kpis" id="kpiRow"></div>

  <div class="grid2">
    <div class="card">
      <h3><span>🔥 痛点分类排行（系统显得“笨”的地方）</span><span class="badge" id="painRateBadge">-</span></h3>
      <div id="painBars"><div style="color:var(--muted)">暂无痛点数据</div></div>
      <h3 style="margin-top:16px;"><span>👥 活跃用户概览</span></h3>
      <div class="scroll-box" style="max-height:200px;">
        <table>
          <thead><tr><th>用户</th><th>客户端版本</th><th>对话条数</th><th>执行步数</th><th>痛点</th><th>不满告警</th><th>最近活跃</th></tr></thead>
          <tbody id="userTbl"></tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <h3>
        <span>🧠 AI 痛点深度挖掘报告（P0/P1/P2 根因与修复建议）</span>
        <span class="badge info" id="repMeta">点击右上角生成</span>
      </h3>
      <div id="reportBox" class="report-box">暂无 AI 挖掘报告。点击右上角「🧠 AI 一键挖掘痛点」，系统将自动汇总当前时间窗口内的真实用户对话、自检失败与吐槽上下文，调用本地模型输出根因分析与代码修改优先级。</div>
    </div>
  </div>

  <div class="card">
    <div class="tabs">
      <div class="tab active" data-tab="stream">📜 实时对话与动作明细流</div>
      <div class="tab" data-tab="sessions">🧵 按会话回放（点击展开整段对话）</div>
    </div>

    <div id="tabStream" class="scroll-box">
      <table>
        <thead>
          <tr>
            <th style="width:108px;">时间</th>
            <th style="width:92px;">用户 / 会话</th>
            <th style="width:96px;">类型 / 路由</th>
            <th>用户转文字（ASR） / 前台窗口 / 模型回复与动作</th>
            <th style="width:110px;">耗时 / UIA</th>
            <th style="width:220px;">自动痛点标注</th>
          </tr>
        </thead>
        <tbody id="evTbl"></tbody>
      </table>
    </div>

    <div id="tabSessions" class="scroll-box" style="display:none;">
      <table>
        <thead>
          <tr><th>会话 ID</th><th>用户</th><th>版本</th><th>开始时间</th><th>时长</th><th>语音条数</th><th>执行步数</th><th>痛点数</th><th>最高风险</th><th>操作</th></tr>
        </thead>
        <tbody id="sessTbl"></tbody>
      </table>
    </div>
  </div>
</main>

<div class="drawer" id="sessDrawer">
  <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
    <strong id="drawerTitle" style="color:var(--accent);font-size:14px;">会话回放</strong>
    <button onclick="document.getElementById('sessDrawer').classList.remove('open')">✕ 关闭</button>
  </div>
  <div id="drawerBody" class="scroll-box" style="flex:1;max-height:none;"></div>
</div>

<script>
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

function esc(s) {
  return String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
}

function verBadge(v) {
  const s = String(v || "").trim();
  if (!s) return '<span class="badge" title="旧版客户端未上报版本号">legacy</span>';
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

async function refreshAll() {
  if (!TOKEN) return;
  const hours = document.getElementById("hoursSel").value;
  const user = document.getElementById("userSel").value;
  const painOnly = document.getElementById("painOnlyChk").checked ? "1" : "0";
  const q = encodeURIComponent(document.getElementById("qInput").value.trim());

  const [st, sum, evs, sess, reps] = await Promise.all([
    api("/api/admin/status"),
    api(`/api/admin/telemetry/summary?hours=${hours}`),
    api(`/api/admin/telemetry/events?hours=${hours}&user=${encodeURIComponent(user)}&pain_only=${painOnly}&q=${q}&limit=200`),
    api(`/api/admin/telemetry/sessions?hours=${hours}&limit=60`),
    api(`/api/admin/telemetry/reports?limit=5`)
  ]);

  document.getElementById("liveBadge").textContent = `在线 ${st.active_ws_sessions}/${st.max_concurrent_sessions} · VLM并发 ${st.vlm_inflight}/${st.max_inflight_vlm}`;
  const svText = sum.self_verify_pass_rate_pct == null ? "—" : (sum.self_verify_pass_rate_pct + "%");
  document.getElementById("kpiRow").innerHTML = `
    <div class="kpi"><div class="lbl">当前在线 / 席位</div><div class="val" style="color:var(--green)">${st.active_ws_sessions} / ${st.max_concurrent_sessions}</div><div class="sub">${esc(st.vlm_model || "")}</div></div>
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
      <div class="bar-track"><div class="bar-fill" style="width:${Math.round(100*b.count/maxC)}%"></div></div>
      <div class="bar-num">${b.count}</div>
    </div>
  `).join("") : '<div style="color:var(--muted)">该时间窗口暂无痛点告警 🎉</div>';

  // Populate user dropdown preserving selection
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
      + (e.screenshot_rel ? `<button style="padding:2px 8px;font-size:11px;" onclick="openMedia('${esc(e.screenshot_rel)}','img','${esc(e.time_str)} · ${esc(e.user_label)}')">📸 原图</button>` : "")
      + (e.audio_rel ? `<button style="padding:2px 8px;font-size:11px;" onclick="openMedia('${esc(e.audio_rel)}','audio','${esc(e.time_str)} · ${esc(e.user_label)}')">🔊 原声</button>` : "")
      + `</div>` : "";
    const lat = (e.llm_ms || e.exec_ms) ? `${Math.round(e.llm_ms||0)}+${Math.round(e.exec_ms||0)}ms` : (e.asr_ms ? `ASR ${Math.round(e.asr_ms)}ms` : "—");
    const uia = e.uia_count != null ? `<div style="color:var(--muted);font-size:11px;">uia=${e.uia_count} ${e.done===1?'✓done':(e.done===0?'…cont':'')}</div>` : "";
    return `
      <tr class="${hi}">
        <td class="mono">${esc(e.time_str)}</td>
        <td><strong>${esc(e.user_label)}</strong> <span style="margin-left:2px;">${verBadge(e.client_version)}</span><div class="mono" style="color:var(--muted);cursor:pointer;text-decoration:underline;" onclick="openSession('${esc(e.session_id)}')">${esc((e.session_id||"").slice(0,12))}</div></td>
        <td><span class="badge info">${esc(e.event_type)}</span>${e.track ? `<div class="mono" style="color:var(--amber);margin-top:2px;">${esc(e.track.toUpperCase())}${e.step?` #${e.turn_id}.${e.step}`:''}</div>`:""}</td>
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
      <td><button onclick="openSession('${esc(s.session_id)}')">回放</button></td>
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
        + (e.screenshot_rel ? `<button style="padding:2px 8px;font-size:11px;" onclick="openMedia('${esc(e.screenshot_rel)}','img','${esc(e.time_str)}')">📸 查看原图</button>` : "")
        + (e.audio_rel ? `<button style="padding:2px 8px;font-size:11px;" onclick="openMedia('${esc(e.audio_rel)}','audio','${esc(e.time_str)}')">🔊 播放原声</button>` : "")
        + `</div>` : ""}
    </div>
  `).join("");
  document.getElementById("sessDrawer").classList.add("open");
}

let _lastMediaBlobUrl = null;
async function openMedia(rel, kind, title) {
  let modal = document.getElementById("mediaModal");
  if (!modal) {
    modal = document.createElement("div");
    modal.id = "mediaModal";
    modal.style.cssText = "position:fixed;inset:0;background:rgba(2,6,23,.86);z-index:200;display:flex;align-items:center;justify-content:center;padding:20px;";
    modal.onclick = (ev) => { if (ev.target === modal) modal.style.display = "none"; };
    modal.innerHTML = `<div style="background:var(--panel);border:1px solid var(--border);border-radius:12px;max-width:92vw;max-height:90vh;padding:14px;display:flex;flex-direction:column;gap:10px;">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;">
        <span id="mediaTitle" style="font-weight:700;color:var(--accent);"></span>
        <button onclick="document.getElementById('mediaModal').style.display='none'">✕ 关闭</button>
      </div>
      <div id="mediaBody" style="overflow:auto;text-align:center;"></div>
    </div>`;
    document.body.appendChild(modal);
  }
  document.getElementById("mediaTitle").textContent = (kind === "img" ? "📸 原始截图 · " : "🔊 原始录音 · ") + title;
  document.getElementById("mediaBody").innerHTML = '<div style="color:var(--muted);padding:20px;">加载中…</div>';
  modal.style.display = "flex";
  try {
    const r = await fetch(`/api/admin/telemetry/media/${rel}`, { headers: { Authorization: "Bearer " + TOKEN } });
    if (!r.ok) throw new Error("HTTP " + r.status);
    const blob = await r.blob();
    if (_lastMediaBlobUrl) URL.revokeObjectURL(_lastMediaBlobUrl);
    _lastMediaBlobUrl = URL.createObjectURL(blob);
    if (kind === "img") {
      document.getElementById("mediaBody").innerHTML = `<img src="${_lastMediaBlobUrl}" style="max-width:86vw;max-height:78vh;border-radius:8px;border:1px solid var(--border);" />`;
    } else {
      document.getElementById("mediaBody").innerHTML = `<audio controls autoplay src="${_lastMediaBlobUrl}" style="width:420px;max-width:80vw;"></audio>`;
    }
  } catch (err) {
    document.getElementById("mediaBody").innerHTML = `<div style="color:var(--red);padding:16px;">加载失败：${esc(err.message)}</div>`;
  }
}

document.getElementById("loginBtn").onclick = async () => {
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
    document.getElementById("loginErr").textContent = "密钥无效，请核对 QWENDIVE_TOKEN";
  }
};
document.getElementById("tokInput").addEventListener("keydown", e => { if (e.key === "Enter") document.getElementById("loginBtn").click(); });
document.getElementById("logoutBtn").onclick = () => { sessionStorage.removeItem("qd_admin_token"); TOKEN = ""; document.getElementById("loginOverlay").style.display = "flex"; };
document.getElementById("refreshBtn").onclick = refreshAll;
["hoursSel", "userSel", "painOnlyChk"].forEach(id => document.getElementById(id).onchange = refreshAll);
document.getElementById("qInput").addEventListener("keydown", e => { if (e.key === "Enter") refreshAll(); });

document.getElementById("analyzeBtn").onclick = async () => {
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
      alert("分析失败：" + (res.error || "未知错误"));
    }
  } catch (e) {
    alert("分析请求异常：" + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "🧠 AI 一键挖掘痛点";
  }
};

document.querySelectorAll(".tab").forEach(t => {
  t.onclick = () => {
    document.querySelectorAll(".tab").forEach(x => x.classList.remove("active"));
    t.classList.add("active");
    const name = t.dataset.tab;
    document.getElementById("tabStream").style.display = name === "stream" ? "block" : "none";
    document.getElementById("tabSessions").style.display = name === "sessions" ? "block" : "none";
  };
});

function startPolling() {
  if (timer) clearInterval(timer);
  timer = setInterval(() => {
    if (TOKEN && document.getElementById("autoChk").checked) refreshAll().catch(() => {});
  }, 5000);
}

if (TOKEN) {
  document.getElementById("loginOverlay").style.display = "none";
  refreshAll().catch(() => {});
}
startPolling();
</script>
</body>
</html>
"""
