"""蜜柑账户。密码只用于本次 HTTPS 表单，持久化的是加密会话。"""
import base64
import hashlib
import html
import json
import os
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = "https://mikanani.me"


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.cards = {}
        self.posters = {}
        self.seasons = []
        self.tokens = set()
        self.csrf = ""
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k,v in attrs}
        if a.get("name") == "__RequestVerificationToken":
            self.csrf = a.get("value","")
        href = a.get("href","")
        if "/rss/mybangumi?" in href.lower():
            self.tokens.update(parse_qs(urlsplit(href).query).get("token",[]))
        y,q = a.get("data-year",""),a.get("data-season","")
        if re.fullmatch(r"20\d\d",y) and q in list("冬春夏秋") and y+q not in self.seasons:
            self.seasons.append(y+q)
        m = re.search(r"/Home/Bangumi/(\d{1,10})/?$",href,re.I)
        if m and a.get("title"):
            self.cards[m[1]] = a["title"].strip()[:100]
        mid = a.get("data-bangumiid","")
        art = a.get("data-src","").split("?")[0]
        if mid and re.fullmatch(r"/images/Bangumi/[\w/-]+\.(?:jpg|png|webp)",art,re.I):
            self.posters[mid] = ROOT+art


def cabinet(context, token):
    from cryptography.fernet import Fernet
    key = hashlib.sha256(b"mikan-rss/session/v1\0"+token.encode()).digest()
    return Path(context["data_dir"])/"account.enc", Fernet(base64.urlsafe_b64encode(key))


def read(session,path,**kwargs):
    response=session.request("POST" if kwargs else "GET",ROOT+path,allow_redirects=False,timeout=4,**kwargs)
    if kwargs and response.status_code in (302,303):
        return ""
    if response.status_code!=200 or len(response.content)>6000000:
        raise RuntimeError("蜜柑访问失败，请稍后重试")
    return response.content.decode("utf8","replace")


def sync(context,token,proxy,feed,previous,login=None,background=False):
    import requests
    path,key = cabinet(context,token)
    with requests.Session() as session:
        session.trust_env=False
        if proxy:
            session.proxies={"https":proxy}
        if login is not None:
            name=login.get("user","").strip()
            secret=login.get("password","")
            if not name or not secret:
                raise ValueError("请填写蜜柑用户名和密码")
            csrf=Page(read(session,"/Home/MyBangumi")).csrf
            if not csrf:
                raise RuntimeError("未取得蜜柑登录表单")
            read(session,"/Account/Login?ReturnUrl=%2FHome%2FMyBangumi",data=dict(
                UserName=name,Password=secret,RememberMe="true",__RequestVerificationToken=csrf),
                headers={"Origin":ROOT,"Referer":ROOT+"/Home/MyBangumi"})
        else:
            try:
                session.cookies.update(json.loads(key.decrypt(path.read_bytes())))
            except Exception:
                raise RuntimeError("会话失效或令牌已更换，请重新登录蜜柑") from None
        source=read(session,"/Home/MyBangumi")
        home=Page(source)
        expected=parse_qs(urlsplit(feed).query).get("token",[""])[0]
        if expected not in home.tokens and expected not in [
                parse_qs("token="+t).get("token",[""])[0] for t in re.findall(r"/RSS/MyBangumi\?token=([\w%+=/-]+)",html.unescape(source),re.I)]:
            raise RuntimeError("登录失效或个人 RSS 与账号不一致，请核对后重新登录")
        if not home.seasons:
            raise RuntimeError("未读到蜜柑季度信息，保留上次名单")
        windows={k:v for k,v in previous.get("windows",{}).items() if k in home.seasons}
        cursor=int(previous.get("cursor",0))
        now=time.gmtime(time.time()+28800)
        current=str(now.tm_year)+"冬春夏秋"[(now.tm_mon-1)//3]
        periods=home.seasons
        focus=current if current in periods else periods[0]
        index=periods.index(focus)
        # 首次覆盖当季，后续轮转历史季度。空季度必须带明确的空状态。
        targets=[focus]+periods[max(0,index-1):index]+periods[index+1:index+2]
        other=[v for v in periods if v not in targets]
        if other:
            targets.extend(other[(cursor+i)%len(other)] for i in range(len(other) if background else 1))
        start=time.monotonic()
        for period in targets:
            if period!=focus and time.monotonic()-start>(48 if background else 3):
                break
            raw=read(session,"/Home/BangumiCoverFlow?year="+period[:4]+"&seasonStr="+period[4:])
            page=Page(raw)
            if not page.cards and "no-subscribe-bangumi" not in raw:
                raise RuntimeError("蜜柑名单格式异常，已保留上次结果")
            windows[period]={k:dict(name=v,poster=page.posters.get(k,"")) for k,v in page.cards.items()}
            if period in other:
                cursor+=1
        tmp=path.with_suffix(".tmp")
        with tmp.open("wb") as f:
            os.chmod(tmp,0o600)
            f.write(key.encrypt(json.dumps(session.cookies.get_dict()).encode()))
        tmp.replace(path)
        return dict(windows=windows,cursor=cursor,at=time.time(),total=len(periods),error="",
                    entries={k:v for w in windows.values() for k,v in w.items()})

