"use strict";
const root = TTD.root;
const $ = (s) => root.querySelector(s);
const byId = (id) => root.querySelector("#" + id);
let DATA = null;
let pendingDelete = "";
let pendingSiteDelete = "";
let pendingRssDelete = "";
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

async function call(action, payload) {
  const btns = root.querySelectorAll("button");
  btns.forEach((b) => (b.disabled = true));
  try {
    return await TTD.call(action, payload || {});
  } finally {
    btns.forEach((b) => (b.disabled = false));
  }
}
function notice(text) {
  const el = $("#notice");
  el.textContent = text;
  el.hidden = !text;
}
function fmtTime(ts) {
  if (!ts) return "还没检查过";
  return new Date(ts * 1000).toLocaleString("zh-CN", {hour12: false});
}
const posterFixing = new Set();
function posterHtml(url, title, cls, subId) {
  const first = esc(String(title || "番").trim().slice(0, 1) || "番");
  return url
    ? `<img class="${cls}" src="${esc(url)}" alt="" loading="lazy" data-poster-fix="${esc(subId || "")}" data-poster-cls="${cls}" data-poster-first="${first}">`
    : `<div class="${cls} zf-poster-empty">${first}</div>`;
}
root.addEventListener("error", async (ev) => {
  const img = ev.target;
  if (!img || img.tagName !== "IMG" || !img.dataset || img.dataset.posterFix === undefined) return;
  const cls = img.dataset.posterCls || "zf-poster";
  const first = img.dataset.posterFirst || "番";
  const subId = img.dataset.posterFix;
  img.outerHTML = `<div class="${cls} zf-poster-empty">${first}</div>`;
  if (!subId || posterFixing.has(subId)) return;
  posterFixing.add(subId);
  try {
    const d = await TTD.call("poster_fix", {id: subId});
    if (d && d.subscriptions) render(d);
  } catch (e) { /* 修图失败保留占位，后端 6 小时后重试 */ }
}, true);
function storageText(s) {
  const st = s.storage_resolved || {};
  const label = {115: "115", guangya: "光鸭", 123: "123"}[st.provider] || st.provider || "115";
  const where = st.folder_path || "TTD 默认目录";
  return `存放：${label} · ${where}${st.scope === "sub" ? "（单独设置）" : "（全局默认）"}`;
}
function badgeClass(s, p) {
  if (s.archived) return "zf-badge-archived";
  if (s.finished) return "zf-badge-ok";
  if (!s.enabled) return "zf-badge-paused";
  if (p.gaps && p.gaps.length) return "zf-badge-gap";
  return "";
}
function render(data) {
  DATA = data;
  const st = data.stats || {};
  $("#summary").textContent =
    `共 ${st.total || 0} 部 · 追更中 ${st.active || 0} 部` +
    (st.gaps ? ` · 缺 ${st.gaps} 集` : "");
  const pipe = $("#pipeline");
  if (pipe) {
    const bits = [];
    bits.push(st.searching ? `查找：${st.searching} 部正在查` : "查找：空闲");
    bits.push(st.transfer_queued
      ? `转存：还剩 ${st.transfer_queued} 集，${st.transfer_eta || ""}`
      : "转存：没有排队的");
    pipe.textContent = bits.join(" · ") + "（两件事同时进行，互不等待）";
  }
  const cards = $("#cards");
  const filter = DATA._subFilter || "all";
  const kw = (DATA._subKw || "").trim();
  const now = Date.now() / 1000;
  const visible = (data.subscriptions || []).filter((s) => {
    if (kw && !s.title.includes(kw)) return false;
    if (filter === "archived") return !!s.archived;
    if (s.archived) return false;
    if (filter === "active") return s.enabled && !s.finished;
    if (filter === "gaps") return (s.progress || {}).gaps && s.progress.gaps.length;
    if (filter === "finished") return !!s.finished;
    if (filter === "paused") return !s.enabled && !s.finished;
    if (filter === "stale") return s.enabled && !s.finished && s.last_check && now - s.last_check > 7 * 86400;
    return true;
  });
  const bar = $("#filter-bar");
  if (bar) {
    const searching = !!DATA._searchOpen || !!kw;
    bar.innerHTML = [["all", "全部"], ["gaps", "缺集"],
      ["finished", "已完结"], ["paused", "已暂停"], ["archived", "已归档"]]
      .map(([k, label]) => `<button class="zf-btn ${filter === k ? "zf-primary" : ""}" data-filter="${k}">${label}</button>`).join("")
      + (searching
        ? `<input id="sub-search" placeholder="搜我追的番" value="${esc(kw)}"><button class="zf-btn zf-search-toggle" id="sub-search-close" aria-label="关闭搜索">✕</button>`
        : `<button class="zf-btn zf-search-toggle" id="sub-search-open" aria-label="搜索我追的番">🔍</button>`);
    bar.querySelectorAll("button[data-filter]").forEach((b) => {
      b.onclick = () => { DATA._subFilter = b.dataset.filter; DATA._batch = {}; DATA._cardLimit = 24; render(DATA); };
    });
    const open = bar.querySelector("#sub-search-open");
    if (open) open.onclick = () => { DATA._searchOpen = true; render(DATA); const n = $("#sub-search"); if (n) n.focus(); };
    const close = bar.querySelector("#sub-search-close");
    if (close) close.onclick = () => { DATA._searchOpen = false; DATA._subKw = ""; render(DATA); };
    const si = bar.querySelector("#sub-search");
    if (si) {
      si.oninput = () => { DATA._subKw = si.value; const pos = si.selectionStart; render(DATA);
        const n = $("#sub-search"); n.focus(); n.setSelectionRange(pos, pos); };
      si.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); DATA._subKw = si.value.trim(); render(DATA); }
      });
    }
  }
  const batch = DATA._batch || {};
  const batchBar = $("#batch-bar");
  if (batchBar) {
    if (filter === "finished" && visible.length) {
      const n = Object.keys(batch).filter((k) => batch[k]).length;
      batchBar.innerHTML = `<span class="zf-hint">勾选已完结的番可以批量取消订阅（网盘文件保留）</span>
        <button class="zf-btn" id="batch-all">全选</button>
        <button class="zf-btn" id="batch-go" ${n ? "" : "disabled"}>批量取消（${n}）</button>`;
      batchBar.querySelector("#batch-all").onclick = () => {
        DATA._batch = {}; visible.forEach((s) => (DATA._batch[s.id] = true)); render(DATA); };
      batchBar.querySelector("#batch-go").onclick = async () => {
        const ids = Object.keys(batch).filter((k) => batch[k]);
        if (DATA._batchConfirm !== ids.join(",")) {
          DATA._batchConfirm = ids.join(",");
          notice(`再点一次「批量取消」确认取消这 ${ids.length} 部，网盘里的文件不会删。`);
          return;
        }
        DATA._batchConfirm = ""; DATA._batch = {};
        try {
          let d = DATA;
          for (const id of ids) d = await call("delete_sub", {id});
          render(d); notice(`已批量取消 ${ids.length} 部，网盘文件没动`);
        } catch (e) { notice("批量取消失败：" + (e.message || e)); }
      };
    } else batchBar.innerHTML = "";
  }
  if (!data.subscriptions || !data.subscriptions.length) {
    cards.innerHTML = `<div class="zf-empty">还没有追的番。<br>点下面大按钮，输入番名搜一下，点中就能追。<br><button class="zf-btn zf-primary zf-big" id="empty-add">＋ 添加订阅</button></div>`;
    const ea = cards.querySelector("#empty-add"); if (ea) ea.onclick = openAdd;
  } else if (!visible.length) {
    cards.innerHTML = `<div class="zf-empty">这个分类里还没有番。</div>`;
  } else {
    const checking = DATA._checking || {};
    const pageSize = 24;  // 很多追番也不卡：先显示24张，点加载更多
    const shown = visible.slice(0, DATA._cardLimit || pageSize);
    cards.innerHTML = shown.map((s) => {
      const p = s.progress || {};
      const owned = (p.owned || []).length;
      const transferring = (p.transferring || []).length;
      const pct = p.total ? Math.min(100, Math.round(((owned + transferring) / p.total) * 100)) : 0;
      const isChecking = !!(checking[s.id] || s.checking);
      const step = s.check_step || (checking[s.id] ? "排队中，马上开始…" : "");
      return `<article class="zf-card" data-card="${s.id}">
        ${filter === "finished" ? `<input type="checkbox" class="zf-card-check" data-batch="${s.id}" ${batch[s.id] ? "checked" : ""} aria-label="勾选批量取消">` : ""}
        <button type="button" class="zf-card-poster" data-poster="${s.id}" title="点开看这部的情况">
          ${posterHtml(s.poster, s.title, "zf-poster", s.id)}
          <span class="zf-badge ${badgeClass(s, p)}">${esc(isChecking ? "检查中" : s.status)}</span>
        </button>
        <div class="zf-card-body" data-detail="${s.id}" title="点开看这部的情况">
          <h3>${esc(s.title)}${s.year ? ` <span class="zf-year">${esc(s.year)}</span>` : ""}</h3>
          <div class="zf-line zf-card-line">${esc(s.card_line || "")}</div>
          ${p.total ? `<div class="zf-progress"><i style="width:${pct}%"></i></div>` : ""}
          <div class="zf-line zf-pipe-line">${isChecking ? '<span class="zf-spin"></span>' : ""}${esc(s.search_line || ("查找：" + (step || "空闲")))}</div>
          <div class="zf-line zf-pipe-line">${esc(s.transfer_line || "转存：没有要转的")}</div>
          ${s.cooldown_text && !isChecking ? `<div class="zf-line">${esc(s.cooldown_text)}</div>` : ""}
          ${s.inventory_note ? `<div class="zf-line">${esc(s.inventory_note)}</div>` : ""}
          ${s.user_error ? `<div class="zf-error">${esc(s.user_error)}</div>` : ""}
          <div class="zf-card-btns">
            <button class="zf-btn ${isChecking ? "" : "zf-primary"}" data-act="check" data-id="${s.id}" ${isChecking ? "disabled" : ""}>${isChecking ? "检查中…" : "立即检查"}</button>
            <button class="zf-btn" data-act="edit" data-id="${s.id}">编辑</button>
            <button class="zf-btn" data-menu="${s.id}" aria-label="更多操作">···</button>
          </div>
        </div>
      </article>`;
    }).join("");
  }
  const moreEl = $("#cards-more");
  if (moreEl) {
    const limit = DATA._cardLimit || 24;
    moreEl.innerHTML = visible.length > limit
      ? `<div class="zf-row" style="justify-content:center"><button class="zf-btn zf-big" id="cards-more-btn">加载更多（还有 ${visible.length - limit} 部）</button></div>` : "";
    const mb = $("#cards-more-btn");
    if (mb) mb.onclick = () => { DATA._cardLimit = limit + 24; render(DATA); };
  }
  cards.querySelectorAll("button[data-act]").forEach((b) => {
    b.onclick = () => cardAction(b.dataset.act, b.dataset.id);
  });
  cards.querySelectorAll("button[data-poster]").forEach((b) => {
    b.onclick = () => openDetail(b.dataset.poster);
  });
  cards.querySelectorAll("[data-detail]").forEach((el) => {
    el.onclick = (ev) => {
      if (ev.target.closest("button,input,.zf-menu")) return;
      openDetail(el.dataset.detail);
    };
  });
  cards.querySelectorAll("input[data-batch]").forEach((c) => {
    c.onclick = (ev) => ev.stopPropagation();
    c.onchange = () => { DATA._batch = DATA._batch || {}; DATA._batch[c.dataset.batch] = c.checked; render(DATA); };
  });
  cards.querySelectorAll("button[data-menu]").forEach((b) => {
    b.onclick = () => {
      const card = b.closest(".zf-card");
      const old = card.querySelector(".zf-menu");
      root.querySelectorAll(".zf-menu").forEach((m) => m.remove());
      if (old) return;
      const sub = (DATA.subscriptions || []).find((s) => s.id === b.dataset.menu);
      const menu = document.createElement("div");
      menu.className = "zf-menu";
      menu.innerHTML = `
        <button data-m="records">看追更记录</button>
        <button data-m="toggle">${sub.enabled ? "暂停追更" : "继续追更"}</button>
        <button data-m="archive">${sub.archived ? "取消归档" : "归档"}</button>
        <button data-m="delete">${pendingDelete === sub.id ? "再点一次确认取消" : "取消订阅"}</button>`;
      card.appendChild(menu);
      menu.querySelectorAll("button[data-m]").forEach((mb) => {
        mb.onclick = () => {
          menu.remove();
          if (mb.dataset.m === "records") {
            DATA._recScope = sub.id; DATA._logLimit = 50;
            showView("log"); render(DATA);
          } else cardAction(mb.dataset.m, sub.id);
        };
      });
    };
  });
  renderRecords(data);
}
function shortText(t) {
  const s = String(t || "");
  const cut = s.split(/[。；]/)[0];
  return cut.length > 70 ? cut.slice(0, 70) + "…" : (s.includes("。") ? cut + "。" : cut);
}
function openDetail(id) {
  const s = (DATA.subscriptions || []).find((x) => x.id === id);
  if (!s) return;
  const rows = (DATA.timeline || []).filter((e) => e.sub_id === id).slice(0, 12);
  const isChecking = !!((DATA._checking || {})[id] || s.checking);
  openModal(s.title, `
    <div class="zf-confirm">${posterHtml(s.poster, s.title, "zf-confirm-poster", s.id)}
      <div><h3>${esc(s.title)}</h3>
      <div class="zf-line zf-card-line">${esc(s.card_line || "")}</div>
      ${s.next_ep_text ? `<div class="zf-line">${esc(s.next_ep_text)}</div>` : ""}
      ${s.inventory_note ? `<div class="zf-line">${esc(s.inventory_note)}</div>` : ""}
      ${s.user_error ? `<div class="zf-error">${esc(s.user_error)}</div>` : ""}
      <div class="zf-line zf-pipe-line">${esc(s.search_line || "")}</div>
      <div class="zf-line zf-pipe-line">${esc(s.transfer_line || "")}</div>
      </div></div>
    <div class="zf-row"><button class="zf-btn zf-primary zf-big" id="detail-check" ${isChecking ? "disabled" : ""}>${isChecking ? "检查中…" : "立即检查这部"}</button></div>
    <h3>最近记录</h3>
    ${rows.length ? rows.map((e) => `<div class="zf-line" style="padding:4px 0"><time style="opacity:.6">${fmtTime(e.ts)}</time> ${esc(shortText(e.text))}</div>`).join("") : '<p class="zf-hint">还没有记录，点上面「立即检查这部」开始。</p>'}`);
  const btn = $("#detail-check");
  if (btn) btn.onclick = () => { closeModal(); cardAction("check", id); };
}
function renderRecords(data) {
  // 追更记录单开一页：按天分组、一句话一条、类型+按番筛选、分页不卡
  const tlFilter = DATA._tlFilter || "all";
  const scope = DATA._recScope || "";
  const kindOf = (e) => e.kind === "transfer" ? "transfer"
    : e.kind === "error" ? "error" : "check";
  const kindLabel = {transfer: "转存", check: "查找", error: "出错"};
  let rows = (data.timeline || []).filter((e) => !scope || e.sub_id === scope);
  rows = rows.filter((e) => tlFilter === "all" || kindOf(e) === tlFilter);
  const subsWithLog = [...new Set((data.timeline || []).map((e) => e.sub_id).filter(Boolean))]
    .map((id) => (data.subscriptions || []).find((s) => s.id === id)).filter(Boolean);
  const filtersEl = $("#log-filters");
  if (filtersEl) {
    filtersEl.innerHTML =
      `<div class="zf-tl-filters">${[["all", "全部"], ["transfer", "转存"], ["check", "查找"], ["error", "出错"]]
        .map(([k, label]) => `<button class="zf-btn ${tlFilter === k ? "zf-primary" : ""}" data-tl="${k}">${label}</button>`).join("")}
      <select id="log-sub" class="zf-log-sub" aria-label="按番筛选">
        <option value="">全部番剧</option>
        ${subsWithLog.map((s) => `<option value="${s.id}" ${scope === s.id ? "selected" : ""}>${esc(s.title)}</option>`).join("")}
      </select></div>`;
    filtersEl.querySelectorAll("button[data-tl]").forEach((b) => {
      b.onclick = () => { DATA._tlFilter = b.dataset.tl; DATA._logLimit = 50; render(DATA); };
    });
    const sel = $("#log-sub");
    if (sel) sel.onchange = () => { DATA._recScope = sel.value; DATA._logLimit = 50; render(DATA); };
  }
  const limit = DATA._logLimit || 50;
  const shown = rows.slice(0, limit);
  const groups = [];
  const byDay = {};
  shown.forEach((e) => {
    const d = new Date(e.ts * 1000);
    const today = new Date(); const yest = new Date(Date.now() - 86400000);
    const same = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
    const day = same(d, today) ? "今天" : same(d, yest) ? "昨天"
      : d.toLocaleDateString("zh-CN", {month: "long", day: "numeric", weekday: "short"});
    if (!byDay[day]) { byDay[day] = {day, items: []}; groups.push(byDay[day]); }
    byDay[day].items.push(e);
  });
  const tlEl = $("#timeline");
  if (tlEl) tlEl.innerHTML = groups.map((g) => `
    <section class="zf-log-day"><h2>${esc(g.day)}</h2>
      ${g.items.map((e) => {
        const sub = (data.subscriptions || []).find((s) => s.id === e.sub_id);
        return `<div class="zf-log-row">
          <time>${fmtTime(e.ts).split(" ").pop()}</time>
          <span class="zf-log-kind zf-kind-${kindOf(e)}">${kindLabel[kindOf(e)]}</span>
          <div class="zf-log-text">${esc(shortText(e.text))}
            ${sub && !scope ? `<span class="zf-log-sub-name">${esc(sub.title)}</span>` : ""}
            ${e.detail || e.text.length > 90
              ? `<details class="zf-rec-detail"><summary>详情</summary>${esc(e.detail || e.text)}</details>` : ""}
          </div></div>`;
      }).join("")}
    </section>`).join("") || `<div class="zf-rec">暂无记录。点「立即追更」后，查找和转存的记录会出现在这里。</div>`;
  const moreEl = $("#log-more");
  if (moreEl) {
    moreEl.innerHTML = rows.length > limit
      ? `<div class="zf-row" style="justify-content:center"><button class="zf-btn zf-big" id="log-more-btn">加载更多（还有 ${rows.length - limit} 条）</button></div>` : "";
    const mb = $("#log-more-btn");
    if (mb) mb.onclick = () => { DATA._logLimit = limit + 50; render(DATA); };
  }
}
let pollTimer = null;
// 轮询别太勤：TTD 同一插件任务串行，心跳检查占着时页面动作会排队，
// 每 5 秒刷一次只会把队列堆满、连心跳都被跳过（0.4.4 卡住根因之一）
const POLL_MS = 5000; // 检查中 5 秒轮询只读状态（dashboard 不联网），让进度看得见
function maybePoll(data) {
  const task = data && data.check_task;
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
  if ((task && task.active) || (data.stats && data.stats.transfer_queued > 0)) {
    DATA._wasChecking = true;
    if (task && task.progress_text) notice(task.progress_text);
    pollTimer = setTimeout(refresh, POLL_MS);
  } else if (DATA && DATA._wasChecking) {
    DATA._wasChecking = false;
    DATA._checking = {};
    render(DATA);
    if (task && task.summary) notice(task.summary);
  }
}
async function refresh() {
  // 轮询不走 call()（它会禁用全部按钮，页面看起来卡）；后台标签页不轮询
  if (document.hidden) { pollTimer = setTimeout(refresh, POLL_MS); return; }
  try { const d = await TTD.call("dashboard", {}); render(d); maybePoll(d); }
  catch (e) {
    const msg = String((e && e.message) || e || "");
    if (/正在运行|排队|超时|timeout/i.test(msg)) {
      // 后台检查占着插件时排队是正常的，不报「加载失败」吓人
      notice("后台检查中，稍等一会页面会自动刷新进度");
      if (pollTimer) clearTimeout(pollTimer);
      pollTimer = setTimeout(refresh, POLL_MS);
    } else {
      notice("加载失败：" + msg);
    }
  }
}
async function cardAction(act, id) {
  const sub = (DATA.subscriptions || []).find((s) => s.id === id);
  try {
    if (act === "check") {
      // 点了立刻有反应：本卡按钮变检查中、本卡显示排队，不等后端返回
      DATA._checking = DATA._checking || {};
      DATA._checking[id] = true;
      render(DATA);
      notice(`正在检查《${sub.title}》，看这张卡上的进度`);
      const d = await TTD.call("check_one", {id});
      const keep = DATA._checking;
      render(d);
      DATA._checking = keep;
      render(DATA);
      notice(d.note || `正在检查《${sub.title}》`);
      maybePoll(d);
    }
    if (act === "toggle") render(await call("toggle_sub", {id}));
    if (act === "archive") { render(await call("archive_sub", {id})); notice(sub.archived ? "已取消归档，恢复追更" : "已归档，不再检查这部番"); }
    if (act === "delete") {
      if (pendingDelete === id) { pendingDelete = ""; render(await call("delete_sub", {id})); notice("已取消订阅，网盘文件没动"); }
      else { pendingDelete = id; notice(`再点一次「删除」确认取消订阅《${sub.title}》，网盘里的文件不会删。`); }
    }
    if (act === "edit") openEdit(sub);
  } catch (e) { notice("操作失败：" + (e.message || e)); }
}
function openModal(title, html) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").hidden = false;
  document.body.style.overflow = "hidden";
}
function closeModal() { $("#modal").hidden = true; document.body.style.overflow = ""; }
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("#modal").hidden) closeModal();
  if (e.key === "Escape" && DATA && DATA._searchOpen) { DATA._searchOpen = false; DATA._subKw = ""; render(DATA); }
});
$("#modal").addEventListener("click", (e) => { if (e.target === $("#modal")) closeModal(); });
$("#modal-close").onclick = closeModal;

function storageFields(prefix, storage) {
  const st = storage || {};
  return `<div class="zf-field"><label>存放网盘</label>
    <div class="zf-chips" id="${prefix}-provider-chips">${[["", "跟随全局默认"], ["115", "115"], ["guangya", "光鸭"], ["123", "123"]]
      .map(([v, t]) => `<button type="button" class="zf-chip ${(st.provider || "") === v ? "zf-on" : ""}" data-v="${v}">${t}</button>`).join("")}</div>
    <select id="${prefix}-provider" hidden>
      <option value="">跟随全局默认</option>
      <option value="115" ${st.provider === "115" ? "selected" : ""}>115</option>
      <option value="guangya" ${st.provider === "guangya" ? "selected" : ""}>光鸭</option>
      <option value="123" ${st.provider === "123" ? "selected" : ""}>123</option>
    </select></div>
  <div class="zf-field"><label>存放目录（点选，不用手填）</label>
    <div class="zf-row">
      <input id="${prefix}-folder-path" readonly placeholder="未选 = 用全局/TTD 默认目录" value="${esc(st.folder_path || "")}">
      <button type="button" class="zf-btn" id="${prefix}-pick">选择目录</button>
      <button type="button" class="zf-btn" id="${prefix}-clear">清除</button>
    </div>
    <input type="hidden" id="${prefix}-folder-id" value="${esc(st.folder_id || "")}">
    <div id="${prefix}-browser"></div>
  </div>`;
}
function bindStoragePicker(prefix) {
  const chips = byId(prefix + "-provider-chips");
  if (chips) chips.querySelectorAll("button[data-v]").forEach((b) => {
    b.onclick = () => {
      byId(prefix + "-provider").value = b.dataset.v;
      chips.querySelectorAll(".zf-chip").forEach((c) => c.classList.toggle("zf-on", c === b));
    };
  });
  const pick = byId(prefix + "-pick");
  const clear = byId(prefix + "-clear");
  if (clear) clear.onclick = () => {
    byId(prefix + "-folder-id").value = "";
    byId(prefix + "-folder-path").value = "";
  };
  if (!pick) return;
  pick.onclick = async () => {
    const provider = byId(prefix + "-provider").value || "115";
    const box = byId(prefix + "-browser");
    box.innerHTML = "正在读取目录…";
    let stack = [{id: "0", name: "根目录"}];
    async function show() {
      const cur = stack[stack.length - 1];
      try {
        const res = await call("storage_browse", {provider, folder_id: cur.id});
        const path = stack.map((x) => x.name).join(" / ");
        box.innerHTML = `<p>当前：${esc(path)}${res.note ? "｜" + esc(res.note) : ""}</p>
          <div class="zf-row">
            ${stack.length > 1 ? `<button type="button" class="zf-btn" id="${prefix}-up">上一级</button>` : ""}
            <button type="button" class="zf-btn zf-primary" id="${prefix}-use">就存这里</button>
          </div>
          <ul class="zf-folder-list">${(res.folders || []).map((f) =>
            `<li data-id="${esc(f.id)}" data-name="${esc(f.name)}">📁 ${esc(f.name)}</li>`).join("") || "<li>没有子文件夹</li>"}</ul>`;
        const up = byId(prefix + "-up");
        if (up) up.onclick = () => { stack.pop(); show(); };
        byId(prefix + "-use").onclick = () => {
          byId(prefix + "-folder-id").value = cur.id === "0" ? "" : cur.id;
          byId(prefix + "-folder-path").value =
            stack.slice(1).map((x) => x.name).join("/") || "/";
          box.innerHTML = "";
          notice("存放目录已选好，保存后生效；只影响之后的新集，不搬旧文件。");
        };
        box.querySelectorAll("li[data-id]").forEach((li) => {
          li.onclick = () => { stack.push({id: li.dataset.id, name: li.dataset.name}); show(); };
        });
      } catch (e) { box.innerHTML = "读取目录失败：" + esc(e.message || e); }
    }
    show();
  };
}
function readStorage(prefix) {
  return {
    provider: byId(prefix + "-provider").value,
    folder_id: byId(prefix + "-folder-id").value,
    folder_path: byId(prefix + "-folder-path").value,
  };
}
function subForm(sub) {
  const s = sub || {};
  return `<div class="zf-field"><label>番剧名</label><input id="f-title" value="${esc(s.title || "")}" placeholder="搜番点选后会自动填好"></div>
  <div class="zf-step">存到哪里？（不选就用默认目录）</div>
  ${storageFields("f", s.storage)}
  <details class="zf-advanced"><summary>高级设置（一般不用改）</summary>
    <div class="zf-row">
      <div class="zf-field"><label>第几季</label><input id="f-season" type="number" min="1" value="${s.season || 1}"></div>
      <div class="zf-field"><label>总集数（不知道填 0）</label><input id="f-total" type="number" min="0" value="${s.total_eps || 0}"></div>
    </div>
    <div class="zf-field"><label>这部番自己的网址（RSS，可留空）</label>
      <input id="f-feed" value="${esc(s.feed_url || "")}" placeholder="搜番点选后会自动填好">
      <p class="zf-hint">手动添加时才需要填；资源站里启用的站检查时会自动一起查。</p></div>
    <div class="zf-field"><label>搜索关键词（留空用番剧名）</label><input id="f-keyword" value="${esc(s.keyword || "")}"></div>
    <div class="zf-field"><label>这部番的备用网址（RSS，可多个，一行一个）</label>
      <textarea id="f-feeds" rows="3" placeholder="一行一个网址">${esc((s.feeds || []).join("\n"))}</textarea>
      <p class="zf-hint">资源站是主来源，这些是备用：资源站查不到新集时才查。不同字幕组的都可以加。</p></div>
    <div class="zf-field"><label>我已经有这些集（逗号分隔，选填）</label>
      <input id="f-owned" value="${esc((s.owned_eps || []).join(","))}" placeholder="例如：1,2,3">
      <p class="zf-hint">填了就不会重复下载这些集，只补缺的。</p></div>
    <div class="zf-field"><label>这部番怎么挑资源</label>
      <div class="zf-seg" id="f-pick-seg">${[["", "跟随全局默认"], ["best", "只选最好的一个"], ["all", "全部都要"]]
        .map(([v, t]) => `<button type="button" data-v="${v}" class="${(((s.pick || {}).pick_mode) || "") === v ? "zf-on" : ""}">${t}</button>`).join("")}</div>
      <select id="f-pick-mode" hidden>
        <option value="">跟随全局默认</option>
        <option value="best" ${(s.pick || {}).pick_mode === "best" ? "selected" : ""}>只选最好的一个</option>
        <option value="all" ${(s.pick || {}).pick_mode === "all" ? "selected" : ""}>全部都要</option>
      </select></div>
    <div class="zf-field"><label>只收标题里有这些词的（选填，逗号分隔）</label>
      <input id="f-must" value="${esc(s.must_include || "")}" placeholder="例如：简日, 1080P">
      <p class="zf-hint">留空不限。填了就只收带这些词的资源。</p></div>
    <div class="zf-field"><label>不要标题里有这些词的（选填，逗号分隔）</label>
      <input id="f-ban" value="${esc(s.exclude_words || "")}" placeholder="例如：生肉, 预告"></div>
    <div class="zf-row">
      <div class="zf-field"><label>集数偏移（一般填 0）</label><input id="f-ep-offset" type="number" value="${s.ep_offset || 0}">
        <p class="zf-hint">资源写第 1 集、其实是第 13 集，就填 12。</p></div>
      <div class="zf-field"><label>季数偏移（一般填 0）</label><input id="f-season-offset" type="number" value="${s.season_offset || 0}">
        <p class="zf-hint">资源写第 2 季、其实算第 1 季，就填 -1。</p></div>
    </div>
    <input type="hidden" id="f-poster" value="${esc(s.poster || "")}"><input type="hidden" id="f-mikan-id" value="${s.mikan_id || 0}">
  </details>
  <div class="zf-row"><button class="zf-btn zf-primary zf-big" id="f-save">保存，开始追番</button></div>`;
}
function readSubForm() {
  return {
    title: $("#f-title").value.trim(),
    season: Number($("#f-season").value || 1),
    total_eps: Number($("#f-total").value || 0),
    feed_url: $("#f-feed").value.trim(),
    keyword: $("#f-keyword").value.trim(),
    poster: $("#f-poster") ? $("#f-poster").value.trim() : "", mikan_id: $("#f-mikan-id") ? Number($("#f-mikan-id").value || 0) : 0,
    feeds: $("#f-feeds") ? $("#f-feeds").value.split("\n").map((x) => x.trim()).filter(Boolean) : [],
    owned_eps: $("#f-owned") ? $("#f-owned").value.split(/[,，\s]+/).map(Number).filter((n) => n > 0) : [],
    pick: $("#f-pick-mode") && $("#f-pick-mode").value ? {pick_mode: $("#f-pick-mode").value} : {},
    must_include: $("#f-must") ? $("#f-must").value.trim() : "",
    exclude_words: $("#f-ban") ? $("#f-ban").value.trim() : "",
    ep_offset: $("#f-ep-offset") ? Number($("#f-ep-offset").value || 0) : 0,
    season_offset: $("#f-season-offset") ? Number($("#f-season-offset").value || 0) : 0,
    storage: readStorage("f"),
  };
}
function globalPickSummary() {
  const g = (DATA && DATA.global_pick) || {};
  const quality = {auto: "优先4K→1080P→720P", 2160: "优先4K，没有就1080P", 1080: "优先1080P，没有就720P", 720: "720P", any: "分辨率不限"}[g.quality || "1080"] || "优先1080P，没有就720P";
  const subtitle = {sc: "简体优先", tc: "繁体优先", both: "简繁都行", any: "字幕不限"}[g.subtitle || "sc"] || "简体优先";
  const parts = [quality, subtitle];
  if (g.codec === "h265") parts.push("H265");
  if (g.codec === "h264") parts.push("H264");
  if (g.groups) parts.push("优先字幕组 " + g.groups);
  parts.push(g.pick_mode === "all" ? "每集全部都要" : "每集只选最好的一个");
  parts.push({slow:"补齐慢（每批3集）",normal:"补齐正常（每批6集）",fast:"补齐快（每批15集）"}[g.fill_speed] || "补齐快（每批15集）");
  parts.push(g.wash_enabled === false ? "洗版关" : "洗版开（只洗明显更好的）");
  parts.push(g.allow_collection ? "要合集" : "不要合集");
  return parts.join(" · ");
}
function globalStorageSummary() {
  const g = (DATA && DATA.global_storage) || {};
  const label = {115: "115", guangya: "光鸭", 123: "123"}[g.provider || "115"] || g.provider || "115";
  return label + " · " + (g.folder_path || "TTD 默认目录");
}
function followGlobalHtml() {
  const notSet = DATA && DATA.global_pick_set === false && DATA.global_storage_set === false;
  return `<label class="zf-follow">
      <input type="radio" name="follow-global" checked>
      <span><b>跟随全局默认</b>
      <small>按挑资源设置挑资源（${esc(globalPickSummary())}），存到：${esc(globalStorageSummary())}</small></span>
    </label>
    ${notSet ? `<p class="zf-hint">全局还没设过也没关系，先用上面的默认；想改去主页「挑资源设置」和「存放设置」，不用在这里填。</p>` : ""}
    <p class="zf-hint">这部番想特殊处理，添加后在它的「编辑/存放」高级设置里改。</p>`;
}
function openAdd() {
  let selected = null;
  openModal("添加番剧", `
    <p class="zf-hint">输入番名按顺序搜资源站（蜜柑先查，够好就停）；只搜几个字也行。点「快捷追更」直接按全局默认订阅，可连续加多部，加完自己关窗口。</p>
    <div class="zf-step">第 1 步：输入番名，点搜索</div>
    <div class="zf-row"><input id="s-keyword" class="zf-big-input" placeholder="例如：葬送的芙莉莲"><button class="zf-btn zf-primary zf-big" id="s-go">搜索</button></div>
    <div class="zf-step">第 2 步：点中你要追的那部</div>
    <div id="s-added"></div><div id="s-results"><p class="zf-hint">搜索结果会显示在这里，带海报，点卡片就能选。</p></div>
    <div class="zf-step">第 3 步：确认一下，开始追番</div>
    <div id="s-confirm"><p class="zf-hint">点中第 2 步的卡片后，这里确认。</p>${followGlobalHtml()}</div>
    <div class="zf-row"><button class="zf-btn zf-primary zf-big" id="f-save" disabled>开始追番</button></div>`);
  const renderConfirm = () => {
    const box = $("#s-confirm");
    if (!selected) {
      box.innerHTML = `<p class="zf-hint">点中第 2 步的卡片后，这里确认。</p>${followGlobalHtml()}`;
      $("#f-save").disabled = true;
      return;
    }
    box.innerHTML = `<div class="zf-confirm">
        ${posterHtml(selected.poster, selected.title, "zf-confirm-poster")}
        <div>
          <h3>${esc(selected.title)}</h3>
          <div class="zf-tags">
            <span class="zf-tag">第 ${selected.season || 1} 季</span>
            ${selected.latest_ep ? `<span class="zf-tag">已更新到第 ${selected.latest_ep} 集</span>` : ""}
            <span class="zf-tag">来源：${esc(selected.source || "RSS备用")}</span>
          </div>
        </div>
      </div>${followGlobalHtml()}`;
    $("#f-save").disabled = false;
  };
  let searching = false;
  const doSearch = async (kw) => {
    if (!kw || searching) return;
    searching = true;
    const goBtn = $("#s-go"); if (goBtn) { goBtn.disabled = true; goBtn.textContent = "搜索中…"; }
    selected = null;
    renderConfirm();
    $("#s-keyword").value = kw;
    $("#s-results").innerHTML = "<p>正在搜索…搜不到会自动换关键词多试几次。</p>";
    try {
      const res = await call("search_anime", {keyword: kw});
      const list = (res.results || []).length
        ? `<div class="zf-results">${res.results.map((r, i) => `
          <div class="zf-result" data-i="${i}">
            <button type="button" class="zf-result-main" data-i="${i}">
              ${posterHtml(r.poster, r.title, "zf-result-poster")}
              <span class="zf-result-title">${esc(r.title)}</span>
              <span class="zf-result-meta">${r.year ? esc(r.year) + " 年 · " : ""}第 ${r.season || 1} 季 · 已更新到第 ${r.latest_ep} 集</span>
              <span class="zf-result-meta">来源：${esc(r.source || "RSS备用")}${(r.feeds || []).length > 1 ? " · " + r.feeds.length + " 个备用源" : ""}</span>
            </button>
            <button type="button" class="zf-btn ${r.subscribed ? "" : "zf-primary"} zf-quick" data-quick="${i}" ${r.subscribed ? 'disabled data-subscribed="1"' : ""}>${r.subscribed ? "已追更" : "快捷追更"}</button>
          </div>`).join("")}</div>` : "";
      const sugg = (res.suggestions || []).length
        ? `<p>没找到对的？名字可能和登记的不一样，点一个词再搜：${res.suggestions.map((s) =>
            `<button class="zf-btn" data-sugg="${esc(s)}">${esc(s)}</button>`).join(" ")}</p>` : "";
      $("#s-results").innerHTML = (res.note ? `<p class="zf-hint">${esc(res.note)}</p>` : "") + list + sugg
        || `<p>没搜到「${esc(kw)}」。试试只输入名字里最核心的几个字再搜。</p>` + sugg;
      $("#s-results").querySelectorAll("button[data-i]").forEach((b) => {
        b.onclick = () => {
          selected = res.results[Number(b.dataset.i)];
          $("#s-results").querySelectorAll(".zf-result").forEach((x) => x.classList.remove("zf-selected"));
          b.closest(".zf-result").classList.add("zf-selected");
          renderConfirm();
          notice("已选好《" + selected.title + "》，点最下面「开始追番」就行。");
          $("#s-confirm").scrollIntoView({behavior: "smooth", block: "nearest"});
        };
      });
      $("#s-results").querySelectorAll("button[data-quick]").forEach((b) => {
        b.onclick = async () => {
          if (b.dataset.subscribed) return;
          const r = res.results[Number(b.dataset.quick)];
          b.disabled = true; b.textContent = "订阅中…";
          try {
            render(await call("add_sub", {
              title: r.title, season: r.season || 1,
              feed_url: r.feed_url || "", feeds: r.feeds || [],
              keyword: r.keyword || r.title,
              poster: r.poster || "", mikan_id: r.mikan_id || 0, episode_hash: r.episode_hash || "",
              year: r.year || "", total_eps: r.total_eps || 0, air_weekday: r.air_weekday || 0,
              storage: {}, pick: {},
            }));
            // 不关页面：可继续点下一张加入，加完用户自己关
            r.subscribed = true;
            b.disabled = true; b.dataset.subscribed = "1"; b.textContent = "已追更";
            b.classList.remove("zf-primary");
            const added = $("#s-added");
            if (added) added.innerHTML = `<p class="zf-hint">已加入《${esc(r.title)}》第 ${r.season || 1} 季，可继续点其他卡片加入，加完点右上角 ✕ 关闭。</p>`;
            notice("已快捷追更《" + r.title + "》第 " + (r.season || 1) + " 季，可继续添加。");
          } catch (e) {
            if (String(e.message || e).includes("已经在订阅")) {
              r.subscribed = true; b.disabled = true; b.dataset.subscribed = "1"; b.textContent = "已追更";
            } else { b.disabled = false; b.textContent = "快捷追更"; notice("订阅失败：" + (e.message || e)); }
          }
        };
      });
      $("#s-results").querySelectorAll("button[data-sugg]").forEach((b) => {
        b.onclick = () => doSearch(b.dataset.sugg);
      });
    } catch (e) { $("#s-results").innerHTML = "搜索失败：" + esc(e.message || e); }
    finally { searching = false; const b = $("#s-go"); if (b) { b.disabled = false; b.textContent = "搜索"; } }
  };
  $("#s-go").onclick = () => doSearch($("#s-keyword").value.trim());
  $("#s-keyword").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); doSearch($("#s-keyword").value.trim()); }
  });
  $("#f-save").onclick = async () => {
    if (!selected) { notice("先在第 1 步搜番，再点中第 2 步的一张卡片。"); return; }
    try {
      render(await call("add_sub", {
        title: selected.title,
        season: selected.season || 1,
        feed_url: selected.feed_url || "",
        feeds: selected.feeds || [],
        keyword: selected.keyword || selected.title,
        poster: selected.poster || "", mikan_id: selected.mikan_id || 0, episode_hash: selected.episode_hash || "",
        year: selected.year || "", total_eps: selected.total_eps || 0, air_weekday: selected.air_weekday || 0,
        storage: {},
        pick: {},
      }));
      closeModal();
      notice("已订阅，点「立即检查」就能开始追。");
    } catch (e) { notice("保存失败：" + (e.message || e)); }
  };
}
function openEdit(sub) {
  openModal("编辑《" + sub.title + "》", subForm(sub));
  bindStoragePicker("f");
  const seg = $("#f-pick-seg");
  if (seg) seg.querySelectorAll("button[data-v]").forEach((b) => {
    b.onclick = () => {
      $("#f-pick-mode").value = b.dataset.v;
      seg.querySelectorAll("button").forEach((c) => c.classList.toggle("zf-on", c === b));
    };
  });
  $("#f-save").onclick = async () => {
    try { render(await call("edit_sub", {id: sub.id, ...readSubForm()})); closeModal(); notice("已保存"); }
    catch (e) { notice("保存失败：" + (e.message || e)); }
  };
}
async function openStorage() {
  const g = (DATA && DATA.global_storage) || {};
  openModal("存放设置", `
    <p class="zf-hint">追到的新集默认存到这里。不选也可以，会用 TTD 的默认目录。选成和「资源未识别」同一个目录，转存完会自动被整理接手。</p>
    ${storageFields("g", {provider: g.provider || "115", folder_id: g.folder_id, folder_path: g.folder_path})}
    <div class="zf-row">
      <button class="zf-btn zf-primary zf-big" id="g-save">保存</button>
      <button class="zf-btn" id="g-verify">检查目录能不能用</button>
      <button class="zf-btn" id="g-retry">重试失败的转存</button>
    </div><p id="g-note"></p>`);
  bindStoragePicker("g");
  $("#g-save").onclick = async () => {
    try { render(await call("storage_set_global", readStorage("g"))); closeModal(); notice("全局存放目录已保存"); }
    catch (e) { notice("保存失败：" + (e.message || e)); }
  };
  $("#g-verify").onclick = async () => {
    try { const r = await call("storage_verify", {}); $("#g-note").textContent = r.note || (r.ok ? "目录可用" : "目录不可用"); }
    catch (e) { $("#g-note").textContent = "核对失败：" + (e.message || e); }
  };
  $("#g-retry").onclick = async () => {
    try { const d = await call("retry_failed"); render(d); closeModal(); notice(d.note || "已开始重试，稍后刷新看记录"); maybePoll(d); }
    catch (e) { notice("重试失败：" + (e.message || e)); }
  };
}
function openSites() {
  const sites = (DATA && DATA.sites) || [];
  openModal("资源站设置", `
    <p class="zf-hint">这里是找新集的网站。蜜柑、动漫花园等常用站已经内置，检查时已启用的站都会一起查，再加上每部番自己的 RSS。平时不用管；想加别的站，在下面粘贴网址就行。</p>
    <div id="site-list">${sites.map((x) => `
      <div class="zf-site">
        <div class="zf-site-main">
          <b>${esc(x.name)}</b>${x.builtin ? ' <span class="zf-tag">内置</span>' : ""}
          <span class="zf-tag ${x.enabled ? "zf-tag-ok" : ""}">${x.enabled ? "已启用" : "已停用"}</span>
          ${x.last_status === "ok" ? '<span class="zf-tag zf-tag-ok">上次搜索正常</span>'
            : x.last_status === "error" ? `<span class="zf-tag zf-tag-gap">上次搜索出错${x.last_error ? "：" + esc(x.last_error) : ""}</span>`
            : x.last_status === "empty" ? '<span class="zf-tag">上次没搜到</span>' : ""}
          <div class="zf-storage">${esc(x.template)}</div>
        </div>
        <div class="zf-row">
          <button class="zf-btn" data-site-toggle="${esc(x.id)}">${x.enabled ? "停用" : "启用"}</button>
          <button class="zf-btn" data-site-test="${esc(x.id)}">试一下能不能搜</button>
          ${x.builtin ? "" : `<button class="zf-btn" data-site-edit="${esc(x.id)}">编辑</button>
          <button class="zf-btn" data-site-del="${esc(x.id)}">删除</button>`}
        </div>
      </div>`).join("")}</div>
    <hr>
    <h3 id="site-form-title">添加资源站</h3>
    <div class="zf-field"><label>网址</label>
      <input id="site-template" class="zf-big-input" placeholder="把资源站网址粘贴到这里">
      <p class="zf-hint">只填网址就行，名字会自动用域名。网址里写 {keyword} 会自动换成番名。</p></div>
    <div class="zf-row"><button class="zf-btn zf-primary zf-big" id="site-save">添加</button></div>
    <details class="zf-advanced"><summary>批量添加（一次加很多个）</summary>
      <div class="zf-field"><label>一行一个网址，粘贴进来</label>
        <textarea id="site-import" rows="6" placeholder="https://example.org/rss?search={keyword}&#10;https://another.example/feed.xml"></textarea>
        <p class="zf-hint">一行一个网址。重复的会自动跳过。</p></div>
      <div class="zf-row"><button class="zf-btn zf-primary" id="site-import-go">批量添加</button></div>
    </details>`);
  let editingId = "";
  const rerender = (data, msg) => { render(data); openSites(); if (msg) notice(msg); };
  root.querySelectorAll("button[data-site-toggle]").forEach((b) => {
    b.onclick = async () => {
      try { rerender(await call("site_toggle", {id: b.dataset.siteToggle})); }
      catch (e) { notice("操作失败：" + (e.message || e)); }
    };
  });
  root.querySelectorAll("button[data-site-test]").forEach((b) => {
    b.onclick = async () => {
      notice("正在试搜这个站…");
      try {
        const r = await call("site_test", {id: b.dataset.siteTest});
        notice(r.note || "试搜完成");
      } catch (e) { notice("试搜失败：" + (e.message || e)); }
    };
  });
  root.querySelectorAll("button[data-site-edit]").forEach((b) => {
    b.onclick = () => {
      const x = sites.find((v) => v.id === b.dataset.siteEdit);
      if (!x) return;
      editingId = x.id;
      $("#site-template").value = x.template;
      $("#site-form-title").textContent = "编辑资源站";
      $("#site-save").textContent = "保存修改";
    };
  });
  root.querySelectorAll("button[data-site-del]").forEach((b) => {
    b.onclick = async () => {
      const id = b.dataset.siteDel;
      if (pendingSiteDelete !== id) {
        pendingSiteDelete = id;
        notice("再点一次「删除」确认删掉这个资源站，订阅和网盘文件不受影响。");
        return;
      }
      pendingSiteDelete = "";
      try { rerender(await call("site_delete", {id}), "资源站已删除"); }
      catch (e) { notice("删除失败：" + (e.message || e)); }
    };
  });
  $("#site-save").onclick = async () => {
    const payload = {template: $("#site-template").value.trim(), trial: true};
    try {
      const data = editingId
        ? await call("site_edit", {id: editingId, ...payload})
        : await call("site_add", payload);
      rerender(data, editingId ? "资源站已保存" : ("资源站已添加" + (data.note ? "。" + data.note : "，检查时会自动一起查")));
    } catch (e) { notice("保存失败：" + (e.message || e)); }
  };
  $("#site-import-go").onclick = async () => {
    const text = $("#site-import").value;
    if (!text.trim()) { notice("先粘贴网址，一行一个"); return; }
    try {
      const data = await call("site_import", {text, trial: true});
      const r = data.import_result || {};
      rerender(data, `添加完成：新增 ${r.added || 0} 个，跳过 ${r.skipped || 0} 个（重复或网址不对）` + (data.note ? "。" + data.note : ""));
    } catch (e) { notice("导入失败：" + (e.message || e)); }
  };
}
function openRss() {
  const monitors = (DATA && DATA.rss_monitors) || [];
  openModal("盯网址自动转存", `
    <p class="zf-hint">盯住一个网址，有新内容就自动存到网盘。第一次只记下现有的、不转存，之后出现新的才转。</p>
    <div id="rss-list">${monitors.map((x) => `
      <div class="zf-site">
        <div class="zf-site-main">
          <b>${esc(x.name)}</b>
          <span class="zf-tag ${x.enabled ? "zf-tag-ok" : ""}">${x.enabled ? "监控中" : "已暂停"}</span>
          ${x.last_status === "ok" ? `<span class="zf-tag zf-tag-ok">连接正常，上次 ${x.last_count || 0} 条</span>`
            : x.last_status === "error" ? '<span class="zf-tag zf-tag-gap">连接出错</span>' : ""}
          <div class="zf-storage">${esc(x.url)}</div>
          <div class="zf-storage">${x.keywords ? "关键词：" + esc(x.keywords) : "不过滤，全部转存"}｜${esc(storageText({storage_resolved: {provider: (x.storage || {}).provider || "", folder_path: (x.storage || {}).folder_path || "", scope: (x.storage || {}).folder_id || (x.storage || {}).provider ? "sub" : "global"}}))}</div>
          ${x.last_error ? `<div class="zf-storage">上次出错：${esc(x.last_error)}</div>` : ""}
        </div>
        <div class="zf-row">
          <button class="zf-btn" data-rss-toggle="${esc(x.id)}">${x.enabled ? "暂停" : "继续监控"}</button>
          <button class="zf-btn" data-rss-edit="${esc(x.id)}">编辑</button>
          <button class="zf-btn" data-rss-del="${esc(x.id)}">删除</button>
        </div>
      </div>`).join("") || '<p class="zf-hint">还没有监控，在下面粘贴网址添加。</p>'}</div>
    <hr>
    <h3 id="rss-form-title">添加监控</h3>
    <div class="zf-field"><label>网址</label>
      <input id="rss-url" class="zf-big-input" placeholder="把要盯的网址粘贴到这里">
      <p class="zf-hint">只填网址就行，名字会自动用域名。</p></div>
    <details class="zf-advanced"><summary>高级设置（一般不用改）</summary>
      <div class="zf-field"><label>只转标题里有这些词的（选填，逗号分隔）</label>
        <input id="rss-keywords" placeholder="例如：1080P, 简日">
        <p class="zf-hint">留空就是全部都转。</p></div>
      <div class="zf-field"><label>不要标题里有这些词的（选填，逗号分隔）</label>
        <input id="rss-exclude" placeholder="例如：生肉, 预告"></div>
      ${storageFields("r", {})}
      <div class="zf-field"><label><input type="checkbox" id="rss-existing" style="width:auto"> 第一次也把现有的转存（默认关）</label></div>
    </details>
    <div class="zf-row"><button class="zf-btn zf-primary zf-big" id="rss-save">添加</button></div>
    <details class="zf-advanced"><summary>批量添加（一次加很多个）</summary>
      <div class="zf-field"><label>一行一个网址，粘贴进来</label>
        <textarea id="rss-import" rows="5" placeholder="https://a.example/feed.xml&#10;https://b.example/rss"></textarea>
        <p class="zf-hint">一行一个网址。重复的会自动跳过。</p></div>
      <div class="zf-row"><button class="zf-btn zf-primary" id="rss-import-go">批量添加</button></div>
    </details>`);
  bindStoragePicker("r");
  let editingId = "";
  const rerender = (data, msg) => { render(data); openRss(); if (msg) notice(msg); };
  root.querySelectorAll("button[data-rss-toggle]").forEach((b) => {
    b.onclick = async () => {
      try { rerender(await call("rss_toggle", {id: b.dataset.rssToggle})); }
      catch (e) { notice("操作失败：" + (e.message || e)); }
    };
  });
  root.querySelectorAll("button[data-rss-edit]").forEach((b) => {
    b.onclick = () => {
      const x = monitors.find((v) => v.id === b.dataset.rssEdit);
      if (!x) return;
      editingId = x.id;
      $("#rss-url").value = x.url;
      $("#rss-keywords").value = x.keywords || "";
      $("#rss-exclude").value = x.exclude_keywords || "";
      $("#rss-existing").checked = !!x.transfer_existing;
      byId("r-provider").value = (x.storage || {}).provider || "";
      byId("r-folder-id").value = (x.storage || {}).folder_id || "";
      byId("r-folder-path").value = (x.storage || {}).folder_path || "";
      $("#rss-form-title").textContent = "编辑 RSS 监控";
      $("#rss-save").textContent = "保存修改";
    };
  });
  root.querySelectorAll("button[data-rss-del]").forEach((b) => {
    b.onclick = async () => {
      const id = b.dataset.rssDel;
      if (pendingRssDelete !== id) {
        pendingRssDelete = id;
        notice("再点一次「删除」确认删掉这条 RSS 监控，网盘文件不受影响。");
        return;
      }
      pendingRssDelete = "";
      try { rerender(await call("rss_delete", {id}), "RSS 监控已删除"); }
      catch (e) { notice("删除失败：" + (e.message || e)); }
    };
  });
  $("#rss-save").onclick = async () => {
    const payload = {
      url: $("#rss-url").value.trim(),
      keywords: $("#rss-keywords").value.trim(),
      exclude_keywords: $("#rss-exclude").value.trim(),
      transfer_existing: $("#rss-existing").checked,
      storage: readStorage("r"),
    };
    try {
      const data = editingId
        ? await call("rss_edit", {id: editingId, ...payload})
        : await call("rss_add", payload);
      rerender(data, editingId ? "RSS 监控已保存" : "已添加，点「立即检查」开始监控（首次只记录不转存）");
    } catch (e) { notice("保存失败：" + (e.message || e)); }
  };
  $("#rss-import-go").onclick = async () => {
    const text = $("#rss-import").value;
    if (!text.trim()) { notice("先粘贴网址，一行一个"); return; }
    try {
      const data = await call("rss_import", {text});
      const r = data.import_result || {};
      rerender(data, `添加完成：新增 ${r.added || 0} 条，跳过 ${r.skipped || 0} 条（重复或网址不对）`);
    } catch (e) { notice("导入失败：" + (e.message || e)); }
  };
}
function openSettings() {
  const sites = ((DATA && DATA.sites) || []).filter((x) => x.enabled).length;
  openModal("设置", `
    <div class="zf-group"><h3>资源站（主来源）</h3>
      <p class="zf-hint">找新集先搜这些站，已启用 ${sites} 个。只填网址，一行一个批量添加。</p>
      <button class="zf-btn zf-primary" id="set-sites">管理资源站</button></div>
    <div class="zf-group"><h3>挑资源设置</h3>
      <p class="zf-hint">所有番都按这个挑：${esc(globalPickSummary())}</p>
      <button class="zf-btn zf-primary" id="set-pick">改挑资源设置</button></div>
    <div class="zf-group"><h3>存放设置</h3>
      <p class="zf-hint">新集默认存到：${esc(globalStorageSummary())}</p>
      <button class="zf-btn zf-primary" id="set-storage">改存放目录</button></div>
    <div class="zf-group"><h3>盯网址转存（备用）</h3>
      <p class="zf-hint">单独盯一个网址，有新内容自动转存。资源站查不到时才用 RSS 备用。</p>
      <button class="zf-btn" id="set-rss">管理备用网址</button></div>
    <div class="zf-group"><h3>放送日历</h3>
      <p class="zf-hint">你追的番按更新日排好。</p>
      <button class="zf-btn" id="set-calendar">看放送日历</button></div>`);
  $("#set-sites").onclick = openSites;
  $("#set-pick").onclick = openGlobalPick;
  $("#set-storage").onclick = openStorage;
  $("#set-rss").onclick = openRss;
  $("#set-calendar").onclick = openCalendar;
}
function showView(name) {
  DATA._view = name;
  const home = $("#home-view"), log = $("#log-view");
  if (home) home.hidden = name !== "home";
  if (log) log.hidden = name !== "log";
  window.scrollTo(0, 0);
}
$("#btn-log").onclick = () => { DATA._recScope = ""; DATA._logLimit = 50; showView("log"); render(DATA); };
$("#btn-log-back").onclick = () => { showView("home"); render(DATA); };
$("#btn-settings").onclick = openSettings;
$("#btn-add").onclick = openAdd;
$("#btn-check").onclick = async () => {
  const btn = $("#btn-check");
  btn.disabled = true; btn.textContent = "检查中…";
  DATA._checking = {};
  (DATA.subscriptions || []).forEach((s) => { if (s.enabled && !s.finished) DATA._checking[s.id] = true; });
  render(DATA);
  notice("正在检查全部，看卡片上的进度");
  try {
    const d = await TTD.call("check_now", {});
    const keep = DATA._checking;
    render(d); DATA._checking = keep; render(DATA);
    notice(d.note || "正在检查，看卡片上的进度");
    maybePoll(d);
  } catch (e) { notice("检查失败：" + (e.message || e)); }
  finally { btn.disabled = false; btn.textContent = "立即追更"; }
};
refresh();

function openGlobalPick() {
  const g = (DATA && DATA.global_pick) || {};
  const sel = (id, label, value, options) => `<div class="zf-field"><label>${label}</label>
    <select id="${id}">${options.map(([v, t]) =>
      `<option value="${v}" ${String(value ?? "") === v ? "selected" : ""}>${t}</option>`).join("")}</select></div>`;
  openModal("挑资源设置", `
    <p class="zf-hint">这部番在所有资源站、所有备用源里的资源都会纳入候选，怎么挑按这里的规则。所有番都按这个挑，每部番也能在编辑里单独改。</p>
    <div class="zf-row">
      <button class="zf-btn" data-preset="daily">日常推荐</button>
      <button class="zf-btn" data-preset="quality">画质优先</button>
      <button class="zf-btn" data-preset="small">省空间</button>
    </div>
    ${sel("gp-quality", "分辨率（优先档命中就定下，没有就用下一档）", g.quality || "1080",
      [["auto", "最高画质（4K→1080P→720P）"], ["2160", "优先4K，没有就1080P"], ["1080", "优先1080P，没有就720P"], ["720", "720P"], ["any", "不限"]])}
    ${sel("gp-subtitle", "字幕", g.subtitle || "sc",
      [["sc", "简体优先"], ["tc", "繁体优先"], ["both", "简繁都行"], ["any", "不限"]])}
    ${sel("gp-codec", "编码", g.codec || "any",
      [["any", "不限"], ["h265", "H265（文件小）"], ["h264", "H264（兼容好）"]])}
    ${sel("gp-mode", "每集下载方式", g.pick_mode || "best",
      [["best", "只选最好的一个"], ["all", "全部都要"]])}
    <div class="zf-field"><label>优先字幕组（选填，逗号分隔）</label>
      <input id="gp-groups" value="${esc(g.groups || "")}" placeholder="例如：LoliHouse, ANi"></div>
    <div class="zf-field"><label>不要这些字幕组/关键词（选填，逗号分隔）</label>
      <input id="gp-exclude" value="${esc(g.exclude_groups || "")}" placeholder="例如：生肉"></div>
    <div class="zf-field"><label>只收标题里有这些词的（选填，逗号分隔）</label>
      <input id="gp-must" value="${esc(g.must_include || "")}" placeholder="留空不限"></div>
    <div class="zf-field"><label>不要标题里有这些词的（选填，逗号分隔）</label>
      <input id="gp-ban" value="${esc(g.exclude_words || "")}" placeholder="例如：生肉, 预告"></div>
    <div class="zf-field"><label><input type="checkbox" id="gp-collection" style="width:auto"
      ${g.allow_collection ? "checked" : ""}> 要合集（默认不要，只追单集）</label></div>
    ${sel("gp-speed", "补齐速度（补旧番时分批转存；越快提交越密，限流风险越高）", g.fill_speed || "fast",
      [["slow", "慢（最稳，每批3集、间隔3秒）"],
       ["normal", "正常（每批6集、间隔1秒，30集约5分钟）"],
       ["fast", "快（默认，每批15集、间隔0.5秒，30集约2分钟；遇429自动停下冷却）"]])}
    <div class="zf-field"><label><input type="checkbox" id="gp-wash" style="width:auto"
      ${g.wash_enabled === false ? "" : "checked"}> 洗版（已有集出现明显更好的才换，如720→1080、繁体→简体；旧文件不删）</label></div>
    <div class="zf-savebar" id="gp-savebar" hidden><span>有改动，还没保存</span>
      <button class="zf-btn" id="gp-undo">撤销</button>
      <button class="zf-btn zf-primary" id="gp-save">保存</button></div>`);
  const presets = {
    daily: {quality: "1080", subtitle: "sc", codec: "h265", mode: "best"},
    quality: {quality: "auto", subtitle: "sc", codec: "any", mode: "best"},
    small: {quality: "720", subtitle: "sc", codec: "h265", mode: "best"},
  };
  root.querySelectorAll("button[data-preset]").forEach((b) => {
    b.onclick = () => {
      const p = presets[b.dataset.preset];
      $("#gp-quality").value = p.quality; $("#gp-subtitle").value = p.subtitle;
      $("#gp-codec").value = p.codec; $("#gp-mode").value = p.mode;
      notice("已套用预设，点保存生效。");
    };
  });
  const gpSnapshot = () => ["gp-quality", "gp-subtitle", "gp-codec", "gp-mode", "gp-groups",
    "gp-exclude", "gp-must", "gp-ban", "gp-speed"].map((id) => $("#" + id).value).join("|")
    + "|" + $("#gp-collection").checked + "|" + $("#gp-wash").checked;
  const gpInitial = gpSnapshot();
  const gpWatch = () => { $("#gp-savebar").hidden = gpSnapshot() === gpInitial; };
  ["gp-quality", "gp-subtitle", "gp-codec", "gp-mode", "gp-groups", "gp-exclude", "gp-must", "gp-ban", "gp-collection", "gp-speed", "gp-wash"]
    .forEach((id) => { $("#" + id).addEventListener("input", gpWatch); $("#" + id).addEventListener("change", gpWatch); });
  root.querySelectorAll("button[data-preset]").forEach((b) => {
    const prev = b.onclick;
    b.onclick = () => { prev(); gpWatch(); };
  });
  $("#gp-undo").onclick = () => openGlobalPick();
  $("#gp-save").onclick = async () => {
    const btn = $("#gp-save"); if (btn.disabled) return;
    btn.disabled = true; btn.textContent = "保存中…";
    try {
      const out = await call("global_pick", {save: true,
        quality: $("#gp-quality").value, subtitle: $("#gp-subtitle").value,
        codec: $("#gp-codec").value, pick_mode: $("#gp-mode").value,
        groups: $("#gp-groups").value.trim(), exclude_groups: $("#gp-exclude").value.trim(),
        must_include: $("#gp-must").value.trim(), exclude_words: $("#gp-ban").value.trim(),
        allow_collection: $("#gp-collection").checked,
        fill_speed: $("#gp-speed").value, wash_enabled: $("#gp-wash").checked});
      render(out); closeModal();
      notice(out.saved_note || "已保存，之后所有番都按这个挑。");
    } catch (e) { btn.disabled = false; btn.textContent = "保存";
      notice("保存失败，你填的还在：" + (e.message || e)); }
  };
}

function openCalendar() {
  const cal = (DATA && DATA.calendar) || {};
  const names = {1: "周一", 2: "周二", 3: "周三", 4: "周四", 5: "周五", 6: "周六", 7: "周日", 0: "还没查到更新日"};
  openModal("放送日历", `<p class="zf-hint">你追的番按更新日排好。更新日是查海报时顺带记下的，查不到的放在最后。</p>` +
    [1, 2, 3, 4, 5, 6, 7, 0].map((d) => {
      const list = cal[String(d)] || [];
      return list.length ? `<h3>${names[d]}</h3><ul class="zf-timeline">${list.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : "";
    }).join("") || "<p>还没有追更中的番。</p>");
}
