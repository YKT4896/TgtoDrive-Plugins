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
}
NUM = r"[\d零一二三四五六七八九十百两]+"
SEASON = re.compile(
    rf"第({NUM})季|(?<![a-z])(?:s|season)[ ._-]*(\d{{1,2}})(?!\d)", re.IGNORECASE
)
EP = re.compile(
    rf"第({NUM})[集话]|(?:e|ep|episode)[ ._-]*(\d{{1,4}})(?!\d)", re.IGNORECASE
)
SPEC = re.compile(
    r"(?i)(?<![a-z0-9])(?:2160p|1080[pi]|720p|4k|8k|web[ .-]?dl|webrip|blu[ .-]?ray|remux|hdr10\+?|hdr|dv|dovi|dolby|hevc|x26[45]|h\.?26[45]|av1|atmos|dts|truehd|aac|uhd|导演剪辑版|加长版|extended)(?![a-z0-9])"
)
YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
ID = re.compile(r"(?i)tmdb(?:id)?[ =:_-]*(\d+)")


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
    tags = SPEC.search(raw)
    suffix = raw[tags.start() :].strip() if tags else ""
    title, year, mid, season, episode = "", "", "", 0, 0
    ambiguous = bool(
        re.search(
            r"(?i)花絮|预告|sample|trailer|特典|[Ee]\d+[-~]E?\d+|第\d+[-~]\d+集", raw
        )
    )
    for i, text in enumerate([raw, *reversed(parents)]):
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
            episode = number(EP.search(s))
            ambiguous |= len(EP.findall(s)) > 1
        s = EP.sub(" ", SEASON.sub(" ", s))
        m = SPEC.search(s)
        if m:
            s = s[: m.start()]
        y = YEAR.search(s)
        if y:
            year = year or y[0]
            s = YEAR.sub(" ", s)
        s = re.sub(r"[\[\]{}()_.-]", " ", s).strip()
        if not i and not episode:
            e = re.fullmatch(r"(?:(.*?)\s+)?(\d{1,3})", s)
            if e and (not e[1] or sm):
                episode, s = int(e[2]), e[1] or ""
        if (
            not title
            and norm(s)
            and s
            not in ("国产剧", "电视剧", "电影", "动漫", "未识别", "版本", "待整理")
        ):
            title = re.sub(r"\s+", " ", s)
        if title and (not episode or season or i >= 2):
            break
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
    exact = {
        v["id"]: v
        for v in hits
        if (
            v["id"] == h["mid"]
            if h["mid"]
            else norm(h["title"]) in (norm(v["title"]), norm(v["original"]))
        )
        and (not h["year"] or v["year"] == h["year"])
    }
    if len(exact) == 1:
        return next(iter(exact.values()))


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
                + r"((?:[._-](?:zh|chs|cht|cn|tw|hans|hant|en|eng|jpn|ja|sc|tc|简体|繁体|forced|default|sdh))*\.(?:ass|ssa|srt|vtt|sup))",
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
