"""Only documented TTD routes. Generic responses are checked before use."""

import json
import re
import time
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from io import StringIO
from urllib import error, parse, request


def epoch(value):
    text = str(value)
    if text.isdecimal():
        stamp = int(text)
        return stamp // 1000 if stamp > 10**12 else stamp
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
        return int(dt.timestamp())
    except (ValueError, OverflowError, OSError):
        return 0


class Stop(RuntimeError):
    pass


def cid(x, root=False):
    s = str(x)
    if not re.fullmatch(r"[1-9]\d{0,31}", s) and not (root and s == "0"):
        raise Stop("目录或文件 ID 无效，请重新选择。")
    return s


def rows(data, *keys):
    if isinstance(data, dict):
        data = next((data[k] for k in keys if isinstance(data.get(k), list)), None)
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise Stop("TTD 列表结构不兼容，请检查版本。")
    return data


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class TTD:
    def __init__(self, params, store, page=False):
        self.base = params.get("base", "http://127.0.0.1:12366").strip().rstrip("/")
        self.token = params.get("token", "").strip()
        u = parse.urlsplit(self.base)
        if not self.token:
            raise Stop("请先在插件设置保存 OpenAPI Token。")
        if (
            not u.hostname
            or u.username
            or u.query
            or u.fragment
            or not (
                u.scheme == "https"
                or u.scheme == "http"
                and u.hostname in ("localhost", "127.0.0.1", "::1")
            )
        ):
            raise Stop("请使用本机地址或受信任的 HTTPS 服务。")
        self.db, self.page = store, page
        self.count = 0
        self.gap = 2
        self.http = request.build_opener(request.ProxyHandler({}), NoRedirect)

    def call(self, path, query=None, body=None):
        url = self.base + "/api/" + path
        if query:
            url += "?" + parse.urlencode(query)
        req = request.Request(
            url,
            None if body is None else json.dumps(body).encode(),
            {
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/json",
            },
        )
        for attempt in range(1 if self.page or body is not None else 3):
            try:
                with self.http.open(req, timeout=5 if self.page else 12) as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("success") is False:
                    raise Stop("TTD 拒绝请求：" + path)
                return data.get("data", data) if isinstance(data, dict) else data
            except error.HTTPError as exc:
                if exc.code == 429:
                    retry = exc.headers.get("Retry-After", "")
                    until = time.time() + 900
                    try:
                        until = (
                            time.time() + int(retry)
                            if retry.isdigit()
                            else parsedate_to_datetime(retry).timestamp()
                        )
                    except (TypeError, ValueError, OverflowError):
                        pass
                    self.db.put("cool", max(until, time.time() + 60))
                    raise Stop("请求受限，已暂停并记录冷却时间。") from None
                if exc.code < 500:
                    raise Stop(
                        f"TTD {path} 返回 {exc.code}，请检查授权或功能模式。"
                    ) from None
            except (OSError, ValueError):
                pass
            if attempt < 2 and not self.page and body is None:
                delay = 2**attempt
                if path.endswith("search-tmdb"):
                    if self.count >= 100 or self.gap > 15:
                        break
                    self.count += 1
                    delay = max(delay, self.gap)
                    self.db.put("next", time.time() + delay + self.gap)
                time.sleep(delay)
        raise Stop("TTD 暂不可用：" + path)

    def folders(self, parent):
        data = self.call(
            "directory-selector/list",
            {"provider": "115", "parent_id": cid(parent, True)},
        )
        return [
            {
                "id": cid(x.get("id") or x.get("cid") or x.get("folder_id")),
                "name": str(
                    x.get("name") or x.get("folder_name") or x.get("label") or ""
                )[:200],
            }
            for x in rows(data, "items", "folders", "directories", "list")
        ]

    def ai_off(self, force=False):
        if not force and time.monotonic() < getattr(self, "ai_until", 0):
            return
        v = self.call("ai-media-parser/config")
        if isinstance(v, dict):
            v = v.get("config", v)
        if not isinstance(v, dict) or str(v.get("enabled", "")).lower() not in (
            "false",
            "0",
        ):
            raise Stop("未确认 TTD 影视 AI 已关闭，暂停写入。请检查原生设置。")
        self.ai_until = time.monotonic() + 5

    def limits(self):
        data = self.call("toolbox/tmdb/config")
        cfg = data.get("config", data) if isinstance(data, dict) else {}
        if not isinstance(cfg, dict):
            cfg = {}
        for k, v in cfg.items():
            k = k.lower().removeprefix("env_").removeprefix("tmdb_")
            if k in (
                "request_interval",
                "request_interval_seconds",
                "request_interval_ms",
                "min_interval",
            ) and re.fullmatch(r"\d+(\.\d+)?", str(v)):
                self.gap = max(self.gap, float(v) / (1000 if k.endswith("_ms") else 1))

    def meta(self, path, query=None, body=None):
        if self.count >= 100:
            raise Stop("本轮已达 100 次元数据请求，剩余项目下轮继续。")
        # A 429 cooldown is not worth sleeping through; a configured request
        # interval (next) can exceed two minutes and waiting is correct for a
        # background run, aborting would stall every round.
        if self.db.get("cool", 0) - time.time() > (3 if self.page else 120):
            raise Stop("请求冷却中，请稍后再试。")
        delay = max(self.db.get("cool", 0), self.db.get("next", 0)) - time.time()
        if delay > (3 if self.page else 900):
            raise Stop("请求冷却中，请稍后再试。")
        if delay > 0:
            time.sleep(delay)
        if path.endswith("recognize-test"):
            self.ai_off(force=True)
        self.count += 1
        self.db.put("next", time.time() + self.gap)
        return self.call(path, query, body)

    def search(self, title, kind):
        cache = "search:" + json.dumps([self.base, title.casefold(), kind])
        prior = self.db.get(cache)
        if prior and prior[0] > time.time():
            return prior[1]
        data = self.meta(
            "tmdb-regex-rules/search-tmdb", {"query": title, "type": kind, "page": 1}
        )
        result = []
        for x in rows(data, "items", "results", "list"):
            name = x.get("title") or x.get("name")
            year = str(
                x.get("year") or x.get("release_date") or x.get("first_air_date") or ""
            )[:4]
            typ = str(x.get("media_type") or x.get("type") or kind).lower()
            if name and typ == kind and year.isdigit() and len(year) == 4:
                result.append(
                    {
                        "title": str(name).strip(),
                        "year": year,
                        "kind": typ,
                        "id": cid(x.get("tmdb_id") or x.get("id")),
                        "original": str(
                            x.get("original_title") or x.get("original_name") or ""
                        ),
                    }
                )
        self.db.put(cache, [time.time() + (30 if result else 1) * 86400, result[:20]])
        return result[:20]

    def archived(self, only=None):
        # Use only exact file IDs with an explicit successful outcome.
        data = self.call("organize-history", {"source": "115", "page": 1, "limit": 100})
        for row in rows(data, "items", "records", "list", "rows"):
            fid = str(row.get("file_id") or row.get("fid") or "")
            if not fid.isdecimal() or str(row.get("status", "")).lower() not in (
                "success",
                "已入库",
                "整理成功",
            ):
                continue
            rec = only if only is not None else self.db.get("file:" + fid)
            if (
                not rec
                or rec["id"] != fid
                or (only is None and rec.get("status") != "已回送")
            ):
                continue
            if not rec.get("scope") or rec["scope"][0] != self.base:
                continue
            if row.get("tmdb_id") and str(row["tmdb_id"]) != rec["item"]["id"]:
                continue
            timestamp = str(row.get("timestamp") or row.get("created_at") or "")
            t = epoch(timestamp)
            hint = rec.get("hint", {})
            if any(
                row.get(k) is not None and str(row[k]) != str(hint.get(k))
                for k in ("season", "episode")
                if hint.get(k)
            ):
                continue
            if (
                rec.get("sent", rec.get("updated", time.time() + 61))
                <= t
                <= time.time() + 60
            ):
                yield rec

    def verify(self, name, item, season, episode):
        data = self.meta(
            "organize-history/recognize-test", body={"source": "115", "name": name}
        )
        info = data.get("result", data) if isinstance(data, dict) else None
        if (
            not isinstance(info, dict)
            or info.get("recognized") is False
            or info.get("upstream_failure")
        ):
            return False
        return (
            str(info.get("tmdb_id")) == item["id"]
            and str(info.get("media_type", "")).lower() == item["kind"]
            and (
                not episode
                or (
                    str(info.get("season")) == str(season)
                    and str(info.get("episode")) == str(episode)
                )
            )
        )


def directories(data):
    # TTD exports grouped fields. Never persist or return the full environment.
    found = {"source": set(), "targets": set(), "archive": set(), "switch": set()}

    def visit(obj, group=""):
        if isinstance(obj, list):
            for x in obj:
                visit(x, group)
        if not isinstance(obj, dict):
            return
        heading = str(obj.get("title") or obj.get("group") or obj.get("name") or "")
        group += " " + heading
        label = obj.get("label") or obj.get("name") or obj.get("key")
        if label and "value" in obj:
            field(str(label), obj["value"], group + " " + str(obj.get("key", "")))
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                visit(v, group + " " + k)
            else:
                field(k, v, group)

    def field(k, v, group):
        tag = (group + " " + k).upper()
        if "115" not in tag or re.search("音乐|MUSIC|STRM|123网盘|天翼|光鸭", tag):
            return
        k = k.upper()
        if re.search("未识别|UNRECOGNIZED|UNMATCHED|UNIDENTIFIED", k):
            typ = "switch" if re.search("启用|ENABLE", k) else "source"
        elif re.search(
            "扫描来源目录|扫描源目录|整理源目录|SOURCE_FOLDER_IDS?|SOURCE_CIDS?", k
        ):
            typ = "targets"
        elif re.search("归档目录|整理目标目录|TARGET_FOLDER_ID|TARGET_CID", k):
            typ = "archive"
        else:
            return
        if typ == "switch":
            found[typ].add(str(v).lower())
        elif re.fullmatch(r"[\d,，\s;]+", str(v)):
            ids = re.split(r"[,，\s;]+", str(v).strip())
            if all(re.fullmatch(r"[1-9]\d{0,31}", x) for x in ids):
                found[typ].update(ids)

    visit(data)
    enabled = found["switch"] in ({"1"}, {"true"})
    return {
        "source": next(iter(found["source"]))
        if enabled and len(found["source"]) == 1
        else "",
        "targets": sorted(found["targets"]),
        "archive": sorted(found["archive"]),
    }


class Drive:
    def __init__(self, api):
        from p115client import P115Client

        cookie = api.call("115/openapi-cookie", body={})["cookie"]
        if not isinstance(cookie, str) or "=" not in cookie:
            raise Stop("115 授权不可用。")
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            self.client = P115Client(cookie)
        self.last = 0

    def invoke(self, method, *args):
        time.sleep(max(0, self.last + 1 - time.monotonic()))
        self.last = time.monotonic()
        try:
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                data = getattr(self.client, method)(*args, timeout=12)
            if data.get("state") in (True, 1):
                return data
        except Exception:  # noqa: BLE001 - SDK exceptions may contain credentials
            raise Stop("115 通信异常，已停止。下轮先复核文件位置。") from None
        raise Stop("115 操作未确认，已停止。下轮先复核文件位置。")

    def folder(self, parent):
        files, offset = [], 0
        while True:
            data = self.invoke(
                "fs_files",
                {"cid": cid(parent), "cur": 1, "limit": 500, "offset": offset},
            )
            path = [str(p["cid"]) for p in data["path"]]
            if (
                not path
                or path[-1] != parent
                or int(data.get("offset", offset)) != offset
            ):
                raise Stop("115 返回目录不一致，请检查目录是否存在。")
            for x in data["data"]:
                folder = not x.get("fid")
                if str(x["pid" if folder else "cid"]) != parent:
                    raise Stop("文件目录发生变化，暂停操作。")
                files.append(
                    {
                        "id": cid(x["cid" if folder else "fid"]),
                        "name": x["n"],
                        "folder": folder,
                        "parent": parent,
                        "size": str(x.get("s", "")),
                        "stamp": epoch(x.get("t")) or epoch(x.get("te")),
                    }
                )
            offset = len(files)
            if offset == int(data["count"]):
                if len({x["id"] for x in files}) != offset:
                    raise Stop("目录分页发生变化，请重试。")
                return path, files
            if not data["data"] or offset > int(data["count"]):
                raise Stop("读取目录不完整，已暂停。")
