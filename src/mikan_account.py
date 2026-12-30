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
        self.csrf = self.action = ""
        self.form = None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k,v in attrs}
        if tag=="form":
            self.form=dict(action=a.get("action",""),fields=set(),csrf="")
        if tag=="input" and self.form is not None:
            self.form["fields"].add(a.get("name",""))
            if a.get("name")=="__RequestVerificationToken":
                self.form["csrf"]=a.get("value","")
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


    def handle_endtag(self,tag):
        if tag!="form" or not self.form:
            return
        form,self.form=self.form,None
        if (urlsplit(form["action"]).path=="/Account/Login" and form["csrf"]
                and {"UserName","Password"}<=form["fields"]
                and ("RememberMe" in form["fields"] or not self.csrf)):
            self.csrf,self.action=form["csrf"],form["action"]


class Problem(RuntimeError):
    """仅包含可安全显示的固定提示。"""


def cabinet(context, token):
    from cryptography.fernet import Fernet
    key = hashlib.sha256(b"mikan-rss/session/v1\0"+token.encode()).digest()
    return Path(context["data_dir"])/"binding.enc", Fernet(base64.urlsafe_b64encode(key))


def read(session,path,**kwargs):
    deadline=getattr(session,"rss_deadline",time.monotonic()+10)
    step="读取季度名单" if "CoverFlow" in path else "提交登录" if kwargs else "读取账号页"
    for attempt in range(2):
        left=deadline-time.monotonic()
        if left<0.6:raise Problem(f"蜜柑{step}时间不足，请稍后继续")
        try:
            from urllib3.util import Timeout
            response=session.request("POST" if kwargs else "GET",ROOT+path,allow_redirects=False,
                                     timeout=Timeout(total=left,connect=min(6,left),read=min(7,left)),**kwargs)
            if not kwargs and not attempt and response.status_code in (502,503,504):continue
            break
        except Exception as exc:
            name=type(exc).__name__
            if not kwargs and not attempt and name in ("ConnectTimeout","ReadTimeout","ConnectionError","Timeout") and deadline-time.monotonic()>1:
                continue
            reason={"ProxyError":"代理连接失败","SSLError":"安全证书或 TLS 连接异常",
                    "ReadTimeout":"读取超时","ConnectTimeout":"连接超时","Timeout":"请求超时",
                    "ConnectionError":"网络连接失败"}.get(name,"请求未完成")
            raise Problem(f"蜜柑{step}时{reason}。请测试账号页并核对订阅代理") from None
    if kwargs and response.status_code in (302,303):
        return ""
    if response.status_code!=200 or len(response.content)>6000000:
        raise Problem(f"蜜柑返回 HTTP {response.status_code}，请检查网站访问状态")
    return response.content.decode("utf8","replace")


def save(path,key,data):
    tmp=path.with_suffix(".tmp")
    with tmp.open("wb") as f:
        os.chmod(tmp,0o600)
        f.write(key.encrypt(json.dumps(data).encode()))
    tmp.replace(path)


def client(proxy):
    import requests
    session=requests.Session()
    # 只读取本站适用的代理，避免自动附带 .netrc 登录信息。
    session.trust_env=False
    session.rss_deadline=time.monotonic()+10
    if not proxy:
        env=requests.utils.get_environ_proxies(ROOT)
        proxy=env.get("https") or env.get("all")
    if proxy:
        session.proxies={"https":proxy}
    return session


def tokens(source):
    result=Page(source).tokens
    for t in re.findall(r"/RSS/MyBangumi\?token=([\w%+=/-]+)",html.unescape(source),re.I):
        result.update(parse_qs("token="+t).get("token",[]))
    return {t for t in result if t and len(t)<512}


def token_of(feed):
    return parse_qs(urlsplit(feed).query).get("token",[""])[0]


def login_step(context,token,proxy,step,payload,feeds):
    from urllib.parse import urlencode
    path,key=cabinet(context,token)
    pending=path.with_name("binding-login.enc")
    with client(proxy) as session:
        if step=="account_prepare":
            page=Page(read(session,"/Home/MyBangumi"))
            if not page.csrf:
                raise Problem("蜜柑没有返回可用登录表单，请检查代理或网站验证")
            nonce=os.urandom(16).hex()
            save(pending,key,dict(nonce=nonce,created=time.time(),csrf=page.csrf,cookies=session.cookies.get_dict()))
            return dict(nonce=nonce)
        try:
            data=json.loads(key.decrypt(pending.read_bytes(),ttl=180))
            if data["nonce"]!=payload.get("nonce"):
                raise ValueError()
            session.cookies.update(data["cookies"])
        except Exception:
            raise Problem("登录窗口已过期，请重新连接") from None
        if step=="account_login":
            user=payload.get("user","").strip()
            password=payload.get("password","")
            if not user or not password or not data.get("csrf"):
                raise Problem("请填写用户名和密码，或重新打开登录窗口")
            reply=read(session,"/Account/Login?ReturnUrl=%2FHome%2FMyBangumi",
                       data=dict(UserName=user,Password=password,RememberMe="true",__RequestVerificationToken=data.pop("csrf")),
                       headers={"Origin":ROOT,"Referer":ROOT+"/Home/MyBangumi"})
            if reply and re.search(r"validation-summary-errors|field-validation-error|密码错误|Invalid login",reply,re.I):
                raise Problem("蜜柑拒绝登录，请在官网核实账号、密码及验证要求")
            data.update(cookies=session.cookies.get_dict(),posted=True)
            save(pending,key,data)
            return dict(posted=True)
        if not data.get("posted"):
            raise Problem("请先提交登录")
        raw=read(session,"/Home/MyBangumi")
        found=tokens(raw)
        if not found:
            if Page(raw).csrf:
                raise Problem("蜜柑未建立登录状态，请在官网核对登录或完成验证")
            raise Problem("未能提取个人 RSS，稍后可继续验证")
        matches=[f for f in feeds if token_of(f) in found]
        if feeds and not matches:
            raise Problem("登录账号与已启用的个人 RSS 不匹配，请核对账号")
        if not matches and len(found)!=1:
            raise Problem("无法确定唯一的个人 RSS，请先添加订阅")
        feed=matches[0] if matches else ROOT+"/RSS/MyBangumi?"+urlencode(dict(token=next(iter(found))))
        save(path,key,session.cookies.get_dict())
        pending.unlink(missing_ok=True)
        return feed


def sync(context,token,proxy,feed,previous,login=None,background=False):
    if login is not None:
        nonce=login_step(context,token,proxy,"account_prepare",{},[])["nonce"]
        login_step(context,token,proxy,"account_login",dict(login,nonce=nonce),[])
        login_step(context,token,proxy,"account_verify",dict(nonce=nonce),[feed])
    path,key=cabinet(context,token)
    with client(proxy) as session:
        try:
            session.cookies.update(json.loads(key.decrypt(path.read_bytes())))
        except Exception:
            raise Problem("会话失效或令牌已更换，请重新登录蜜柑") from None
        source=read(session,"/Home/MyBangumi")
        home=Page(source)
        if token_of(feed) not in tokens(source):
            raise Problem("登录失效或个人 RSS 与账号不一致，请核对后重新登录")
        if not home.seasons:
            raise RuntimeError("未读到蜜柑季度信息，保留上次名单")
        windows=dict(previous.get("windows",{}))
        if windows and not set(windows).issubset(home.seasons):
            raise RuntimeError("未读到蜜柑完整季度列表，保留上次名单")
        cursor=int(previous.get("cursor",0))
        now=time.gmtime(time.time()+28800)
        current=str(now.tm_year)+"冬春夏秋"[(now.tm_mon-1)//3]
        periods=home.seasons
        focus=current if current in periods else periods[0]
        # 首次覆盖当季，后续轮转历史季度。空季度必须带明确的空状态。
        targets=[focus]
        other=[v for v in periods if v not in targets]
        if other and background:
            targets=[other[cursor%len(other)]] if previous.get("last_focus",0)>time.time()-7200 else [focus]
        for period in targets:
            raw=read(session,"/Home/BangumiCoverFlow?year="+period[:4]+"&seasonStr="+period[4:])
            page=Page(raw)
            if not page.cards and "no-subscribe-bangumi" not in raw:
                raise RuntimeError("蜜柑名单格式异常，已保留上次结果")
            windows[period]={k:dict(name=v,poster=page.posters.get(k,"")) for k,v in page.cards.items()}
            if period in other:
                cursor+=1
        save(path,key,session.cookies.get_dict())
        return dict(windows=windows,cursor=cursor,at=time.time(),last_focus=time.time() if focus in targets else previous.get("last_focus",0),total=len(periods),error="",
                    entries={k:v for w in windows.values() for k,v in w.items()})
