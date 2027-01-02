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
  return `<div class="zf-field"><label>番剧名</label><input id="f-title" value="${esc(s.title || "")}" placeholder="例如：葬送的芙莉莲"></div>
  <div class="zf-row">
    <div class="zf-field"><label>第几季</label><input id="f-season" type="number" min="1" value="${s.season || 1}"></div>
    <div class="zf-field"><label>总集数（不知道填 0）</label><input id="f-total" type="number" min="0" value="${s.total_eps || 0}"></div>
  </div>
  <div class="zf-field"><label>这部番自己的 RSS 地址（可留空）</label>
    <input id="f-feed" value="${esc(s.feed_url || "")}" placeholder="搜番订阅会自动填好；手动订阅可填资源站的 RSS">
    <p class="zf-hint">来源有三种：上面搜番（蜜柑）自动填、这里手动填 RSS、顶部「资源站设置」里启用的资源站检查时自动一起查，不用每部番重复填。</p></div>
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
    <p class="zf-hint">三种来源都会查：搜番（蜜柑）、手动填的 RSS、以及「资源站设置」里已启用的资源站。</p>
    <div class="zf-field"><label>先搜一下（蜜柑）</label>
      <div class="zf-row"><input id="s-keyword" placeholder="输入番剧名"><button class="zf-btn" id="s-go">搜索</button></div>
      <div id="s-results"></div></div>
    <hr>${subForm(null)}`);
  bindStoragePicker("f");
  const doSearch = async (kw) => {
    if (!kw) return;
    $("#s-keyword").value = kw;
    $("#s-results").innerHTML = "搜索中…（搜不到会自动换关键词多试几路）";
    try {
      const res = await call("search_anime", {keyword: kw});
      const list = (res.results || []).map((r, i) =>
        `<p><button class="zf-btn" data-i="${i}">订阅</button> ${esc(r.title)}（已更新到第 ${r.latest_ep} 集）</p>`).join("");
      const sugg = (res.suggestions || []).length
        ? `<p>没找到对的？译名可能不一样，点一个备选词再搜：${res.suggestions.map((s) =>
            `<button class="zf-btn" data-sugg="${esc(s)}">${esc(s)}</button>`).join(" ")}</p>` : "";
      $("#s-results").innerHTML = list + sugg
        || `<p>没搜到「${esc(kw)}」。可以换个更短的关键词（只留核心词）再试，`
          + `或者直接在下面手动填 RSS 地址订阅。</p>` + sugg;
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
      $("#s-results").querySelectorAll("button[data-sugg]").forEach((b) => {
        b.onclick = () => doSearch(b.dataset.sugg);
      });
    } catch (e) { $("#s-results").innerHTML = "搜索失败：" + esc(e.message || e); }
  };
  $("#s-go").onclick = () => doSearch($("#s-keyword").value.trim());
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
function openSites() {
  const sites = (DATA && DATA.sites) || [];
  openModal("资源站设置", `
    <p class="zf-hint">检查每部番时，已启用的资源站都会一起查，合并去重后选最好的源。地址模板里写 <b>{keyword}</b> 代表番名，检查时自动替换；不写就当固定 RSS 源。</p>
    <div id="site-list">${sites.map((x) => `
      <div class="zf-site">
        <div class="zf-site-main">
          <b>${esc(x.name)}</b>${x.builtin ? ' <span class="zf-tag">内置</span>' : ""}
          <span class="zf-tag ${x.enabled ? "zf-tag-ok" : ""}">${x.enabled ? "已启用" : "已停用"}</span>
          <div class="zf-storage">${esc(x.template)}</div>
        </div>
        <div class="zf-row">
          <button class="zf-btn" data-site-toggle="${esc(x.id)}">${x.enabled ? "停用" : "启用"}</button>
          ${x.builtin ? "" : `<button class="zf-btn" data-site-edit="${esc(x.id)}">编辑</button>
          <button class="zf-btn" data-site-del="${esc(x.id)}">删除</button>`}
        </div>
      </div>`).join("")}</div>
    <hr>
    <h3 id="site-form-title">添加资源站</h3>
    <div class="zf-field"><label>名称</label><input id="site-name" placeholder="例如：动漫花园"></div>
    <div class="zf-field"><label>RSS 地址模板</label>
      <input id="site-template" placeholder="https://example.org/rss?search={keyword}">
      <p class="zf-hint">{keyword} 会换成番名；没有 {keyword} 就每次都查这个固定地址。</p></div>
    <div class="zf-row"><button class="zf-btn zf-primary" id="site-save">添加</button></div>
    <hr>
    <h3>批量导入（一行一个）</h3>
    <div class="zf-field"><label>粘贴多个资源站，一口气导入</label>
      <textarea id="site-import" rows="6" placeholder="动漫花园|https://example.org/rss?search={keyword}&#10;https://another.example/feed.xml"></textarea>
      <p class="zf-hint">一行一个：可以写「名称|地址模板」，也可以只写地址（自动用域名当名称）。空行跳过，重复地址自动去重。</p></div>
    <div class="zf-row"><button class="zf-btn zf-primary" id="site-import-go">批量导入</button></div>`);
  let editingId = "";
  const rerender = (data, msg) => { render(data); openSites(); if (msg) notice(msg); };
  root.querySelectorAll("button[data-site-toggle]").forEach((b) => {
    b.onclick = async () => {
      try { rerender(await call("site_toggle", {id: b.dataset.siteToggle})); }
      catch (e) { notice("操作失败：" + (e.message || e)); }
    };
  });
  root.querySelectorAll("button[data-site-edit]").forEach((b) => {
    b.onclick = () => {
      const x = sites.find((v) => v.id === b.dataset.siteEdit);
      if (!x) return;
      editingId = x.id;
      $("#site-name").value = x.name;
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
    const payload = {name: $("#site-name").value.trim(), template: $("#site-template").value.trim()};
    try {
      const data = editingId
        ? await call("site_edit", {id: editingId, ...payload})
        : await call("site_add", payload);
      rerender(data, editingId ? "资源站已保存" : "资源站已添加，检查时会自动一起查");
    } catch (e) { notice("保存失败：" + (e.message || e)); }
  };
  $("#site-import-go").onclick = async () => {
    const text = $("#site-import").value;
    if (!text.trim()) { notice("先粘贴资源站，一行一个"); return; }
    try {
      const data = await call("site_import", {text});
      const r = data.import_result || {};
      rerender(data, `批量导入完成：新增 ${r.added || 0} 个，跳过 ${r.skipped || 0} 个（重复或格式不对）`);
    } catch (e) { notice("导入失败：" + (e.message || e)); }
  };
}
function openRss() {
  const monitors = (DATA && DATA.rss_monitors) || [];
  openModal("RSS监控", `
    <p class="zf-hint">单独盯任意 RSS：有新条目就自动转存到你选的目录。首次检查默认只记录现有条目、不转存，之后的新条目才转；想连现有的也转，打开下面「首次也转存现有」。</p>
    <div id="rss-list">${monitors.map((x) => `
      <div class="zf-site">
        <div class="zf-site-main">
          <b>${esc(x.name)}</b>
          <span class="zf-tag ${x.enabled ? "zf-tag-ok" : ""}">${x.enabled ? "监控中" : "已暂停"}</span>
          <div class="zf-storage">${esc(x.url)}</div>
          <div class="zf-storage">${x.keywords ? "关键词：" + esc(x.keywords) : "不过滤，全部转存"}｜${esc(storageText({storage_resolved: {provider: (x.storage || {}).provider || "", folder_path: (x.storage || {}).folder_path || "", scope: (x.storage || {}).folder_id || (x.storage || {}).provider ? "sub" : "global"}}))}</div>
          ${x.last_error ? `<div class="zf-storage">上次出错：${esc(x.last_error)}</div>` : ""}
        </div>
        <div class="zf-row">
          <button class="zf-btn" data-rss-toggle="${esc(x.id)}">${x.enabled ? "暂停" : "继续监控"}</button>
          <button class="zf-btn" data-rss-edit="${esc(x.id)}">编辑</button>
          <button class="zf-btn" data-rss-del="${esc(x.id)}">删除</button>
        </div>
      </div>`).join("") || '<p class="zf-hint">还没有 RSS 监控，在下面添加。</p>'}</div>
    <hr>
    <h3 id="rss-form-title">添加 RSS 监控</h3>
    <div class="zf-field"><label>名称（留空用域名）</label><input id="rss-name" placeholder="例如：某字幕组新番"></div>
    <div class="zf-field"><label>RSS 地址</label><input id="rss-url" placeholder="https://example.org/feed.xml"></div>
    <div class="zf-field"><label>关键词过滤（选填，逗号分隔）</label>
      <input id="rss-keywords" placeholder="例如：1080P, 简日">
      <p class="zf-hint">标题含任一关键词才转存；留空则全部转存。</p></div>
    ${storageFields("r", {})}
    <div class="zf-field"><label><input type="checkbox" id="rss-existing" style="width:auto"> 首次也转存现有条目（默认关，只记录不转）</label></div>
    <div class="zf-row"><button class="zf-btn zf-primary" id="rss-save">添加</button></div>
    <hr>
    <h3>批量导入（一行一个）</h3>
    <div class="zf-field"><label>粘贴多个 RSS，一口气导入</label>
      <textarea id="rss-import" rows="5" placeholder="字幕组A|https://a.example/feed.xml&#10;https://b.example/rss"></textarea>
      <p class="zf-hint">一行一个：「名称|地址」或只写地址。重复自动去重；导入的监控首次只记录不转存，存放用全局目录，可再逐条编辑。</p></div>
    <div class="zf-row"><button class="zf-btn zf-primary" id="rss-import-go">批量导入</button></div>`);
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
      $("#rss-name").value = x.name;
      $("#rss-url").value = x.url;
      $("#rss-keywords").value = x.keywords || "";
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
      name: $("#rss-name").value.trim(),
      url: $("#rss-url").value.trim(),
      keywords: $("#rss-keywords").value.trim(),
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
    if (!text.trim()) { notice("先粘贴 RSS 地址，一行一个"); return; }
    try {
      const data = await call("rss_import", {text});
      const r = data.import_result || {};
      rerender(data, `批量导入完成：新增 ${r.added || 0} 条，跳过 ${r.skipped || 0} 条（重复或格式不对）`);
    } catch (e) { notice("导入失败：" + (e.message || e)); }
  };
}
$("#btn-rss").onclick = openRss;
$("#btn-sites").onclick = openSites;
$("#btn-add").onclick = openAdd;
$("#btn-storage").onclick = openStorage;
$("#btn-check").onclick = async () => {
  notice("正在检查全部订阅…");
  try { render(await call("check_now")); notice("检查完成"); }
  catch (e) { notice("检查失败：" + (e.message || e)); }
};
refresh();
