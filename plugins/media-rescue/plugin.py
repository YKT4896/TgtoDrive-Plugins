"""TgtoDrive 整理增强 0.1.0"""

import json
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from rescue_api import TTD, Drive, Stop, cid, directories
from rescue_names import (PRESETS, VIDEO, confidence, infer, key, match,
                          output, parse, related, templates_of)


class Store:
    def __init__(self, context):
        self.conn = sqlite3.connect(
            Path(context["data_dir"]) / "rescue.sqlite", isolation_level=None
        )
        self.conn.execute("PRAGMA busy_timeout=5000")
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


def fingerprint(entries):
    return sorted([[x["id"], x["name"], x["size"], x["stamp"]] for x in entries])


def mark_archive(db, rec):
    remember(db, rec, "已入库")
    if (
        rec.get("manual_batch")
        and rec["scope"] == db.get("checked_scope")
        and rec["manual_batch"] == db.get("trial")
    ):
        db.put("proven", rec["scope"])


def reconcile(api, db):
    if db.get("cool", 0) > time.time():
        raise Stop("接口冷却中，请稍后核实。")
    if db.get("refresh_after", 0) > time.time():
        return 0
    db.put("refresh_after", time.time() + 10)
    n = 0
    for rec in api.archived():
        mark_archive(db, rec)
        n += 1
    return n


def confirm_fast_archive(db, api, task):
    rec = task["record"]
    if task.get("dispatched") and any(api.archived(rec)):
        mark_archive(db, rec)
        db.put("pending", None)
        return True
    return False


def transfer(db, drive, api, env, task):
    """Persist intent, verify each rename, then move only the same files."""
    source, target, group = task["parent"], task["target"], task["group"]
    a, left = drive.folder(source)
    b, right = drive.folder(target) if target else ([], [])
    check_paths(a, b, env)
    if task["root"] not in a:
        raise Stop("原始文件夹已移出监控范围。")
    before = {x["id"]: x for x in left}
    after = {x["id"]: x for x in right}
    ids = {x["id"] for x in group}
    names = {x["new"].casefold() for x in group}
    if len(names) != len(group) or any(
        z["name"].casefold() in names and z["id"] not in ids for z in left + right
    ):
        return False
    rename, move = [], []
    for x in group:
        fid, name = x["id"], x["new"]
        if (
            fid in after
            and fid not in before
            and after[fid]["name"] == name
            and after[fid]["size"] == x["size"]
        ):
            continue
        now = before.get(fid)
        if not now:
            if (
                fid == task["record"]["id"]
                and not ids.intersection(before)
                and confirm_fast_archive(db, api, task)
            ):
                return True
            raise Stop("文件位置未确认，请先核对整理历史和原目录。")
        if (
            now["folder"]
            or now["size"] != x["size"]
            or now["name"] not in (x["name"], name)
            or (now["name"] != name and now["stamp"] != x["stamp"])
        ):
            raise Stop("文件已变化，已停止操作，请核对后重新检测。")
        if now["name"] != name:
            rename.append((fid, name))
        move.append(fid)
    if move:
        api.ai_off()
        db.put("pending", task)
        if rename:
            drive.invoke("fs_rename", rename)
        fresh, left = drive.folder(source)
        seen = {x["id"]: x for x in left}
        if fresh != a or any(
            x["id"] not in seen
            or seen[x["id"]]["folder"]
            or seen[x["id"]]["name"] != x["new"]
            or seen[x["id"]]["size"] != x["size"]
            for x in group
            if x["id"] in move
        ):
            raise Stop("改名后文件信息或路径发生变化，未继续移动。")
        if not target:
            rec = task["record"]
            rec["sig"][3] = rec["new"]
            rec["undo"] = {"parent": source, "target": None,
                           "group": [{"id": x["id"], "from": x["name"],
                                      "to": x["new"]} for x in group]}
            remember(db, rec, "已原地改名")
            db.put("pending", None)
            return True
        fresh, right = drive.folder(target)
        check_paths(a, fresh, env)
        if fresh != b or any(
            z["name"].casefold() in names and z["id"] not in ids for z in right
        ):
            raise Stop("回送目录发生变化，请核对后重试。")
        task["dispatched"] = True
        task["record"].setdefault("sent", int(time.time()))
        db.put("pending", task)
        drive.invoke("fs_move", move, target)
        seen = {x["id"]: x for x in drive.folder(target)[1]}
        if any(
            x["id"] not in seen
            or seen[x["id"]]["name"] != x["new"]
            or seen[x["id"]]["size"] != x["size"]
            for x in group
        ):
            if (
                task["record"]["id"] not in seen
                and not ids.intersection(x["id"] for x in drive.folder(source)[1])
                and confirm_fast_archive(db, api, task)
            ):
                return True
            raise Stop("移动结果尚未确认，请检查入库结果，已保留进度。")
    task["record"]["undo"] = {"parent": source, "target": target,
                              "group": [{"id": x["id"], "from": x["name"],
                                         "to": x["new"]} for x in group]}
    remember(db, task["record"], "已回送")
    db.put("check_history_until", time.time() + 7 * 86400)
    db.put("pending", None)
    return True


def settings(db):
    cfg = db.get("cfg", {})
    if not cfg.get("manual_first"):
        cfg = {
            "source": cfg.get("source", ""),
            "target": cfg.get("target", ""),
            "in_place": True,
            "auto": False,
        }
    cfg.setdefault("template", "ttd")
    cfg.setdefault("template_tv", "")
    cfg.setdefault("template_movie", "")
    return cfg


def run_undo(params, db):
    """Reverse a recorded rename (and move-back) for one file group."""
    rec = db.get("file:" + str(db.get("undo_id", "")))
    undo = (rec or {}).get("undo")
    if not rec or not undo or rec["status"] not in ("已原地改名", "已回送"):
        db.put("manual_queue", None)
        return {"状态": "该记录无法撤销（已入库或无撤销信息）。"}
    api = TTD(params, db)
    api.ai_off()
    drive = Drive(api)
    where = undo["target"] or undo["parent"]
    _, entries = drive.folder(where)
    seen = {x["id"]: x for x in entries}
    for x in undo["group"]:
        now = seen.get(x["id"])
        if not now or now["folder"] or now["name"] != x["to"]:
            raise Stop("文件已变化，撤销已停止，请核对后重试。")
    db.put("manual_queue", None)
    drive.invoke("fs_rename", [(x["id"], x["from"]) for x in undo["group"]])
    if undo["target"]:
        drive.invoke("fs_move", [x["id"] for x in undo["group"]], undo["parent"])
    rec["sig"][3] = rec["name"]
    remember(db, rec, "已撤销", undo=None, new="")
    db.put("last", {"time": int(time.time()), "counts": {"撤销": 1},
                    "examples": [], "mode": "undo"})
    return {"撤销": 1}


def run_task(params, db):
    cfg = settings(db)
    mode = db.get("manual_queue")
    if mode in ("apply", "undo") and time.time() >= db.get("queued_until", 0):
        db.put("manual_queue", None)
        return {"状态": "排队已过期，请在页面重新确认。"}
    if mode == "undo":
        return run_undo(params, db)
    hours = int(params.get("hours", "6"))
    if hours not in (1, 3, 6, 12, 24):
        raise Stop("扫描间隔无效。")
    scheduled = not mode
    if scheduled:
        if not cfg.get("auto") or time.time() < db.get("due", 0):
            return {"状态": "未到扫描时间或未开启自动处理"}
        mode = "apply"
    started = int(time.time())
    if scheduled:
        db.put("due", started + hours * 3600 - 60)
    if mode == "apply":
        # Page-confirmed writes are consumed immediately; preview/check stay
        # queued until validation passes so a cooldown, an AI switch left on,
        # or a transient directory error cannot silently drop the task.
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
        cfg.get("template"), cfg.get("template_tv"), cfg.get("template_movie"),
    ]
    templates = templates_of(cfg)
    if write and target and (not env["targets"] or not env["archive"]):
        raise Stop("无法确认 TTD 扫描来源和归档目录，仅允许预览，不会移动。")
    pending = db.get("pending")
    if scheduled and pending:
        if (
            pending.get("dispatched")
            and pending["record"]["scope"] == scope
            and confirm_fast_archive(db, api, pending)
        ):
            return {"状态": "已核实上次移动成功入库"}
        raise Stop("有未完成的操作，请手动核实。")
    batch = db.get("batch") if write else secrets.token_hex(12)
    if not write:
        db.put("batch", batch)
    if pending and not write:
        raise Stop("上次操作中断，请先恢复任务或在任务管理中停止恢复。")
    if write:
        if scheduled and db.get("proven") != scope:
            raise Stop("目录或设置有变化，请先手动检测并完成一次处理。")
        if db.get("checked_scope") != scope:
            raise Stop("首次使用或目录、设置已变化，请重新预览。")
        api.ai_off()
    else:
        if db.get("checked_scope") != scope:
            db.put("trial", None)
        if db.get("proven") != scope:
            db.put("proven", None)
            if cfg.get("auto"):
                db.put("cfg", dict(cfg, auto=False))
        db.put("checked_scope", None)
    db.put("manual_queue", None)
    drive = Drive(api)
    path, files = drive.folder(root)
    dest, targets = drive.folder(target) if target else ([], [])
    check_paths(path, dest, env)
    count = {"扫描": 0, "预览": 0, "待确认": 0, "已回送": 0, "跳过": 0}
    if local:
        count[completed] = 0
    if write and not local and db.get("check_history_until", 0) > time.time():
        try:
            reconcile(api, db)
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
    candidates = []
    matched = {}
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
        for f, h in infer(entries, parts):
            fid = f["id"]
            old = db.get("file:" + fid, {})
            sig = [root, parent, parts, f["name"], f["size"]]
            same = sig == old.get("sig")
            candidates.append(
                (
                    old.get("updated", 0) if same else 0,
                    f,
                    h,
                    parts,
                    entries,
                    old,
                    sig,
                    same,
                )
            )
    # Prioritize never-seen files and then the oldest attempt, across directories.
    occupied_local = {}
    for _, f, h, parts, entries, old, sig, same in sorted(
        candidates, key=lambda x: x[0]
    ):
        fid, parent = f["id"], f["parent"]
        count["扫描"] += 1
        status = old.get("status")
        if local:
            occupied = occupied_local.setdefault(parent, set())
        if old.get("returned") or status in ("已回送", "已入库"):
            if status in ("已回送", "已入库"):
                if old.get("manual_batch") and old["manual_batch"] == db.get("trial"):
                    db.put("proven", None)
                    db.put("trial", None)
                    db.put("cfg", dict(cfg, auto=False))
                remember(
                    db,
                    old,
                    "再次退回 · 已暂停",
                    returned=True,
                    batch=batch,
                    scope=scope,
                    members=fingerprint(
                        related(f, f["name"], entries, params.get("subs", True), None)
                    ),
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
        locked = write and not scheduled
        if locked and (
            not same
            or not batch
            or old.get("batch") != batch
            or status not in ("已预览", "已指定")
            or old.get("scope") != scope
        ):
            count["跳过"] += 1
            continue
        original = old.get("original", old.get("name")) if same else None
        if same and local and status == "已原地改名":
            late = related(f, f["name"], entries, params.get("subs", True), original)
            if all(x["name"] == x["new"] for x in late):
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
            # Reserve room for search + fallback search + verify so the
                # 100-request cap skips files instead of aborting the scan.
                or api.count >= 97
            or (not manual and f["stamp"] and time.time() - f["stamp"] < 600)
        ):
            count["跳过"] += 1
            continue
        if not limits_loaded:
            api.limits()
            limits_loaded = True
        attempts += 1
        record = {
            "id": fid,
            "batch": batch if not scheduled else None,
            "original": original or f["name"],
            "sig": sig,
            "name": f["name"],
            "path": "/".join(parts),
            "hint": h,
            "scope": scope,
        }
        if locked:
            h = old["hint"]
            item = old["item"]
            record.update(hint=h, manual=old.get("manual", False))
        elif same and old.get("manual"):
            h = old["hint"]
            record.update(hint=h, manual=True)
            item = old["item"]
        else:
            mk = str(key(h))
            if mk not in matched:
                matched[mk] = match(api, db, h)
            item = matched[mk]
        new = output(f["name"], h, item, templates) if item else ""
        conf = confidence(h, item, bool(record.get("manual")))
        record.update(new=new, item=item, confidence=conf)
        group = related(f, new, entries, params.get("subs", True), original)
        record["members"] = fingerprint(group)
        if locked and (
            new != old.get("new") or record["members"] != old.get("members")
        ):
            remember(db, record, "待确认", reason="文件或字幕已变化，请重新检测")
            count["待确认"] += 1
            continue
        if scheduled and conf != "high":
            reason = "识别置信度不足，等待手动确认"
        elif not new:
            reason = "季集或名称存在歧义" if h["ambiguous"] else "缺少可靠匹配"
        elif len({x["new"].casefold() for x in group}) != len(group):
            reason = "字幕名称冲突"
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
            if locked:
                record["manual_batch"] = batch
                if not local:
                    db.put("trial", batch)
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
        api.ai_off(force=True)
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
    if action == "history":
        api = TTD(params, db, True)
        if db.get("cool", 0) > time.time():
            raise Stop("请求冷却中，请稍后检查。")
        task = db.get("pending")
        if (
            task
            and task.get("dispatched")
            and task["record"]["scope"][0] == api.base
            and confirm_fast_archive(db, api, task)
        ):
            return {"count": 1}
        return {"count": reconcile(api, db)}
    if action == "state":
        page = max(0, int(p.get("page", 0)))
        waiting = p.get("waiting")
        data = []
        total = 0
        has_selection = False
        scope = db.get("checked_scope")
        batch = db.get("batch")
        awaiting = 0
        eligible = 0
        plan = []
        stats = {"waiting": 0, "done": 0, "archived": 0}
        for r in db.records():
            if r["status"] in ("待确认", "再次退回 · 已暂停"):
                stats["waiting"] += 1
            elif r["status"] in ("已原地改名", "已回送"):
                stats["done"] += 1
            elif r["status"] == "已入库":
                stats["archived"] += 1
            if r.get("status") == "已回送" and r.get("scope") == scope:
                awaiting += 1
            if (
                r["status"] in ("已指定", "已预览")
                and r.get("scope") == scope
                and r.get("batch") == batch
            ):
                has_selection = True
                eligible += 1
                if len(plan) < 50:
                    plan.append({"id": r["id"], "name": r["name"],
                                 "path": r.get("path", ""), "new": r.get("new"),
                                 "confidence": r.get("confidence", "high")})
            if waiting and r["status"] not in ("待确认", "再次退回 · 已暂停"):
                continue
            if page * 20 <= total < (page + 1) * 20:
                data.append(
                    dict(
                        {"undoable": bool(r.get("undo")) and r["status"] in
                         ("已原地改名", "已回送")},
                        **{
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
                            "confidence",
                        )}
                    )
                )
            total += 1
        return {
            "config": cfg,
            "has_selection": has_selection,
            "awaiting": awaiting,
            "eligible": eligible,
            "ready": bool(
                db.get("checked_scope")
                and db.get("proven") == db.get("checked_scope")
                and not db.get("pending")
            ),
            "last": db.get("last"),
            "due": db.get("due"),
            "pending": bool(db.get("pending")),
            "queued": db.get("manual_queue"),
            "needs_history": bool(
                awaiting or (db.get("pending") or {}).get("dispatched")
            ),
            "presets": {k: {"label": v["label"], "tv": v["tv"],
                            "movie": v["movie"]} for k, v in PRESETS.items()},
            "stats": stats,
            "plan": plan,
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
            db.put("trial", None)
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
            db.put("trial", None)
            db.put("proven", None)
            db.put("manual_queue", None)
        preset = p.get("template", cfg.get("template", "ttd"))
        if preset not in (*PRESETS, "custom"):
            raise Stop("命名模板无效。")
        new["template"] = preset
        for k in ("template_tv", "template_movie"):
            v = str(p.get(k, cfg.get(k, "")) or "").strip()
            if len(v) > 200 or any(c in v for c in '/:*?"<>|'):
                raise Stop("自定义模板含非法字符或过长。")
            new[k] = v
        if any(new[k] != cfg.get(k, "") for k in
               ("template", "template_tv", "template_movie")):
            if p.get("auto") is True and cfg.get("auto"):
                raise Stop("切换命名模板时请先关闭自动处理，保存并重新检测。")
            db.put("checked_scope", None)
            db.put("proven", None)
        new["manual_first"] = True
        new["auto"] = p.get("auto") is True
        if not new["auto"] and cfg.get("auto"):
            db.put("manual_queue", None)
        if new["auto"] and (
            not db.get("checked_scope")
            or db.get("proven") != db.get("checked_scope")
            or db.get("pending")
        ):
            raise Stop("请先手动检测并成功处理一次，再开启自动处理。")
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
        db.put("queued_until", time.time() + 7200)
        return {"ok": True}
    if action == "undo":
        rec = db.get("file:" + cid(p.get("id")))
        if not rec or not rec.get("undo") or rec["status"] not in (
                "已原地改名", "已回送"):
            raise Stop("该记录无法撤销（已入库或无撤销信息）。")
        if db.get("manual_queue") or db.get("pending"):
            raise Stop("有任务排队或未完成，请先处理。")
        db.put("undo_id", rec["id"])
        db.put("manual_queue", "undo")
        db.put("queued_until", time.time() + 7200)
        return {"ok": True}
    if action in ("batch_ignore", "batch_reset"):
        ids = p.get("ids") or []
        if not isinstance(ids, list) or not 1 <= len(ids) <= 100:
            raise Stop("请选择要批量处理的文件。")
        n = 0
        for raw in ids:
            r = db.get("file:" + cid(raw))
            if r and r["status"] in ("待确认", "再次退回 · 已暂停", "已忽略"):
                remember(db, r, "已忽略" if action == "batch_ignore" else "待复查",
                         manual=False, reason="")
                n += 1
        return {"ok": True, "count": n}
    if action in ("ignore", "choose", "reset"):
        if db.get("manual_queue") == "apply":
            raise Stop("请先取消已提交的任务。")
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
                    r["name"], dict(r["hint"], season=s, episode=e), item,
                    templates_of(cfg)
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
                    new=output(other["name"], h, item, templates_of(cfg)),
                    confidence="high",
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
        preview_cfg = dict(cfg)
        for k in ("template", "template_tv", "template_movie"):
            if p.get(k):
                preview_cfg[k] = str(p[k])[:200]
        return {
            "title": h["title"],
            "new": output(name, h, item, templates_of(preview_cfg)) if item else "",
            "tmdb": item["id"] if item else "",
            "confidence": confidence(h, item),
            "hint": {k: h[k] for k in ("year", "season", "episode", "kind",
                                       "suffix", "ambiguous")},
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
