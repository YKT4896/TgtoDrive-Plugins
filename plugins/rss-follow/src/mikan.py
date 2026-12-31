"""蜜柑公开资源解析。没有用户凭据，只接受本站的番剧封面。"""
import html
import json
import re

ROOT="https://mikanani.me"


def cover(value):
    if not isinstance(value,str):return ""
    match=re.fullmatch(r"(?:https://(?:www\.)?mikanani\.me|https://mikanime\.tv)?(/images/Bangumi/[\w/-]{1,180}\.(?:jpg|jpeg|png|webp))(?:\?[^#]*)?",value,re.I)
    return ROOT+match[1] if match else ""


def rss_cover(item):
    for node in item.iter():
        tag=node.tag.split("}")[-1].lower()
        if tag in ("image","thumbnail","cover","coverurl","poster","content","url","enclosure"):
            url=cover(node.get("url") or node.get("href") or (node.text or "").strip())
            if url:return url
        if tag in ("description","content","encoded"):
            for src in re.findall(r"""<img\b[^>]*?\bsrc=["']([^"']+)""",node.text or "",re.I):
                if cover(src):return cover(src)
    return ""


def episode(raw,anchor):
    text=raw.decode("utf8","replace")
    match=re.search(r"""<script\b[^>]*\bid=["']mikan-data["'][^>]*>(.*?)</script>""",text,re.S|re.I)
    if match:
        data=json.loads(match[1])
        if str(data.get("hash",anchor)).lower()!=anchor.lower():raise ValueError("蜜柑资源不匹配")
        mid,gid=str(data.get("bangumiId","")),str(data.get("subtitleGroupId",""))
        if re.fullmatch(r"[1-9]\d{0,9}",mid):
            return dict(mid=mid,gid=gid if re.fullmatch(r"[1-9]\d{0,9}",gid) else "",
                        label=str(data.get("subtitleGroupName") or "")[:100],
                        title=str(data.get("bangumiTitle") or "")[:120],poster=cover(data.get("coverUrl")))
    lane=re.search(r"/RSS/Bangumi\?bangumiId=(\d{1,10})&(?:amp;)?subgroupid=(\d{1,10})\b",text,re.I)
    mid=lane or re.search(r"/Home/Bangumi/(\d{1,10})",text,re.I)
    label=re.search(r'/Home/PublishGroup/\d+[^>]*>([^<]{1,150})<',text)
    art=re.search(r'bangumi-poster[^>]*?(/images/Bangumi/[\w/-]+\.(?:jpg|png|webp))',text,re.I)
    return dict(mid=mid[1] if mid else "",gid=lane[2] if lane else "",label=html.unescape(label[1]) if label else "",
                title="",poster=cover(art[1]) if art else "")


def apply(show,data):
    if data.get("mid"):
        if show.get("bangumi",data["mid"])!=data["mid"]:raise ValueError("蜜柑番剧不匹配")
        show["bangumi"]=data["mid"]
    if data.get("title"):show["official"]=data["title"]
    if data.get("poster") and not show.get("poster"):show["poster"]=data["poster"]


def details(show,raw):
    data=json.loads(raw)
    if str(data.get("id"))!=show["bangumi"]:raise ValueError("蜜柑番剧不匹配")
    apply(show,dict(title=str(data.get("title") or "")[:120],poster=cover(data.get("coverUrl"))))
    show["mikan_aliases"]=[v[:120] for v in (data.get("titleOriginal"),data.get("romanTitle")) if isinstance(v,str) and v]
    if data.get("dayOfWeek") in ("星期一","星期二","星期三","星期四","星期五","星期六","星期日","星期天"):
        show["weekday"]=data["dayOfWeek"]
    total=str(data.get("totalEpisode") or "")
    if total.isdigit() and show.get("latest",0)<=int(total)<=999 and not show.get("manual_total") and not show.get("offset"):
        show["total"]=int(total)


def calendar_cards(raw):
    data=json.loads(raw)
    rows=data.get("items") if isinstance(data,dict) else None
    if not isinstance(rows,list):
        raise ValueError("蜜柑新番日历格式有变化，请稍后重试")
    cards={}
    for item in rows:
        if not isinstance(item,dict):continue
        mid=str(item.get("id",""))
        title=item.get("title")
        if not re.fullmatch("[1-9][0-9]{0,9}",mid) or not isinstance(title,str) or not title.strip():continue
        day=item.get("dayOfWeek")
        seasons=[str(s.get("year"))+str(s.get("season")) for s in (item.get("seasons") or []) if isinstance(s,dict)]
        start=str(item.get("startDate") or "")[:19]
        cards[mid]=dict(mid=mid,seasons=seasons,air=start,name=title.strip()[:120],poster=cover(item.get("coverUrl")),
                        weekday=day if isinstance(day,str) and re.fullmatch("星期[一二三四五六日天]",day) else "",
                        aliases=[v[:120] for v in (item.get("titleOriginal"),item.get("romanTitle")) if isinstance(v,str) and v])
    if not cards:raise ValueError("暂时没有可用的新番日历")
    return cards


def search_cards(raw):
    # 只认结果页开头的番剧卡片，不解析后面的发布表格或使用外部链接。
    text=raw.decode("utf8","replace")
    cards={}
    for match in re.finditer(r'<a\b[^>]*href="/Home/Bangumi/([1-9][0-9]{0,9})"[^>]*>(.{0,3500}?)</a>',text,re.S|re.I):
        mid,block=match.groups()
        title=re.search(r'class="an-text"[^>]*title="([^"]+)"',block)
        if not title:continue
        name=html.unescape(title[1]).strip()[:120]
        art=re.search(r'data-src="([^"]+)"',block)
        if name:cards[mid]=dict(mid=mid,name=name,poster=cover(art[1]) if art else "",weekday="",aliases=[])
        if len(cards)>=80:break
    if not cards and not re.search(r'(/Home/Search|searchstr|搜索结果|搜尋結果)',text,re.I):
        raise ValueError("未识别到蜜柑搜索页，请稍后重试")
    return cards
