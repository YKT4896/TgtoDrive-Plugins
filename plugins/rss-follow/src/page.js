"use strict";
const $ = (s) => document.querySelector(s);
let DATA = null;
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));

async function call(action, payload) {
  const btns = document.querySelectorAll("button");
  btns.forEach((b) => (b.disabled = true));
  try {
    return await TTD.action(action, payload || {});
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
function storageText(s) {
  const st = s.storage_resolved || {};
  const label = {115: "115", guangya: "光鸭", 123: "123"}[st.provider] || st.provider || "115";
  const where = st.folder_path || "TTD 默认目录";
  return `存放：${label} · ${where}${st.scope === "sub" ? "（单独设置）" : "（全局默认）"}`;
}
function render(data) {
  DATA = data;
  const st = data.stats || {};
  $("#summary").textContent =
    `共 ${st.total || 0} 部 · 追更中 ${st.active || 0} 部 · 缺集 ${st.gaps || 0} · 已完结 ${st.finished || 0}` +
    `｜上次检查：${fmtTime(data.last_check)}${data.last_result ? "（" + data.last_result + "）" : ""}`;
  const cards = $("#cards");
  if (!data.subscriptions || !data.subscriptions.length) {
    cards.innerHTML = `<div class="zf-empty">还没有订阅。点右上角「＋ 添加番剧」，搜到想追的番就能订阅。</div>`;
  } else {
    cards.innerHTML = data.subscriptions.map((s) => {
      const p = s.progress || {};
      const pct = p.total ? Math.round(((p.owned || []).length / p.total) * 100) : (p.latest ? 60 : 0);
      const gapTag = p.gaps && p.gaps.length
        ? `<span class="zf-tag zf-tag-gap">缺第 ${p.gaps.slice(0, 8).join("、")}${p.gaps.length > 8 ? "…" : ""} 集</span>` : "";
      const nextTag = s.next_ep_date ? `<span class="zf-tag">下一集 ${esc(s.next_ep_date)}</span>` : "";
      return `<article class="zf-card">
        <div class="zf-card-top">
          ${s.poster ? `<img class="zf-poster" src="${esc(s.poster)}" alt="">` : `<div class="zf-poster"></div>`}
          <div>
            <h3>${esc(s.title)}</h3>
            <div class="zf-tags">
              <span class="zf-tag ${s.finished ? "zf-tag-ok" : ""}">${esc(s.status)}</span>
              <span class="zf-tag">第 ${s.season} 季</span>
              <span class="zf-tag">已收 ${(p.owned || []).length}${p.total ? " / " + p.total : ""} 集</span>
              ${gapTag}${nextTag}
            </div>
          </div>
        </div>
        <div class="zf-progress"><i style="width:${pct}%"></i></div>
        <div class="zf-storage">${esc(storageText(s))}</div>
        ${s.last_error ? `<div class="zf-storage">上次出错：${esc(s.last_error)}</div>` : ""}
        <div class="zf-card-btns">
          <button class="zf-btn" data-act="check" data-id="${s.id}">检查这部</button>
          <button class="zf-btn" data-act="edit" data-id="${s.id}">编辑/存放</button>
          <button class="zf-btn" data-act="toggle" data-id="${s.id}">${s.enabled ? "暂停" : "继续追"}</button>
          <button class="zf-btn" data-act="delete" data-id="${s.id}">删除</button>
        </div>
      </article>`;
    }).join("");
  }
  $("#timeline").innerHTML = (data.timeline || []).map((e) =>
    `<li><time>${fmtTime(e.ts)}</time>${esc(e.text)}</li>`).join("") || "<li>暂无记录</li>";
  cards.querySelectorAll("button[data-act]").forEach((b) => {
    b.onclick = () => cardAction(b.dataset.act, b.dataset.id);
  });
}
async function refresh() {
  try { render(await call("dashboard")); }
  catch (e) { notice("加载失败：" + (e.message || e)); }
}
async function cardAction(act, id) {
  const sub = (DATA.subscriptions || []).find((s) => s.id === id);
  try {
    if (act === "check") { notice("正在检查《" + sub.title + "》…"); render(await call("check_one", {id})); notice("检查完成"); }
    if (act === "toggle") render(await call("toggle_sub", {id}));
    if (act === "delete") {
      if (confirm(`取消订阅《${sub.title}》？网盘里的文件不会删。`)) render(await call("delete_sub", {id}));
    }
    if (act === "edit") openEdit(sub);
  } catch (e) { notice("操作失败：" + (e.message || e)); }
}
function openModal(title, html) {
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $("#modal").hidden = false;
}
function closeModal() { $("#modal").hidden = true; }
$("#modal-close").onclick = closeModal;

function storageFields(prefix, storage) {
  const st = storage || {};
  return `<div class="zf-field"><label>存放网盘</label>
    <select id="${prefix}-provider">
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
  const pick = document.getElementById(prefix + "-pick");
  const clear = document.getElementById(prefix + "-clear");
  if (clear) clear.onclick = () => {
    document.getElementById(prefix + "-folder-id").value = "";
    document.getElementById(prefix + "-folder-path").value = "";
  };
  if (!pick) return;
  pick.onclick = async () => {
    const provider = document.getElementById(prefix + "-provider").value || "115";
    const box = document.getElementById(prefix + "-browser");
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
        const up = document.getElementById(prefix + "-up");
        if (up) up.onclick = () => { stack.pop(); show(); };
        document.getElementById(prefix + "-use").onclick = () => {
          document.getElementById(prefix + "-folder-id").value = cur.id === "0" ? "" : cur.id;
          document.getElementById(prefix + "-folder-path").value =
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
    provider: document.getElementById(prefix + "-provider").value,
    folder_id: document.getElementById(prefix + "-folder-id").value,
    folder_path: document.getElementById(prefix + "-folder-path").value,
  };
}
function subForm(sub) {
  const s = sub || {};
  return `<div class="zf-field"><label>番剧名</label><input id="f-title" value="${esc(s.title || "")}" placeholder="例如：葬送的芙莉莲"></div>
  <div class="zf-row">
    <div class="zf-field"><label>第几季</label><input id="f-season" type="number" min="1" value="${s.season || 1}"></div>
    <div class="zf-field"><label>总集数（不知道填 0）</label><input id="f-total" type="number" min="0" value="${s.total_eps || 0}"></div>
  </div>
  <div class="zf-field"><label>资源来源 RSS 地址（蜜柑/资源站）</label>
    <input id="f-feed" value="${esc(s.feed_url || "")}" placeholder="https://mikanani.me/RSS/Search?searchstr=番名"></div>
  <div class="zf-field"><label>搜索关键词（留空用番剧名）</label><input id="f-keyword" value="${esc(s.keyword || "")}"></div>
  ${storageFields("f", s.storage)}
  <div class="zf-row"><button class="zf-btn zf-primary" id="f-save">保存</button></div>`;
}
function readSubForm() {
  return {
    title: $("#f-title").value.trim(),
    season: Number($("#f-season").value || 1),
    total_eps: Number($("#f-total").value || 0),
    feed_url: $("#f-feed").value.trim(),
    keyword: $("#f-keyword").value.trim(),
    storage: readStorage("f"),
  };
}
function openAdd() {
  openModal("添加番剧", `
    <div class="zf-field"><label>先搜一下（蜜柑）</label>
      <div class="zf-row"><input id="s-keyword" placeholder="输入番剧名"><button class="zf-btn" id="s-go">搜索</button></div>
      <div id="s-results"></div></div>
    <hr>${subForm(null)}`);
  bindStoragePicker("f");
  $("#s-go").onclick = async () => {
    const kw = $("#s-keyword").value.trim();
    if (!kw) return;
    $("#s-results").innerHTML = "搜索中…";
    try {
      const res = await call("search_anime", {keyword: kw});
      $("#s-results").innerHTML = (res.results || []).map((r, i) =>
        `<p><button class="zf-btn" data-i="${i}">订阅</button> ${esc(r.title)}（已更新到第 ${r.latest_ep} 集）</p>`).join("")
        || "<p>没搜到，可以直接在下面手动填 RSS 地址订阅。</p>";
      $("#s-results").querySelectorAll("button[data-i]").forEach((b) => {
        b.onclick = () => {
          const r = res.results[Number(b.dataset.i)];
          $("#f-title").value = r.title;
          $("#f-season").value = r.season || 1;
          $("#f-feed").value = r.feed_url;
          $("#f-keyword").value = r.keyword;
          notice("已填好，选好存放目录后点保存。");
        };
      });
    } catch (e) { $("#s-results").innerHTML = "搜索失败：" + esc(e.message || e); }
  };
  $("#f-save").onclick = async () => {
    try { render(await call("add_sub", readSubForm())); closeModal(); notice("已订阅，点「立即检查」就能开始追。"); }
    catch (e) { notice("保存失败：" + (e.message || e)); }
  };
}
function openEdit(sub) {
  openModal("编辑《" + sub.title + "》", subForm(sub));
  bindStoragePicker("f");
  $("#f-save").onclick = async () => {
    try { render(await call("edit_sub", {id: sub.id, ...readSubForm()})); closeModal(); notice("已保存"); }
    catch (e) { notice("保存失败：" + (e.message || e)); }
  };
}
async function openStorage() {
  const g = (DATA && DATA.global_storage) || {};
  openModal("存放设置（全局默认）", `
    <p>新订阅和没单独选目录的番，都存到这里。可以选成和「资源未识别」同一个目录，转存完自动被整理接手；不选则用 TTD 默认存放目录。</p>
    ${storageFields("g", {provider: g.provider || "115", folder_id: g.folder_id, folder_path: g.folder_path})}
    <div class="zf-row">
      <button class="zf-btn zf-primary" id="g-save">保存全局存放</button>
      <button class="zf-btn" id="g-verify">核对目录</button>
      <button class="zf-btn" id="g-retry">重试失败转存</button>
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
    try { render(await call("retry_failed")); closeModal(); notice("已重试失败的转存"); }
    catch (e) { notice("重试失败：" + (e.message || e)); }
  };
}
$("#btn-add").onclick = openAdd;
$("#btn-storage").onclick = openStorage;
$("#btn-check").onclick = async () => {
  notice("正在检查全部订阅…");
  try { render(await call("check_now")); notice("检查完成"); }
  catch (e) { notice("检查失败：" + (e.message || e)); }
};
refresh();
