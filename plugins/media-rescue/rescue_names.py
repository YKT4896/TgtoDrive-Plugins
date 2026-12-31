import re
import unicodedata
from collections import Counter
from pathlib import PurePath

VIDEO = {
    ".mp4",
    ".mkv",
    ".ts",
    ".m2ts",
    ".avi",
    ".mov",
    ".wmv",
    ".rmvb",
    ".m4v",
    ".flv",
    ".webm",
    ".mpg",
    ".mpeg",
}
NUM = r"[\d零一二三四五六七八九十百两]+"
SEASON = re.compile(
    rf"第({NUM})季|(?<![a-z])(?:s|season)[ ._-]*(\d{{1,2}})(?!\d)", re.IGNORECASE
)
EP = re.compile(
    rf"第({NUM})[集话]|(?<![a-z])(?:ep|episode|e)[ ._-]*(\d{{1,4}})(?!\d)",
    re.IGNORECASE,
)
SPEC = re.compile(
    r"(?i)(?<![a-z0-9])(?:2160p|1080[pi]|720p|576p|480p|4k|8k|web[ .-]?dl|webrip|blu[ .-]?ray|remux|hdr10\+?|hdr|dv|dovi|dolby|hevc|avc|x26[45]|h\.?26[45]|av1|atmos|dts|truehd|aac|flac|opus|ddp|eac3|ac3|sdr|uhd|导演剪辑版|加长版|extended)(?![a-z0-9])"
)
YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
ID = re.compile(r"(?i)tmdb(?:id)?[ =:_-]*(\d+)")
GENERIC = {
    "国产剧", "电视剧", "电影", "动漫", "国漫", "日漫", "美剧", "韩剧", "日剧",
    "港剧", "台剧", "英剧", "泰剧", "综艺", "纪录片", "未识别", "版本", "待整理",
    "115闪推", "闪推", "新建文件夹", "下载", "网盘", "中字", "双语", "内嵌",
    "外挂", "高清", "超高清", "蓝光", "国语", "粤语", "简体", "繁体", "字幕",
}
LANG = {"gb", "big5", "cht", "chs", "sc", "tc", "jp", "jpn", "en", "eng", "cn", "tw", "hans", "hant"}


def number(m):
    if not m:
        return 0
    s = next(x for x in m.groups() if x)
    if s.isdecimal():
        return int(s)
    total = n = 0
    for c in s.replace("两", "二"):
        if c in "百十":
            total += (n or 1) * (100 if c == "百" else 10)
            n = 0
        elif c in "零一二三四五六七八九":
            n = "零一二三四五六七八九".index(c)
        else:
            return 0
    return total + n


def norm(s):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", s).casefold())


def parse(name, parents):
    raw = PurePath(name).stem
    raw = re.sub(r"(?i)\[(?:www\.|https?://|广告)[^\]]*\]|【[^】]*】", "", raw)
    # Bracket groups in release names carry group/category/title/year/episode/spec
    # tags, e.g. [GM-Team][国漫][仙逆][2023][114][AVC][GB][1080P]. Keep them
    # out of the main text so a leading [4K] or [1080p] cannot swallow the title.
    brackets = [a or b for a, b in re.findall(r"\[([^\]]*)\]|【([^】]*)】", raw)]
    main = re.sub(r"\[[^\]]*\]|【[^】]*】", " ", raw)
    tags = SPEC.search(main)
    suffix = main[tags.start() :].strip() if tags else ""
    for content in brackets:
        for token in SPEC.findall(content):
            if token.casefold() not in suffix.casefold():
                suffix = (suffix + " " + token).strip()
    suffix = re.sub(r"[\[\]【】]", " ", suffix)
    suffix = re.sub(r"\s+", " ", suffix).strip(" .-")
    title, year, mid, season, episode = "", "", "", 0, 0
    ambiguous = bool(
        re.search(
            r"(?i)花絮|预告|sample|trailer|特典|[Ee]\d+[-~]E?\d+|第\d+[-~]\d+集", raw
        )
    )
    for i, text in enumerate([main, *reversed(parents)]):
        s = unicodedata.normalize("NFKC", text)
        s = re.sub(r"【[^】]*】|\[(?:[^\]]*字幕组|[^\]]*广告|www\.[^\]]*)\]", " ", s)
        ids = ID.search(s)
        if ids:
            mid = mid or ids[1]
        s = ID.sub(" ", s)
        sm = SEASON.search(s)
        if sm:
            season = season or number(sm)
            ambiguous |= not number(sm)
        if not i:
            eps = {number(m) for m in EP.finditer(s)} - {0}
            episode = next(iter(eps)) if eps else 0
            # S01E250.第250集 repeats one episode; only distinct numbers clash.
            ambiguous |= len(eps) > 1
        s = EP.sub(" ", SEASON.sub(" ", s))
        m = SPEC.search(s)
        if m:
            s = s[: m.start()]
        if not i and not episode:
            # Anime style trailing episode: 吞噬星空 - 243 / 葬送的芙莉莲 - 28
            dash = re.search(r"[-–—]\s*(\d{1,4})\s*$", s)
            if dash and s[: dash.start()].strip() and not 1900 <= int(dash[1]) <= 2099:
                episode = int(dash[1])
                s = s[: dash.start()]
        y = YEAR.search(s)
        if y:
            year = year or y[0]
            s = YEAR.sub(" ", s)
        s = re.sub(r"[\[\]{}()_.-]", " ", s).strip()
        if not i and not episode:
            e = re.fullmatch(r"(?:(.*?)\s+)?(\d{1,3})", s)
            if e and (not e[1] or sm):
                episode, s = int(e[2]), e[1] or ""
        if not title and norm(s) and s not in GENERIC and norm(s) not in {
            norm(g) for g in GENERIC
        }:
            title = re.sub(r"\s+", " ", s)
        if title and (not episode or season or i >= 2):
            break
    if brackets:
        for content in brackets:
            text = unicodedata.normalize("NFKC", content).strip()
            if not year and YEAR.fullmatch(text):
                year = text
            if not season:
                sm = SEASON.search(text)
                if sm:
                    season = number(sm)
            if not episode:
                em = EP.search(text)
                if em:
                    episode = number(em)
                elif re.fullmatch(r"\d{1,4}", text) and not (
                    1900 <= int(text) <= 2099
                    or int(text) in (480, 576, 720, 1080, 2160)
                ):
                    episode = int(text)
        if not title:
            candidates = [
                unicodedata.normalize("NFKC", c).strip()
                for c in brackets
                if norm(c)
                and c.strip() not in GENERIC
                and c.strip().casefold() not in LANG
                and not SPEC.fullmatch(c.strip())
                and not re.fullmatch(r"\d+", c.strip())
                and "字幕" not in c
            ]
            cjk = [c for c in candidates if re.search(r"[\u4e00-\u9fff]", c)]
            if cjk:
                title = cjk[0]
            elif len(candidates) > 1:
                # First bracket is usually the release group, e.g. [GM-Team].
                title = max(candidates[1:], key=len)
    # Mixed names like "Swallowed Star 吞噬星空 Tunshi Xingkong": the Chinese
    # segment is the searchable title; keep short forms like X战警 untouched.
    runs = re.findall(r"[\u4e00-\u9fff]{2,}", title)
    if runs and len(re.findall(r"[A-Za-z]{3,}", title)) >= 2:
        title = max(runs, key=len)
    title = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", title)
    title = re.sub("超高清$", "", title).rstrip()
    title = re.sub(r"(?<=[\u4e00-\u9fff])\s*II$", "2", title)
    if episode:
        seasons = {number(m) for text in [raw, *parents] for m in SEASON.finditer(text)}
        ambiguous |= len(seasons) > 1 or 0 in seasons
        # A trailing number can denote either a sequel or a season.
        ambiguous |= not seasons and bool(re.search(r"[\u4e00-\u9fff][2-9]$", title))
    return {
        "title": title,
        "year": year,
        "mid": mid,
        "season": season or (1 if episode else 0),
        "episode": episode,
        "kind": "tv" if episode or season else "movie",
        "suffix": suffix,
        "ambiguous": ambiguous or bool(season and not episode),
    }


def infer(files, parents):
    video = [
        x
        for x in files
        if not x["folder"] and PurePath(x["name"]).suffix.lower() in VIDEO
    ]
    hints = [parse(x["name"], parents) for x in video]
    siblings = [parse(x["name"], []) for x in video]
    known = Counter(
        (h["title"], h["season"]) for h in siblings if h["title"] and h["episode"]
    )
    if len(known) == 1 and sum(known.values()) >= 2:
        title, season = next(iter(known))
        for h, single, entry in zip(hints, siblings, video):
            if single["episode"] and not single["title"]:
                if (
                    (SEASON.search(entry["name"]) and h["season"] != season)
                    or (h["title"] and norm(h["title"]) != norm(title))
                    or (h["season"] > 1 and h["season"] != season)
                ):
                    h["ambiguous"] = True
                else:
                    h.update(title=title, season=season)
    return zip(video, hints)


def key(h):
    return norm(h["title"]), h["year"], h["kind"], h["season"], h["mid"]


def match(api, db, h):
    if (
        h["ambiguous"]
        or not norm(h["title"])
        or (h["kind"] == "tv" and not h["episode"])
    ):
        return None
    saved = db.get("alias:" + str(key(h)))
    if saved:
        return saved
    hits = api.search(h["title"], h["kind"])
    if (
        not hits
        and h["kind"] == "tv"
        and h["season"] > 1
        and h["title"].endswith(str(h["season"]))
    ):
        base = h["title"][: -len(str(h["season"]))].strip()
        if base:
            h = dict(h, title=base)
            hits = api.search(base, "tv")
    titled = {
        v["id"]: v
        for v in hits
        if (
            v["id"] == h["mid"]
            if h["mid"]
            else norm(h["title"]) in (norm(v["title"]), norm(v["original"]))
        )
    }
    exact = {
        i: v for i, v in titled.items() if not h["year"] or v["year"] == h["year"]
    }
    if len(exact) == 1:
        return next(iter(exact.values()))
    # A later season is often named with its own year (庆余年 2024 S02) while
    # TMDB keeps the first-air year; a lone title/id hit is still unambiguous.
    if not exact and len(titled) == 1 and (h["mid"] or h["kind"] == "tv"):
        return next(iter(titled.values()))


def output(name, h, item):
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", item["title"]).strip(" .")
    if not title:
        return ""
    result = f"{title} ({item['year']})"
    if item["kind"] == "tv":
        result += f" S{h['season']:02d}E{h['episode']:02d}"
    if h["suffix"]:
        result += " " + h["suffix"]
    result += PurePath(name).suffix
    if len(result.encode()) <= 240 and not re.search(r'[\\/:*?"<>|\x00-\x1f]', result):
        return result
    return ""


def bundle(file, new, files, subs):
    group = [dict(file, new=new)]
    if (
        subs
        and sum(
            PurePath(x["name"]).stem.casefold()
            == PurePath(file["name"]).stem.casefold()
            and PurePath(x["name"]).suffix.lower() in VIDEO
            for x in files
        )
        == 1
    ):
        stem = re.escape(PurePath(file["name"]).stem)
        for x in files:
            m = re.fullmatch(
                stem
                + r"((?:[._-](?:zh|zho|chi|chs|cht|cn|tw|hans|hant|en|eng|jpn|ja|kor|ko|sc|tc|简体|繁体|forced|default|sdh))*\.(?:ass|ssa|srt|vtt|sup))",
                x["name"],
                re.IGNORECASE,
            )
            if m and not x["folder"]:
                group.append(dict(x, new=PurePath(new).stem + m[1]))
    return group


def related(video, new, entries, subs, previous):
    """An earlier basename can identify late subtitles only if nobody else owns it."""
    result = bundle(video, new, entries, subs)
    if subs and previous and previous != video["name"]:
        stem = PurePath(previous).stem.casefold()
        if not any(
            not x["folder"]
            and PurePath(x["name"]).suffix.lower() in VIDEO
            and PurePath(x["name"]).stem.casefold() == stem
            for x in entries
        ):
            alias = dict(video, name=previous)
            additional = bundle(alias, new, [*entries, alias], True)[1:]
            result.extend(
                x for x in additional if x["id"] not in {y["id"] for y in result}
            )
    return result
