"""追更记录与状态判定（纯逻辑，无网络、无网盘访问）。

只服务本插件的 RSS 订阅与资源站订阅：把每轮检查整理成可筛选的时间线，
并提供缺集提前补查、完结判定、等待落地宽限与卡片徽标的判定函数。
不引入其他资源渠道，不涉及改名；转存后的改名入库交给整理增强等外部工具。
"""
import time
from datetime import datetime, timezone, timedelta

LOG_LIMIT = 300          # 追更记录最多保留条数（最新在前）
GAP_COOLDOWN = 1800      # 同一番剧同一缺口提前补查的冷却（秒）
LANDING_GRACE = 7200     # 已转存未入库存的等待落地宽限（秒）
FINISH_BUFFER = 86400    # 末集播出后满 24 小时才可自动停追
RESULTS = ("transferred", "attention", "none")
LABELS = {"transferred": "已转存", "attention": "需关注", "none": "无新集", "all": "全部"}
_ALIASES = {"已转存": "transferred", "转存": "transferred", "需关注": "attention",
            "关注": "attention", "异常": "attention", "失败": "attention",
            "无新集": "none", "无更新": "none", "全部": "all"}
_TZ = timezone(timedelta(hours=8))


def _eps(values):
    out = set()
    for v in values or ():
        if isinstance(v, bool):
            continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if 1 <= n <= 999:
            out.add(n)
    return sorted(out)


def _ts(value, end_of_day=False):
    """把 epoch / ISO 日期时间 / YYYY-MM-DD 转成 epoch；无法识别返回 None。

    只有日期时按北京时间处理；end_of_day=True 时取当日最后一秒，
    用于末集播出日这类只有日期精度的字段，避免提前判定。
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text) if float(text) > 0 else None
    except ValueError:
        pass
    try:
        if len(text) == 10:
            day = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=_TZ)
            return day.timestamp() + (86399 if end_of_day else 0)
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=_TZ)
        return moment.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def _stamp(at):
    return time.strftime("%m-%d %H:%M", time.gmtime(at + 28800)) if at else ""


def _date(at):
    return time.strftime("%Y-%m-%d", time.gmtime(at + 28800)) if at else ""


def compact_ranges(episodes):
    """[1,2,3,5] -> '1-3, 5'，用于徽标与记录文案。"""
    eps = _eps(episodes)
    parts, i = [], 0
    while i < len(eps):
        j = i
        while j + 1 < len(eps) and eps[j + 1] == eps[j] + 1:
            j += 1
        parts.append(str(eps[i]) if i == j else f"{eps[i]}-{eps[j]}")
        i = j + 1
    return ", ".join(parts)


def classify(record):
    """把一条记录归到 已转存 / 需关注 / 无新集。兼容旧 history 摘要形状。"""
    if not isinstance(record, dict):
        return "none"
    explicit = record.get("result") or record.get("status") or record.get("kind")
    result = _ALIASES.get(str(explicit).strip(), explicit if explicit in RESULTS else None)
    if record.get("errors") or record.get("holds"):
        return "attention"
    if result:
        return result
    if _eps(record.get("episodes")) or record.get("sent") or record.get("accepted"):
        return "transferred"
    text = str(record.get("note") or record.get("text") or "")
    if any(w in text for w in ("失败", "待核对", "异常", "超时", "未完成", "限流")):
        return "attention"
    if any(w in text for w in ("已受理", "已转存", "已提交")):
        return "transferred"
    return "none"


def make_record(now, sid="", name="", result="none", episodes=(), source="", note="", season=None):
    at = float(now)
    result = _ALIASES.get(str(result).strip(), result if result in RESULTS else classify(
        {"result": result, "episodes": episodes, "note": note}))
    return dict(at=at, time=_stamp(at), date=_date(at), sid=str(sid or ""),
                name=str(name or "")[:80], season=season if isinstance(season, int) else None,
                result=result, label=LABELS[result], episodes=_eps(episodes),
                source=str(source or "")[:40], note=str(note or "")[:200])


def normalize(raw):
    """旧数据兼容：新记录原样规整；旧 history 摘要转成一条记录；坏数据丢弃。"""
    if not isinstance(raw, dict) or not raw:
        return None
    at = _ts(raw.get("at") if raw.get("at") is not None else raw.get("ts"))
    name = raw.get("name") or ""
    note = raw.get("note") or ""
    if not name and raw.get("text"):
        # 旧摘要没有番剧名，把摘要放进备注，番剧名留空按「本轮检查」展示。
        note = note or str(raw["text"])
    record = make_record(at or 0, raw.get("sid", ""), name, classify(raw),
                         raw.get("episodes") or (), raw.get("source", ""), note,
                         raw.get("season"))
    if not at:
        record.update(at=0, time=str(raw.get("time") or "")[:16], date="")
    return record


def trim(log, limit=LOG_LIMIT):
    """规整已有记录（最新在前）并截断到上限。"""
    out = []
    for raw in log or ():
        record = normalize(raw)
        if record:
            out.append(record)
        if len(out) >= limit:
            break
    return out


def append_log(log, records, limit=LOG_LIMIT):
    """把本轮记录（按发生顺序）并入记录表，最新在前，最多保留 limit 条。"""
    fresh = [r for r in (normalize(x) for x in records or ()) if r]
    return (list(reversed(fresh)) + trim(log, limit))[:limit]


def _filter_name(value):
    name = _ALIASES.get(str(value or "all").strip(), value)
    return name if name in RESULTS + ("all",) else "all"


def filter_log(log, filter="all"):
    name = _filter_name(filter)
    rows = trim(log)
    return rows if name == "all" else [r for r in rows if r["result"] == name]


def counts(log):
    result = dict(all=0, transferred=0, attention=0, none=0)
    for record in trim(log):
        result["all"] += 1
        result[record["result"]] += 1
    return result


def timeline(log, filter="all", now=None, limit=LOG_LIMIT):
    """按日期、再按番剧分组的时间线；无新集的番剧组标记 compact 紧凑显示。"""
    now = time.time() if now is None else float(now)
    days, order = {}, []
    for record in filter_log(log, filter)[:limit]:
        date = record["date"] or "更早"
        if date not in days:
            label = date
            if date == _date(now):
                label = "今天"
            elif date == _date(now - 86400):
                label = "昨天"
            days[date] = dict(date=date, label=label, shows=[], _index={},
                              counts=dict(transferred=0, attention=0, none=0))
            order.append(date)
        day = days[date]
        day["counts"][record["result"]] += 1
        key = record["sid"] or record["name"] or "本轮检查"
        group = day["_index"].get(key)
        if group is None:
            group = dict(sid=record["sid"], name=record["name"] or "本轮检查",
                         season=record["season"], records=[],
                         counts=dict(transferred=0, attention=0, none=0))
            day["_index"][key] = group
            day["shows"].append(group)
        group["records"].append(record)
        group["counts"][record["result"]] += 1
    out = []
    for date in order:
        day = days[date]
        for group in day["shows"]:
            group["compact"] = group["counts"]["transferred"] == 0 and group["counts"]["attention"] == 0
        day.pop("_index")
        out.append(day)
    return out


def middle_gaps(inventory, missing=None, owned=(), ignored=(), waiting=()):
    """库存中间缺集：低于库存最新集、高于库存最早集，且不在库存/已拥有/忽略/等待落地中。"""
    have = set(_eps(inventory))
    if len(have) < 2:
        return []
    lo, hi = min(have), max(have)
    pool = set(_eps(missing)) if missing is not None else set(range(lo + 1, hi))
    skip = have | set(_eps(owned)) | set(_eps(ignored)) | set(_eps(waiting))
    return sorted(ep for ep in pool if lo < ep < hi and ep not in skip)


def gap_eligibility(show, now, cooldown=None):
    """未到期订阅能否因中间缺集提前补查。

    show 需含 verified（库存已核实）、inventory、missing（可选）、
    stop/unfollowed/archived（暂停）、finished/ended+total（完结）、
    waiting_landing（等待落地集，不算缺口）。cooldown 为该番上次提前补查
    的 {gaps, at} 记录：同一缺口 30 分钟内不重复触发，缺口变化可再触发。
    """
    show = show or {}
    now = float(now)
    waiting = show.get("waiting_landing") or show.get("waiting") or ()
    gaps = middle_gaps(show.get("inventory"), show.get("missing", show.get("gaps")),
                       show.get("owned", ()), show.get("ignored", ()), waiting)
    def verdict(eligible, reason, retry_at=None):
        return dict(eligible=eligible, gaps=gaps, reason=reason, retry_at=retry_at)
    if show.get("stop") or show.get("unfollowed") or show.get("archived") or show.get("paused"):
        return verdict(False, "paused")
    total = show.get("total") or 0
    have = set(_eps(show.get("inventory"))) | set(_eps(show.get("owned")))
    if show.get("finished") or (show.get("ended") and total and set(range(1, total + 1)) <= have):
        return verdict(False, "finished")
    if not show.get("verified"):
        return verdict(False, "unverified")
    if len(set(_eps(show.get("inventory")))) < 2:
        return verdict(False, "no_inventory")
    if not gaps:
        return verdict(False, "no_gap")
    if isinstance(cooldown, dict) and _eps(cooldown.get("gaps")) == gaps:
        at = _ts(cooldown.get("at")) or 0
        if now - at < GAP_COOLDOWN:
            return verdict(False, "cooldown", at + GAP_COOLDOWN)
    return verdict(True, "ok")


def mark_cooldown(state, sid, gaps, now):
    """把提前补查冷却写入 state 的 chase_cooldown 映射，并清理过期项。"""
    state = state if isinstance(state, dict) else {}
    now = float(now)
    for key in [k for k, v in state.items()
                if not isinstance(v, dict) or now - (_ts(v.get("at")) or 0) > 7 * 86400]:
        state.pop(key, None)
    state[str(sid)] = dict(gaps=_eps(gaps), at=now)
    return state


def landing(sent_at, inventory, now, grace=LANDING_GRACE):
    """等待落地判定：已转存但未入库存的集，宽限内算等待落地，超宽限挂回缺口。

    sent_at 为 {集号: 转存时间}；无时间戳的旧记录按超宽限处理。
    """
    have = set(_eps(inventory))
    now = float(now)
    waiting, overdue = [], []
    items = sent_at.items() if isinstance(sent_at, dict) else (
        (row.get("ep"), row.get("at")) if isinstance(row, dict) else row
        for row in sent_at or ())
    for ep, at in items:
        eps = _eps([ep])
        if not eps or eps[0] in have:
            continue
        stamp = _ts(at)
        if stamp is not None and now - stamp < grace:
            waiting.append(eps[0])
        else:
            overdue.append(eps[0])
    return dict(waiting=sorted(set(waiting)), overdue=sorted(set(overdue)))


def _have(show):
    return (set(_eps(show.get("inventory"))) | set(_eps(show.get("owned")))
            | set(_eps(show.get("confirmed"))))


def finish_state(show, now, buffer=FINISH_BUFFER):
    """完结判定：总集数已知、已收齐、末集播出满 24 小时才可自动停追。

    总集数比上次判完结时变大且尚未收齐新总集数时返回 resumed（恢复追更）。
    末集播出时间未知时不阻拦既有 auto_stop 语义（air_unknown=True）。
    """
    show = show or {}
    now = float(now)
    total = show.get("total") if isinstance(show.get("total"), int) else 0
    previous = show.get("chase_finished_total") or 0
    have = _have(show)
    collected = bool(total and set(range(1, total + 1)) <= have)
    nxt = show.get("next_air")
    if total and isinstance(nxt, (list, tuple)) and len(nxt) > 1 and isinstance(nxt[1], int) \
            and nxt[1] > total:
        collected = False  # 还有总集数之外的下一集排期，总集数已过时
    if previous and total > previous and not collected:
        return dict(state="resumed", can_stop=False, total=total, previous=previous)
    if not total:
        return dict(state="tracking", can_stop=False, total=0, reason="total_unknown")
    if not collected:
        return dict(state="tracking", can_stop=False, total=total,
                    missing=sorted(set(range(1, total + 1)) - have))
    last_air = None
    for key in ("last_air_at", "last_air", "final_airdate", "air_end"):
        if show.get(key):
            last_air = _ts(show[key], end_of_day=isinstance(show[key], str) and len(show[key]) == 10)
            if last_air:
                break
    if last_air and now - last_air < buffer:
        return dict(state="collected_waiting", can_stop=False, total=total,
                    retry_at=last_air + buffer)
    return dict(state="finished", can_stop=True, total=total, air_unknown=not last_air)


def apply_finish(show, now):
    """把完结判定结果写回 show 的标记；不触碰手动暂停（stop/unfollowed）。

    调用方只应在库存已核实（或关闭库存核对）时调用，避免库存暂时不可见
    时误清完结标记。返回 finish_state 结果，can_stop 供 auto_stop 门控。
    """
    result = finish_state(show, now)
    if result["state"] == "finished":
        show["chase_finished_total"] = result["total"]
        show.setdefault("chase_finished_at", float(now))
    elif result["state"] in ("resumed", "collected_waiting"):
        show.pop("chase_finished_total", None)
        show.pop("chase_finished_at", None)
    elif result["state"] == "tracking" and show.get("chase_finished_total") \
            and result.get("total") and result["total"] <= show["chase_finished_total"]:
        # 库存回退导致不再收齐：撤销完结标记，恢复追更。
        show.pop("chase_finished_total", None)
        show.pop("chase_finished_at", None)
        result = dict(result, state="resumed")
    return result


def card_badges(show, now=None, next_check=None):
    """卡片徽标数据：进度/总集、下次检查、缺口集、等待落地集与展示标签。"""
    show = show or {}
    now = time.time() if now is None else float(now)
    total = show.get("total") if isinstance(show.get("total"), int) and show["total"] > 0 else 0
    have = _have(show)
    progress = len([ep for ep in have if not total or ep <= total])
    waiting = _eps(show.get("waiting_landing") or show.get("waitingLanding") or ())
    gaps = [ep for ep in _eps(show.get("gaps") or show.get("stockGaps") or show.get("missing"))
            if ep not in waiting and ep not in have]
    when = _ts(next_check if next_check is not None
               else show.get("next_check") or show.get("nextCheck"))
    finish = finish_state(show, now) if total else dict(state="tracking", can_stop=False)
    labels = [f"进度 {progress}/{total}" if total else f"进度 {progress}/?"]
    if gaps:
        labels.append("缺第 " + compact_ranges(gaps) + " 集")
    if waiting:
        labels.append("等待落地第 " + compact_ranges(waiting) + " 集")
    if finish["state"] == "collected_waiting":
        labels.append("已集齐，待确认完结")
    elif finish["state"] == "finished":
        labels.append("已完结")
    if when:
        labels.append("下次检查 " + _stamp(when) if when > now else "下次检查 待心跳")
    return dict(progress=progress, total=total or None,
                progress_label=f"{progress}/{total}" if total else f"{progress}/?",
                gaps=gaps, waiting_landing=waiting, next_check=when,
                finish=finish["state"], labels=labels)
