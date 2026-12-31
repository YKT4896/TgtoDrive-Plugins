"""TgtoDrive 整理增强 0.0.2"""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from rescue_api import TTD, Drive, Stop, cid, directories
from rescue_names import VIDEO, bundle, infer, key, match, output, parse


class Store:
    def __init__(self, context):
        self.conn = sqlite3.connect(
            Path(context["data_dir"]) / "rescue.sqlite", isolation_level=None
        )
        self.conn.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT)")

    def close(self):
        self.conn.close()

    def get(self, k, default=None):
        r = self.conn.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def put(self, k, v):
        self.conn.execute(
            "INSERT OR REPLACE INTO kv VALUES(?,?)",
            (k, json.dumps(v, ensure_ascii=False)),
        )

    def records(self):
        for (raw,) in self.conn.execute(
            "SELECT v FROM kv WHERE k LIKE 'file:%' ORDER BY rowid DESC"
        ):
            yield json.loads(raw)


def inspect_dirs(api, config):
    env = directories(api.call("env"))
    source = config.get("source") or env["source"]
    if config.get("in_place"):
        if not source or cid(source) in env["archive"]:
            raise Stop("请指定归档目录之外的监控目录。")
        return source, None, env
    target = config.get("target") or (
        env["targets"][0] if len(env["targets"]) == 1 else ""
    )
    if target and target == env["source"]:
        raise Stop("禁止回送到未识别目录。")
    if not source or not target:
        raise Stop("未能确定目录，请在侧边栏手动选择监控和回送目录。")
    if (
        cid(source) == cid(target)
        or source in env["archive"]
        or target in env["archive"]
    ):
        raise Stop("监控、回送及归档目录必须分开。")
    return source, target, env


def check_paths(a, b, env):
    if not b:
        if set(env["archive"] + env["targets"]).intersection(a):
            raise Stop("监控目录与原生扫描或归档目录重叠。")
        return
    if a[-1] in b or b[-1] in a or set(env["archive"]).intersection(a + b):
        raise Stop("目录嵌套或位于归档目录内，已停止。")
    if env["targets"] and not set(env["targets"]).intersection(b):
        raise Stop("回送目录不在 TTD 的扫描来源内。")
    if set(env["targets"]).intersection(a):
        raise Stop("监控目录与原生整理来源重叠。")


def remember(db, record, status, **changes):
    record.update(changes, status=status, updated=int(time.time()))
    db.put("file:" + record["id"], record)


def transfer(db, drive, api, env, task):
    """Recover from partial rename or move by reading IDs, never replay blindly."""
    source, target, group = task["parent"], task["target"], task["group"]
    a, left = drive.folder(source)
    b, right = drive.folder(target) if target else ([], [])
    check_paths(a, b, env)
    if task["root"] not in a:
        raise Stop("原始文件夹已移出监控范围。")
    before = {x["id"]: x for x in left}
    after = {x["id"]: x for x in right}
    rename, move = [], []
    names = set()
    for x in group:
        fid, name = x["id"], x["new"]
        if name.casefold() in names or any(
            z["name"].casefold() == name.casefold() and z["id"] != fid
            for z in left + right
        ):
            return False
        names.add(name.casefold())
        if fid in after and after[fid]["name"] == name and fid not in before:
            continue
        now = before.get(fid)
        if (
            not now
            or now["folder"]
            or now["size"] != x["size"]
            or now["name"] not in (name, x["name"])
        ):
            raise Stop("文件位置或内容有变化，请检查中断记录。")
        if now["name"] != name:
            rename.append((fid, name))
        move.append(fid)
    if move:
        api.ai_off()
        db.put("pending", task)
        if rename:
            drive.invoke("fs_rename", rename)
            fresh, left = drive.folder(source)
            if fresh != a:
                raise Stop("源目录发生变化。")
            seen = {x["id"]: x["name"] for x in left}
            if any(seen.get(x["id"]) != x["new"] for x in group if x["id"] in move):
                raise Stop("改名未全部生效，已保存进度。")
        if not target:
            rec = task["record"]
            rec["sig"][3] = rec["new"]
            remember(db, rec, "已原地改名")
            db.put("pending", None)
            return True
        if rename:
            b, right = drive.folder(target)
            check_paths(a, b, env)
            if any(
                z["name"].casefold() in names
                and z["id"] not in {x["id"] for x in group}
                for z in right
            ):
                raise Stop("回送目录发生冲突，请核对后重试。")
        drive.invoke("fs_move", move, target)
        seen = {x["id"]: x["name"] for x in drive.folder(target)[1]}
        if any(seen.get(x["id"]) != x["new"] for x in group):
            raise Stop("移动结果尚未确认，已保存进度。")
    remember(db, task["record"], "已回送")
    db.put("check_history_until", time.time() + 7 * 86400)
    db.put("pending", None)
    return True


def settings(db):
    cfg = db.get("cfg", {})
    if not cfg.get("manual_first"):
        return {
            "source": cfg.get("source", ""),
            "target": cfg.get("target", ""),
            "in_place": True,
            "auto": False,
        }
    return cfg


def run_task(params, db):
    cfg = settings(db)
    mode = db.get("manual_queue")
    hours = int(params.get("hours", "6"))
    if hours not in (1, 3, 6, 12, 24):
        raise Stop("扫描间隔无效。")
    scheduled = not mode
    if scheduled:
        if not cfg.get("auto") or time.time() < db.get("due", 0):
            return {"状态": "未到扫描时间或未开启自动处理"}
        mode = "apply"
    started = int(time.time())
    db.put("manual_queue", None)
    write = mode == "apply"
    manual = mode == "check"
    local = bool(cfg.get("in_place"))
    completed = "已原地改名" if local else "已回送"
    if db.get("cool", 0) > time.time():
        raise Stop("请求仍在冷却中。")
    api = TTD(params, db)
    root, target, env = inspect_dirs(api, cfg)
    scope = [
        api.base,
        root,
        target,
        bool(params.get("subs", True)),
        bool(params.get("trigger")) and not local,
    ]
    pending = db.get("pending")
    if pending and not write:
        raise Stop("上次操作中断，请先恢复任务或在任务管理中停止恢复。")
    if write:
        if scheduled and db.get("proven") != scope:
            raise Stop("目录或设置有变化，请先手动检测并完成一次处理。")
        if db.get("checked_scope") != scope:
            raise Stop("首次使用或目录、设置已变化，请重新预览。")
        api.ai_off()
    else:
        if db.get("proven") != scope:
            db.put("proven", None)
            if cfg.get("auto"):
                db.put("cfg", dict(cfg, auto=False))
        db.put("checked_scope", None)
    drive = Drive(api)
    path, files = drive.folder(root)
    dest, targets = drive.folder(target) if target else ([], [])
    check_paths(path, dest, env)
    count = {"扫描": 0, "预览": 0, "待确认": 0, "已回送": 0, "跳过": 0}
    if local:
        count[completed] = 0
    if write and not local and db.get("check_history_until", 0) > time.time():
        try:
            for rec in api.archived():
                remember(db, rec, "已入库")
        except Stop:
            if db.get("cool", 0) > time.time():
                raise
            count["整理历史暂不可用"] = 1
    if pending and write:
        if (
            pending["root"] != root
            or pending["target"] != target
            or not transfer(db, drive, api, env, pending)
        ):
            raise Stop("上次任务未完成，请核对原目录和同名冲突。")
        count[completed] += 1
        files = drive.folder(root)[1]
    examples = []
    limits_loaded = False
    occupied = {x["name"].casefold() for x in targets}
    todo = [(root, [], files)]
    visited = set()
    attempts = 0
    while todo:
        parent, parts, entries = todo.pop()
        if parent in visited:
            continue
        visited.add(parent)
        if entries is None:
            a, entries = drive.folder(parent)
            if (
                root not in a
                or target in a
                or set(env["archive"] + env["targets"]).intersection(a)
            ):
                raise Stop("子目录位置异常。")
        for x in entries:
            if x["folder"]:
                todo.append((x["id"], parts + [x["name"]], None))
        if local:
            occupied = set()
        for f, h in infer(entries, parts):
            fid = f["id"]
            count["扫描"] += 1
            old = db.get("file:" + fid, {})
            sig = [root, parent, parts, f["name"], f["size"]]
            status = old.get("status")
            same = sig == old.get("sig")
            if old.get("returned") or status in ("已回送", "已入库"):
                if status in ("已回送", "已入库"):
                    remember(
                        db,
                        old,
                        "再次退回 · 已暂停",
                        returned=True,
                        sig=sig,
                        name=f["name"],
                        path="/".join(parts),
                        hint=h,
                        previous=old["new"],
                        new="",
                        reason="请手动指定不同的影片或季集",
                    )
                count["跳过"] += 1
                continue
            if same and local and status == "已原地改名":
                count["跳过"] += 1
                continue
            if same and (
                status == "已忽略"
                or (
                    not manual
                    and status == "待确认"
                    and time.time() - old["updated"] < 86400
                )
            ):
                count["跳过"] += 1
                continue
            if (
                attempts >= 100
                or api.count >= 99
                or (not manual and f["stamp"] and time.time() - f["stamp"] < 600)
            ):
                count["跳过"] += 1
                continue
            if (
                same
                and status == "已预览"
                and not write
                and not manual
                and old.get("scope") == scope
                and time.time() - old["updated"] < 86400
            ):
                count["预览"] += 1
                continue
            if not limits_loaded:
                api.limits()
                limits_loaded = True
            attempts += 1
            record = {
                "id": fid,
                "sig": sig,
                "name": f["name"],
                "path": "/".join(parts),
                "hint": h,
                "scope": scope,
            }
            if same and old.get("manual"):
                h = old["hint"]
                record.update(hint=h, manual=True)
                item = old["item"]
            else:
                item = match(api, db, h)
            new = output(f["name"], h, item) if item else ""
            record.update(new=new, item=item)
            group = bundle(f, new, entries, params.get("subs", True)) if new else []
            if not new:
                reason = "缺少可靠匹配"
            elif any(
                x["new"].casefold() in occupied
                or any(
                    e["id"] != x["id"] and e["name"].casefold() == x["new"].casefold()
                    for e in entries
                )
                for x in group
            ):
                reason = "目标同名"
            elif (
                not manual
                and any(x["stamp"] and time.time() - x["stamp"] < 600 for x in group)
                or local
                and all(x["name"] == x["new"] for x in group)
            ):
                count["跳过"] += 1
                continue
            elif write and not api.verify(new, item, h["season"], h["episode"]):
                reason = "TTD 未确认片名或季集"
            elif write:
                task = {
                    "parent": parent,
                    "root": root,
                    "target": target,
                    "group": group,
                    "record": record,
                }
                if transfer(db, drive, api, env, task):
                    occupied.update(x["new"].casefold() for x in group)
                    count[completed] += 1
                    continue
                reason = "同名冲突"
            else:
                if len(examples) < 5:
                    examples.append(
                        {"old": "/".join([*parts, f["name"]])[-600:], "new": new}
                    )
                remember(db, record, "已预览")
                occupied.update(x["new"].casefold() for x in group)
                count["预览"] += 1
                continue
            remember(db, record, "待确认", reason=reason)
            count["待确认"] += 1
    if not write:
        db.put("checked_scope", scope)
    if not local and count["已回送"] and params.get("trigger"):
        api.ai_off()
        result = api.call(
            "organize-history/run", body={"source": "115", "confirmed": True}
        )
        if isinstance(result, dict) and result.get("started") is False:
            raise Stop("文件已回送，TTD 未启动整理，请核对原生任务。")
    if write and not scheduled and count[completed] > 0:
        db.put("proven", scope)
    if not manual or not db.get("due"):
        db.put("due", started + hours * 3600 - 60)
    db.put(
        "last",
        {
            "time": int(time.time()),
            "counts": count,
            "examples": examples,
            "mode": mode,
            "source": root,
            "target": target,
        },
    )
    return count


def run(params, context):
    try:
        with closing(Store(context)) as db:
            return run_task(params, db)
    except Stop:
        raise
    except Exception:  # noqa: BLE001 - do not expose sensitive upstream errors
        raise Stop("任务未完成，请检查 TTD 接口结构、115 授权和容器依赖。") from None


def action_call(action, p, params, db):
    cfg = settings(db)
    if action == "state":
        page = max(0, int(p.get("page", 0)))
        waiting = p.get("waiting")
        data = []
        total = 0
        has_selection = False
        scope = db.get("checked_scope")
        for r in db.records():
            if r["status"] == "已指定" and r.get("scope") == scope:
                has_selection = True
            if waiting and r["status"] not in ("待确认", "再次退回 · 已暂停"):
                continue
            if page * 20 <= total < (page + 1) * 20:
                data.append(
                    {
                        k: r.get(k)
                        for k in (
                            "id",
                            "name",
                            "path",
                            "new",
                            "status",
                            "reason",
                            "hint",
                            "updated",
                        )
                    }
                )
            total += 1
        return {
            "config": cfg,
            "has_selection": has_selection,
            "ready": bool(
                db.get("checked_scope")
                and db.get("proven") == db.get("checked_scope")
                and not db.get("pending")
            ),
            "last": db.get("last"),
            "due": db.get("due"),
            "pending": bool(db.get("pending")),
            "queued": db.get("manual_queue"),
            "preview": bool(db.get("checked_scope")),
            "records": data,
            "total": total,
            "hours": params.get("hours", "6"),
            "connected": bool(params.get("token")),
        }
    if action == "abandon":
        task = db.get("pending")
        if task:
            remember(db, task["record"], "中断 · 已暂停", returned=True)
            db.put("pending", None)
            db.put("manual_queue", None)
            db.put("cfg", dict(cfg, auto=False))
            db.put("checked_scope", None)
            db.put("proven", None)
        return {"ok": True}
    if action == "save":
        if p.get("in_place", cfg.get("in_place", False)) is True:
            p = dict(p, target=cfg.get("target", ""))
        new = {k: cid(p[k]) if p.get(k) else "" for k in ("source", "target")}
        new["in_place"] = p.get("in_place", cfg.get("in_place", False)) is True
        if not new["in_place"] and new["source"] and new["source"] == new["target"]:
            raise Stop("请选择不同目录。")
        if any(new[k] != cfg.get(k, False if k == "in_place" else "") for k in new):
            if p.get("auto") is True:
                raise Stop("切换模式或目录时请先关闭自动处理，保存并重新检测。")
            if db.get("pending"):
                raise Stop("请先恢复任务或停止恢复。")
            db.put("checked_scope", None)
            db.put("proven", None)
            db.put("manual_queue", None)
        new["manual_first"] = True
        new["auto"] = p.get("auto") is True
        if not new["auto"] and cfg.get("auto"):
            db.put("manual_queue", None)
        if new["auto"] and (
            not db.get("checked_scope")
            or db.get("proven") != db.get("checked_scope")
            or db.get("pending")
        ):
            raise Stop("请先在当前目录和处理方式下手动成功处理至少一个视频。")
        db.put("cfg", new)
        return {"ok": True}
    if action == "queue":
        mode = p.get("mode")
        if mode in ("preview", "check") and db.get("pending"):
            raise Stop("请先完成中断恢复或停止恢复。")
        if mode == "cancel":
            db.put("manual_queue", None)
            return {"ok": True}
        if (
            mode not in ("preview", "check", "apply")
            or mode == "apply"
            and not db.get("checked_scope")
        ):
            raise Stop("请先完成预览。")
        db.put("manual_queue", mode)
        return {"ok": True}
    if action in ("ignore", "choose", "reset"):
        r = db.get("file:" + cid(p.get("id")))
        if (
            not r
            or r["status"] in ("已回送", "已入库")
            or (
                r.get("returned")
                and not (action == "choose" and r["status"] == "再次退回 · 已暂停")
            )
        ):
            raise Stop("该记录无法修改。")
        if action == "choose":
            result = db.get("choices", {})
            if result.get("id") != r["id"] or result.get("expires", 0) < time.time():
                raise Stop("请重新搜索。")
            item = result["items"][int(p["index"])]
            if p.get("tmdb") != item["id"]:
                raise Stop("搜索结果已更新，请重新搜索。")
            tv = item["kind"] == "tv"
            s, e = (int(p["season"]), int(p["episode"])) if tv else (0, 0)
            if tv and not (1 <= s <= 999 and 1 <= e <= 9999):
                raise Stop("请核对季集号。")
            if r.get("returned"):
                next_name = output(
                    r["name"], dict(r["hint"], season=s, episode=e), item
                )
                if not next_name or next_name.casefold() == r["previous"].casefold():
                    raise Stop("此名称已被退回，请选择不同的影片或季集。")
            original = key(r["hint"])
            if (
                p.get("remember")
                and original[0]
                and original[2] == item["kind"]
                and original[3] == s
            ):
                db.put("alias:" + str(original), item)
            for other in list(db.records()):
                single = other["id"] == r["id"]
                if not single and not (
                    tv
                    and p.get("batch") is True
                    and other["status"] == "待确认"
                    and other["sig"][:2] == r["sig"][:2]
                    and key(other["hint"]) == original
                    and original[0]
                    and other["hint"]["episode"]
                    and not other["hint"]["ambiguous"]
                ):
                    continue
                h = dict(
                    other["hint"],
                    season=s,
                    episode=e if single else other["hint"]["episode"],
                )
                remember(
                    db,
                    other,
                    "已指定",
                    item=item,
                    manual=True,
                    returned=False,
                    hint=h,
                    reason="",
                    new=output(other["name"], h, item),
                )
        else:
            remember(
                db,
                r,
                "已忽略" if action == "ignore" else "待复查",
                manual=False,
                reason="",
            )
        return {"ok": True}
    api = TTD(params, db, True)
    if action == "sample":
        raw = str(p.get("name", "")).strip().replace("\\", "/")
        if not raw or len(raw) > 512 or Path(raw).suffix.lower() not in VIDEO:
            raise Stop("请填写带扩展名的影片文件名，可包含上级目录。")
        *parents, name = raw.split("/")
        h = parse(name, parents)
        api.limits()
        item = match(api, db, h)
        return {
            "title": h["title"],
            "new": output(name, h, item) if item else "",
            "tmdb": item["id"] if item else "",
        }
    if action == "resolve":
        folder = cid(p.get("id"))
        data = api.call(
            "directory-selector/resolve", {"provider": "115", "folder_id": folder}
        )
        info = data.get("folder", data)
        actual = info.get("folder_id") or info.get("cid") or info.get("id")
        if actual is not None and str(actual) != folder:
            raise Stop("返回的文件夹与选择不符。")
        for field in ("path", "full_path", "folder_path", "name", "folder_name"):
            value = info.get(field)
            if isinstance(value, str) and value.strip():
                return {"name": value.strip()[:512]}
        return {"name": ""}
    if action == "detect":
        return directories(api.call("env"))
    if action == "folders":
        items = api.folders(p.get("parent", "0"))
        page = max(0, int(p.get("page", 0)))
        return {
            "items": items[page * 50 : page * 50 + 50],
            "more": len(items) > page * 50 + 50,
        }
    if action == "search":
        title = str(p.get("title", "")).strip()
        kind = p.get("kind")
        if not 1 <= len(title) <= 100 or kind not in ("movie", "tv"):
            raise Stop("请填写有效片名和类型。")
        api.limits()
        hits = api.search(title, kind)
        db.put(
            "choices", {"id": cid(p["id"]), "items": hits, "expires": time.time() + 600}
        )
        return {"items": hits}
    raise Stop("未知操作。")


def handle_page_action(action, payload, context):
    if context["page_id"] != "rescue":
        raise Stop("页面无效。")
    try:
        with closing(Store(context)) as db:
            return action_call(action, payload, context["params"], db)
    except Stop:
        raise
    except Exception:  # noqa: BLE001 - do not expose sensitive upstream errors
        raise Stop("操作未完成，请核对输入和 TTD 接口版本。") from None
