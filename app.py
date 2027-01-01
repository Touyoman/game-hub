"""HIDEOUT - ゲームハブ Railway版 (Flask)

ゲーム情報まとめサイト。スペース版（HIDEOUT）と同等の内容を
Railwayで公開するためのFlaskアプリ。開けば知りたい情報が一画面で見れる。

セクション（スペース版と同等）:
- 配信ランキング: ikioi-ranking.com からYouTube/Twitchの日本のライブ配信を
  視聴者数順に（APIキー不要）
- Steam新着: Steamストアの新作ゲーム（シングル/マルチ判定付き）
- ゲームニュース: 日本のゲームニュースサイトの新着記事（サムネ付き）
- 無料配布ゲーム: GamerPowerからEpic/GOG/itch.io等の配布中ゲーム
  （シングル/マルチ判定付き）
- ゲーミング・PC周りクラファン: CAMPFIRE / GREEN FUNDING / Makuake /
  きびだんごからPC周りガジェットを中心に収集
- PC情報: 一旦保留（表示しない）。取得コードだけ残してある（/api/pc）

APIキーは不要。環境変数も不要。
"""
import math
import os
import re
import time
import unicodedata
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

import requests
from bs4 import BeautifulSoup
from flask import Flask, jsonify, render_template

app = Flask(__name__)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
TIMEOUT = 12
JST = timezone(timedelta(hours=9))

# ---------- 簡易キャッシュ ----------
_cache = {}
_cache_lock = threading.Lock()


def cache_get(key, ttl):
    with _cache_lock:
        ent = _cache.get(key)
        if ent and time.time() - ent["at"] < ttl:
            return ent["data"]
    return None


def cache_set(key, data):
    with _cache_lock:
        _cache[key] = {"at": time.time(), "data": data}


# ---------- セクション単位の取得ガード ----------
# 同じセクションの取得が重ならないよう、セクションごとにロックを取る。
# ユーザーのリクエストと裏更新のどちらもこのラッパーを通る。
_section_locks = {
    name: threading.Lock()
    for name in ("streams", "steam", "news", "freebies", "crowdfunding")
}


def _fetch_guarded(name, fn):
    with _section_locks[name]:
        return fn()


def now_jst_str():
    return datetime.now(JST).strftime("%Y-%m-%d %H:%M")


def section(status, items, message=None):
    return {
        "status": status,  # ok / error
        "updated_at": now_jst_str(),
        "items": items,
        "message": message,
    }


def _num(text):
    m = re.search(r"([\d,]+)", text or "")
    return int(m.group(1).replace(",", "")) if m else None


# ---------- 配信ランキング (ikioi-ranking.com) ----------
# 配信データは ikioi-ranking.com から取る。Twitch・YouTubeの
# 公式APIキーは不要。各プラットフォームのランキングページ（/v/youtube、
# /v/twitch）は200件ずつ div.livebox に入っている。
IKIOI = "https://ikioi-ranking.com"


def _elapsed_text(minutes):
    if minutes <= 0:
        return ""
    if minutes < 60:
        return f"{minutes}分経過"
    if minutes < 1440:
        return f"{minutes // 60}時間{minutes % 60}分経過"
    return f"{minutes // 1440}日{(minutes % 1440) // 60}時間経過"


def parse_ikioi_page(platform):
    """ikioi-ranking.com のプラットフォーム別ランキングを1ページ分読む。"""
    r = requests.get(f"{IKIOI}/v/{platform}", headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    soup = BeautifulSoup(r.content, "html.parser")
    out = []
    for box in soup.select("div.livebox"):
        title_el = box.select_one(".live_maintitle a")
        name_el = box.select_one(".live_name a")
        if not title_el or not name_el:
            continue
        title = title_el.get_text(" ", strip=True)
        url = title_el.get("href", "")
        if not title or not url:
            continue
        user = name_el.get_text(" ", strip=True)
        av = box.select_one(".live_movieImg img")
        avatar = av.get("src", "") if av else ""
        th = box.select_one(".live_movieImg2 a.preview")
        thumb = th.get("src", "") if th else ""
        vw = box.select_one(".live_viewer")
        viewers = _num(vw.get_text(" ", strip=True)) if vw else 0
        tm = box.select_one(".live_timenum")
        minutes = 0
        if tm and tm.get("title"):
            m = re.search(r"(\d+)", tm["title"])
            if m:
                minutes = int(m.group(1))
        tags = [a.get_text(strip=True) for a in box.select(".live_tag .tag a")]
        game = ""
        if "ゲーム" in tags:
            i = tags.index("ゲーム")
            if i + 1 < len(tags):
                game = tags[i + 1]
        out.append({
            "platform": "YouTube" if platform == "youtube" else "Twitch",
            "user": user,
            "title": title,
            "game": game,
            "viewers": viewers or 0,
            "avatar": avatar,
            "thumb": thumb,
            "url": url,
            "elapsed_minutes": minutes,
            "elapsed": _elapsed_text(minutes),
        })
    return out


def fetch_streams():
    cached = cache_get("streams", 300)  # 5分
    if cached is not None:
        return cached
    items = []
    with ThreadPoolExecutor(max_workers=2) as ex:
        futs = {ex.submit(parse_ikioi_page, p): p for p in ("youtube", "twitch")}
        for f in futs:
            try:
                items.extend(f.result())
            except Exception:
                pass  # 1プラットフォームが死んでも他は表示する
    if not items:
        result = section("error", [], "取得できませんでした")
        cache_set("streams", result)
        return result
    # プラットフォーム別に上位50件まで残し、視聴者数順に並べる
    per = {}
    for it in items:
        per.setdefault(it["platform"], []).append(it)
    merged = []
    for lst in per.values():
        lst.sort(key=lambda x: x["viewers"], reverse=True)
        merged.extend(lst[:50])
    merged.sort(key=lambda x: x["viewers"], reverse=True)
    result = section("ok", merged)
    cache_set("streams", result)
    return result


# ---------- Steam新着 ----------
MULTI_WORDS = ("マルチ", "協力", "PvP", "MMO", "分割画面")


def _play_flags(categories):
    single = any("シングルプレイヤー" in c for c in categories)
    multi = any(any(w in c for w in MULTI_WORDS) for c in categories)
    return single, multi


# ---------- 性的表現の除外 ----------
# Steamのcontent_descriptors: 1=一部ヌード・性的表現あり、3=成人向け性的表現、
# 4=頻繁なヌード・性的表現。2=暴力・ゴア、5=一般的な大人向けは性的表現
# ではないので対象外（required_ageも成人向けゲームで0のことがあるため使わない）。
SEXUAL_DESCRIPTOR_IDS = {1, 3, 4}
SEXUAL_WORDS_JA = ["エロ", "セックス", "アダルト", "18禁", "R18", "ヌード"]
SEXUAL_WORDS_EN = re.compile(r"\b(sex|porn|hentai|erotic|nsfw|xxx)\b", re.I)


def _is_sexual_detail(det):
    """appdetailsのcontent_descriptorsで性的表現があるか。"""
    if not det:
        return False
    ids = (det.get("content_descriptors") or {}).get("ids") or []
    return any(i in SEXUAL_DESCRIPTOR_IDS for i in ids)


def _is_sexual_text(text):
    """タイトルや説明文に性的なキーワードがあるか（API情報がない場合の予備）。"""
    t = text or ""
    if any(w in t for w in SEXUAL_WORDS_JA):
        return True
    return bool(SEXUAL_WORDS_EN.search(t))


def steam_app_detail(appid):
    """appdetailsから詳細を取る。失敗時はNone。"""
    try:
        r = requests.get(
            "https://store.steampowered.com/api/appdetails",
            params={"appids": appid, "cc": "JP", "l": "japanese"},
            timeout=8,
        )
        r.raise_for_status()
        d = r.json().get(str(appid), {})
        if not d.get("success"):
            return None
        return d.get("data", {})
    except Exception:
        return None


def fetch_steam():
    cached = cache_get("steam", 3600)  # 1時間
    if cached is not None:
        return cached
    try:
        r = requests.get(
            "https://store.steampowered.com/api/featuredcategories",
            params={"cc": "JP", "l": "japanese"},
            headers=UA,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        items = r.json().get("new_releases", {}).get("items", [])[:40]
    except Exception as e:
        result = section("error", [], f"取得できませんでした（{e}）")
        cache_set("steam", result)
        return result

    def enrich(it):
        if _is_sexual_text(it.get("name", "")):
            return None
        appid = it["id"]
        price = it.get("final_price", 0)
        if price == 0:
            price_str = "無料"
        else:
            price_str = f"¥{price // 100:,}"
        game = {
            "appid": appid,
            "name": it.get("name", ""),
            "price": price_str,
            "discount": it.get("discount_percent", 0) if it.get("discounted") else 0,
            "date": "—",
            "genres": [],
            "description": "",
            "categories": [],
            "single": False,
            "multi": False,
            "languages": [],
            "japanese": False,
            "developer": "",
            "thumb": it.get("header_image", ""),
            "url": f"https://store.steampowered.com/app/{appid}/",
        }
        det = steam_app_detail(appid)
        if det and (_is_sexual_detail(det) or _is_sexual_text(det.get("short_description", ""))):
            return None
        if det:
            rd = det.get("release_date", {})
            if rd and rd.get("date"):
                game["date"] = rd["date"]
            game["genres"] = [g.get("description", "") for g in det.get("genres", [])]
            game["description"] = det.get("short_description", "") or ""
            game["categories"] = [c.get("description", "") for c in det.get("categories", [])]
            game["single"], game["multi"] = _play_flags(game["categories"])
            langs_raw = det.get("supported_languages", "") or ""
            lang_list = [t.strip() for t in BeautifulSoup(langs_raw, "html.parser").get_text(",").split(",") if t.strip()]
            game["languages"] = lang_list
            game["japanese"] = any("日本" in x for x in lang_list)
            devs = det.get("developers") or []
            if devs:
                game["developer"] = devs[0]
            po = det.get("price_overview")
            if po and po.get("final_formatted"):
                game["price"] = po["final_formatted"]
                game["discount"] = po.get("discount_percent", 0)
            elif po and po.get("final", 0) == 0:
                game["price"] = "無料"
        return game

    with ThreadPoolExecutor(max_workers=8) as ex:
        games = list(ex.map(enrich, items))
    games = [g for g in games if g is not None][:30]
    result = section("ok", games)
    cache_set("steam", result)
    return result


# ---------- ゲームニュース ----------
NEWS_FEEDS = [
    ("4Gamer", "https://www.4gamer.net/rss/index.xml"),
    ("AUTOMATON", "https://automaton-media.com/feed/"),
    ("Game*Spark", "https://www.gamespark.jp/rss/index.rdf"),
    ("IGN Japan", "https://jp.ign.com/feed.xml"),
]


def _local(tag):
    return tag.split("}")[-1] if "}" in tag else tag


def _feed_thumb(el):
    """RSSアイテムからサムネURLを探す（enclosure / media:thumbnail / 説明文中のimg）。"""
    for c in el.iter():
        tag = _local(c.tag)
        if tag == "enclosure" and (c.get("type") or "").startswith("image"):
            return c.get("url", "")
        if tag in ("thumbnail", "content") and c.get("url", ""):
            return c.get("url", "")
    for c in el:
        if _local(c.tag) in ("description", "encoded"):
            m = re.search(r'<img[^>]+src="([^"]+)"', c.text or "")
            if m:
                return m.group(1)
    return ""


def parse_feed(name, url):
    """RSS/RDFを1つ読んで記事リストを返す。"""
    r = requests.get(url, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    import xml.etree.ElementTree as ET
    root = ET.fromstring(r.content)
    out = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        fields = {}
        for c in el:
            fields.setdefault(_local(c.tag), (c.text or "").strip())
        title = fields.get("title", "")
        link = fields.get("link", "")
        if not title or not link:
            continue
        datestr = fields.get("pubDate") or fields.get("date") or fields.get("published") or fields.get("updated") or ""
        dt = None
        if datestr:
            try:
                dt = parsedate_to_datetime(datestr)
            except Exception:
                try:
                    dt = datetime.fromisoformat(datestr.replace("Z", "+00:00"))
                except Exception:
                    dt = None
        out.append({
            "source": name,
            "title": title,
            "url": link,
            "ts": dt.timestamp() if dt else 0,
            "thumb": _feed_thumb(el),
        })
    return out


def _og_image(url):
    """記事ページのog:imageを取る（RSSにサムネがない媒体用）。"""
    try:
        r = requests.get(url, headers=UA, timeout=6)
        r.raise_for_status()
        soup = BeautifulSoup(r.content, "html.parser")
        tag = soup.find("meta", property="og:image")
        return tag.get("content", "") if tag else ""
    except Exception:
        return ""


def fetch_news():
    cached = cache_get("news", 3600)  # 1時間
    if cached is not None:
        return cached
    all_items = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(parse_feed, n, u): n for n, u in NEWS_FEEDS}
        for f in futs:
            try:
                all_items.extend(f.result())
            except Exception:
                pass  # 1媒体が死んでも他は表示する
    if not all_items:
        result = section("error", [], "取得できませんでした")
        cache_set("news", result)
        return result
    all_items.sort(key=lambda x: x["ts"], reverse=True)
    # 各媒体の最新5件ずつを混ぜてから時刻順に並べる
    per_source = {}
    picked = []
    for it in all_items:
        if per_source.get(it["source"], 0) >= 5:
            continue
        per_source[it["source"]] = per_source.get(it["source"], 0) + 1
        picked.append(it)
    picked.sort(key=lambda x: x["ts"], reverse=True)
    picked = picked[:20]
    # サムネがない記事は記事ページのog:imageで補う
    need = [it for it in picked if not it.get("thumb")]
    if need:
        with ThreadPoolExecutor(max_workers=8) as ex:
            thumbs = list(ex.map(_og_image, [it["url"] for it in need]))
        for it, th in zip(need, thumbs):
            it["thumb"] = th
    for it in picked:
        if it["ts"]:
            it["date"] = datetime.fromtimestamp(it["ts"], tz=JST).strftime("%m/%d %H:%M")
        else:
            it["date"] = ""
    result = section("ok", picked)
    cache_set("news", result)
    return result


# ---------- 無料配布ゲーム (GamerPower) ----------
def _clean_giveaway_title(title):
    t = re.sub(r"\s*\([^)]*\)\s*Giveaway\s*$", "", title or "", flags=re.I)
    t = re.sub(r"\s*Giveaway\s*$", "", t, flags=re.I)
    return t.strip()


def _giveaway_source(platforms):
    parts = [p.strip() for p in (platforms or "").split(",") if p.strip()]
    for p in parts:
        if p != "PC":
            return p
    return "PC"


def _norm_title(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    return re.sub(r"[^a-z0-9\u3040-\u30ff\u4e00-\u9fff]+", "", s)


def steam_match_appid(title):
    """Steamストアでタイトル完全一致のゲームを探し、appidを返す。なければNone。"""
    try:
        r = requests.get(
            "https://store.steampowered.com/api/storesearch/",
            params={"term": title, "cc": "JP", "l": "japanese"},
            timeout=8,
        )
        r.raise_for_status()
        want = _norm_title(title)
        for it in r.json().get("items", [])[:5]:
            if _norm_title(it.get("name", "")) == want:
                return it["id"]
    except Exception:
        pass
    return None


def _freebie_play(title):
    """無料配布ゲームのシングル/マルチ判定。Steamで完全一致したものだけ判定する。
    戻り値は (single, multi, sexual)。"""
    appid = steam_match_appid(title)
    if not appid:
        return None, None, False
    det = steam_app_detail(appid)
    if not det:
        return None, None, False
    if _is_sexual_detail(det):
        return None, None, True
    cats = [c.get("description", "") for c in det.get("categories", [])]
    s, m = _play_flags(cats)
    return s, m, False


def fetch_freebies():
    cached = cache_get("freebies", 3600)  # 1時間
    if cached is not None:
        return cached
    try:
        r = requests.get("https://www.gamerpower.com/api/giveaways", headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        raw = r.json()
    except Exception as e:
        result = section("error", [], f"取得できませんでした（{e}）")
        cache_set("freebies", result)
        return result

    now = datetime.now(JST)
    games = []
    for it in raw:
        if it.get("type") != "Game":
            continue
        title = _clean_giveaway_title(it.get("title", ""))
        if not title:
            continue
        if _is_sexual_text(title):
            continue
        end_raw = (it.get("end_date") or "").strip()
        end_dt = None
        days_left = None
        if end_raw and end_raw != "N/A":
            try:
                end_dt = datetime.strptime(end_raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=JST)
                days_left = max(0, math.ceil((end_dt - now).total_seconds() / 86400))
            except Exception:
                end_dt = None
        games.append({
            "title": title,
            "source": _giveaway_source(it.get("platforms", "")),
            "worth": it.get("worth", "") or "",
            "thumb": it.get("image") or it.get("thumbnail") or "",
            "url": it.get("open_giveaway_url") or it.get("gamerpower_url") or "",
            "end_raw": end_raw,
            "end_date": end_dt.strftime("%m/%d") if end_dt else "",
            "days_left": days_left,
            "_sort": end_dt.timestamp() if end_dt else float("inf"),
            "single": None,
            "multi": None,
        })
    # 終了が近い順に並べる
    games.sort(key=lambda x: x["_sort"])
    # シングル/マルチ判定（Steam完全一致のみ）＋性的表現の除外
    titles = [g["title"] for g in games]
    with ThreadPoolExecutor(max_workers=8) as ex:
        flags = list(ex.map(_freebie_play, titles))
    kept = []
    for g, (s, m, sexual) in zip(games, flags):
        if sexual:
            continue
        g["single"] = s
        g["multi"] = m
        if s and m:
            g["play"] = "シングル／マルチ"
        elif s:
            g["play"] = "シングル"
        elif m:
            g["play"] = "マルチ"
        else:
            g["play"] = ""
        del g["_sort"]
        kept.append(g)
    games = kept
    result = section("ok", games)
    cache_set("freebies", result)
    return result


# ---------- ゲーミング・PC周りクラファン ----------
# 対象: CAMPFIRE / GREEN FUNDING / Makuake / きびだんご
# PC周りガジェットを基本に、PCデスクやチェアも交えて集める。
# ゲーム関連・PCで使えるものだけに絞り、終了したものと「ゲーミングPCを
# 買うための支援」系は除く。
CF_KEYWORDS = ["ゲーミング", "キーボード", "マウス", "ヘッドセット", "コントローラー", "デスク", "チェア"]
CF_RELEVANT = re.compile(
    r"ゲーミング|ゲーム|キーボード|マウス|ヘッドセット|ヘッドホン|イヤホン|イヤフォン|"
    r"コントローラー|モニター|ディスプレイ|デスク|チェア|パソコン|スピーカー|マイク|"
    r"ドッキング|トラックボール|VR|eスポーツ|昇降|座椅子|アーム|スタンド"
)
CF_EXCLUDE = re.compile(r"ゲーミングPC.*(夢|買|購入|実現|欲し)|PCを買う|購入資金|ゲーミングPCが欲しい")


def _cf_relevant(title):
    if not title:
        return False
    if CF_EXCLUDE.search(title):
        return False
    return bool(CF_RELEVANT.search(title))


def _cf_item(source, title, url, image, percent, amount, supporters, days_left):
    return {
        "source": source,
        "title": title,
        "url": url,
        "image": image or "",
        "percent": percent,
        "amount": amount,
        "supporters": supporters,
        "days_left": days_left,
    }


def _fetch_campfire_keyword(kw):
    try:
        r = requests.get(
            "https://camp-fire.jp/projects/search",
            params={"word": kw},
            headers=UA,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
    except Exception:
        return []
    soup = BeautifulSoup(r.content, "html.parser")
    out = []
    for a in soup.select("a.card.link"):
        href = a.get("href", "")
        m = re.search(r"/projects/(\d+)/view", href)
        if not m:
            continue
        title = (a.get("title") or "").strip()
        if not title:
            h2 = a.select_one("h2.name")
            title = h2.get_text(" ", strip=True) if h2 else ""
        if not _cf_relevant(title):
            continue
        img = a.select_one("img.card-img")
        image = img.get("src", "") if img else ""
        text = a.get_text(" ", strip=True)
        if "残り 終了" in text or "残り終了" in text:
            continue
        dm = re.search(r"残り\s*(\d+)\s*日", text)
        if not dm:
            continue  # 残り日数が読めないものは除外
        days_left = int(dm.group(1))
        pct = None
        pm = re.search(r"(\d[\d,]*)\s*%", text)
        if pm:
            pct = int(pm.group(1).replace(",", ""))
        amount = _num(re.search(r"現在\s*([\d,]+)\s*円", text).group(0)) if re.search(r"現在\s*([\d,]+)\s*円", text) else None
        sup = None
        sm = re.search(r"支援者\s*([\d,]+)\s*人", text)
        if sm:
            sup = int(sm.group(1).replace(",", ""))
        out.append(_cf_item(
            "CAMPFIRE", title, f"https://camp-fire.jp/projects/{m.group(1)}/view",
            image, pct, amount, sup, days_left,
        ))
    return out


def _fetch_greenfunding_keyword(kw):
    try:
        r = requests.get(
            "https://greenfunding.jp/lab/projects/search",
            params={"q[title_or_planner_name_cont]": kw},
            headers=UA,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
    except Exception:
        return []
    soup = BeautifulSoup(r.content, "html.parser")
    out = []
    for a in soup.select('a[href^="/lab/projects/"]'):
        href = a.get("href", "")
        if not re.match(r"^/lab/projects/\d+$", href):
            continue
        h3 = a.select_one("h3")
        title = h3.get_text(" ", strip=True) if h3 else ""
        if not _cf_relevant(title):
            continue
        img = a.select_one(".m-projects__card__image img")
        image = img.get("src", "") if img else ""
        amount = None
        am = a.select_one(".m-projects__card__information-amount")
        if am:
            amount = _num(am.get_text(" ", strip=True))
        pct = None
        lb = a.select_one(".m-projects__card__information-meter-label")
        if lb:
            pct = _num(lb.get_text(" ", strip=True))
        supporters = None
        days_left = None
        ended = False
        for st in a.select(".m-projects__card__information-status"):
            icon = st.select_one("img")
            alt = icon.get("alt", "") if icon else ""
            num_el = st.select_one(".m-projects__card__information-status-number")
            txt = num_el.get_text(" ", strip=True) if num_el else ""
            if "support count" in alt:
                supporters = _num(txt)
            elif "time to go" in alt:
                if "終了" in txt:
                    ended = True
                else:
                    days_left = _num(txt)
        if ended or days_left is None:
            continue
        out.append(_cf_item(
            "GREEN FUNDING", title, f"https://greenfunding.jp{href}",
            image, pct, amount, supporters, days_left,
        ))
    return out


def _fetch_makuake_keyword(kw):
    try:
        r = requests.get(
            "https://www.makuake.com/api/projects",
            params={"type": "keyword", "keyword": kw, "page": 1, "per_page": 30},
            headers={**UA, "Accept": "application/json"},
            timeout=TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
    except Exception:
        return []
    out = []
    for p in data.get("projects", []):
        if not p.get("is_accepting_support") or p.get("is_coming_soon"):
            continue
        if (p.get("time_left_label") or "") == "終了":
            continue
        title = p.get("title", "")
        if not _cf_relevant(title):
            continue
        days_left = None
        tl = p.get("time_left_label") or ""
        m = re.search(r"(\d+)", tl)
        if m:
            days_left = int(m.group(1))
        out.append(_cf_item(
            "Makuake", title, p.get("url", ""),
            p.get("image_url", ""), p.get("percent"),
            p.get("collected_money"), p.get("collected_supporter"), days_left,
        ))
    return out


def _fetch_kibidango_keyword(kw):
    try:
        r = requests.get(
            "https://kibidango.com/projects",
            params={"keyword": kw},
            headers=UA,
            timeout=TIMEOUT,
        )
        r.raise_for_status()
    except Exception:
        return []
    soup = BeautifulSoup(r.content, "html.parser")
    out = []
    seen = set()
    for a in soup.find_all("a", href=re.compile(r"^/projects/\d+$")):
        href = a.get("href", "")
        if href in seen:
            continue
        seen.add(href)
        title = a.get_text(" ", strip=True)
        if not title or not _cf_relevant(title):
            continue
        # 金額・達成率を含む親コンテナを探す
        container = None
        el = a
        for _ in range(8):
            el = el.parent
            if el is None:
                break
            t = el.get_text(" ", strip=True)
            if "達成率" in t:
                container = el
                break
        if container is None:
            continue
        ctext = container.get_text(" ", strip=True)
        if "終了" in ctext:
            continue
        amount = None
        am = re.search(r"([\d,]+)\s*円", ctext)
        if am:
            amount = int(am.group(1).replace(",", ""))
        pct = None
        pm = re.search(r"達成率\s*([\d.]+)\s*％", ctext)
        if pm:
            pct = int(float(pm.group(1)))
        img = container.find("img")
        image = img.get("src", "") if img else ""
        out.append(_cf_item(
            "きびだんご", title, f"https://kibidango.com{href}",
            image, pct, amount, None, None,
        ))
    return out


def fetch_crowdfunding():
    cached = cache_get("crowdfunding", 3600)  # 1時間
    if cached is not None:
        return cached
    jobs = []
    for kw in CF_KEYWORDS:
        jobs.append((_fetch_campfire_keyword, kw))
        jobs.append((_fetch_greenfunding_keyword, kw))
        jobs.append((_fetch_makuake_keyword, kw))
        jobs.append((_fetch_kibidango_keyword, kw))
    all_items = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fn, kw) for fn, kw in jobs]
        for f in futs:
            try:
                all_items.extend(f.result())
            except Exception:
                pass
    # URLで重複除去
    seen = set()
    dedup = []
    for it in all_items:
        if it["url"] in seen:
            continue
        seen.add(it["url"])
        dedup.append(it)
    # 終了が近い順（残り日数不明は後ろ）
    dedup.sort(key=lambda x: x["days_left"] if x["days_left"] is not None else 9999)
    result = section("ok", dedup[:40])
    cache_set("crowdfunding", result)
    return result


# ---------- PC情報（フロンティア / ガレリア / ツクモ） ----------
# 2026-12-31に一旦保留。画面には出さないが、取得コードは残してある。
# 復活させるときは templates/index.html にセクションを戻すだけ。
PC_FEEDS = [
    ("フロンティア", "https://www.frontier-direct.jp/direct/topic/feed.rss?category=topInfo1&count=10&type=topic"),
    ("ガレリア", "https://news.google.com/rss/search?q=%E3%82%AC%E3%83%AC%E3%83%AA%E3%82%A2%20%E3%83%89%E3%82%B9%E3%83%91%E3%83%A9&hl=ja&gl=JP&ceid=JP:ja"),
    ("ツクモ", "https://news.google.com/rss/search?q=%E3%83%84%E3%82%AF%E3%83%A2&hl=ja&gl=JP&ceid=JP:ja"),
]


def fetch_dospara_news():
    """ドスパラ公式トップページのお知らせ欄をスクレイピングする。"""
    r = requests.get("https://www.dospara.co.jp/", headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    soup = BeautifulSoup(r.content, "html.parser")
    out = []
    for a in soup.select('a[href*="share_info.php?id="]'):
        date_el = a.select_one(".c-news__date")
        title_el = a.select_one(".c-news__contents")
        if not title_el:
            continue
        title = title_el.get_text(" ", strip=True)
        link = a.get("href", "")
        if not title or not link:
            continue
        if not link.startswith("http"):
            link = "https://www.dospara.co.jp" + link
        ts = 0
        if date_el:
            try:
                dt = datetime.strptime(date_el.get_text(strip=True), "%Y.%m.%d")
                ts = dt.replace(tzinfo=timezone.utc).timestamp()
            except Exception:
                ts = 0
        out.append({
            "source": "ドスパラ",
            "title": title,
            "url": link,
            "date": date_el.get_text(strip=True) if date_el else "",
            "ts": ts,
        })
    seen = set()
    dedup = []
    for it in out:
        if it["url"] in seen:
            continue
        seen.add(it["url"])
        dedup.append(it)
    return dedup


def fetch_pc():
    cached = cache_get("pc", 3600)  # 1時間
    if cached is not None:
        return cached
    all_items = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(parse_feed, n, u): n for n, u in PC_FEEDS}
        futs[ex.submit(fetch_dospara_news)] = "ドスパラ"
        for f in futs:
            try:
                all_items.extend(f.result())
            except Exception:
                pass  # 1媒体が死んでも他は表示する
    if not all_items:
        result = section("error", [], "取得できませんでした")
        cache_set("pc", result)
        return result
    seen_titles = set()
    cleaned = []
    for it in all_items:
        url = it.get("url", "")
        title = it.get("title", "")
        if "x.com/" in url or "twitter.com/" in url or "howl.link" in url:
            continue
        if " on X" in title:
            continue
        key = "".join(unicodedata.normalize("NFKC", title).split()).lower()
        if key in seen_titles:
            continue
        seen_titles.add(key)
        cleaned.append(it)
    all_items = cleaned
    if not all_items:
        result = section("error", [], "取得できませんでした")
        cache_set("pc", result)
        return result
    all_items.sort(key=lambda x: x["ts"], reverse=True)
    per_source = {}
    picked = []
    for it in all_items:
        if per_source.get(it["source"], 0) >= 5:
            continue
        per_source[it["source"]] = per_source.get(it["source"], 0) + 1
        picked.append(it)
    picked.sort(key=lambda x: x["ts"], reverse=True)
    all_items = picked[:20]
    for it in all_items:
        if it["ts"]:
            it["date"] = datetime.fromtimestamp(it["ts"], tz=JST).strftime("%m/%d %H:%M")
        else:
            it["date"] = ""
        it.pop("thumb", None)
        del it["ts"]
    result = section("ok", all_items[:20])
    cache_set("pc", result)
    return result


# ---------- 裏で自動更新 ----------
# ユーザーのリクエストを待たずに、裏スレッドで各セクションの
# キャッシュを温めておく。キャッシュ切れのタイミングで開いても、
# 取得待ちでブロックされにくくなる。起動直後の最初の1回も裏で
# 始めるので、サーバーの起動はブロックしない。
# キャッシュはプロセスごとのメモリ辞書のため、gunicornの各
# ワーカーが自分のキャッシュと自分の更新スレッドを持つ。
_REFRESH_TARGETS = [
    ("streams", fetch_streams),
    ("steam", fetch_steam),
    ("news", fetch_news),
    ("freebies", fetch_freebies),
    ("crowdfunding", fetch_crowdfunding),
]


def _refresh_one(name, fn):
    try:
        _fetch_guarded(name, fn)
    except Exception as e:
        print(f"[refresh] {name}: {e}", flush=True)


def _refresh_all():
    with ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(_refresh_one, name, fn) for name, fn in _REFRESH_TARGETS]
        for f in futs:
            try:
                f.result()
            except Exception:
                pass


def _refresh_loop():
    while True:
        try:
            _refresh_all()
        except Exception as e:
            print(f"[refresh] loop: {e}", flush=True)
        time.sleep(60)


_refresher_started = False
_refresher_lock = threading.Lock()


def start_refresher():
    """裏更新スレッドを1回だけ起動する。ブロックしない。"""
    global _refresher_started
    with _refresher_lock:
        if _refresher_started:
            return
        _refresher_started = True
    threading.Thread(target=_refresh_loop, daemon=True, name="cache-refresher").start()


start_refresher()


# ---------- ルート ----------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/streams")
def api_streams():
    return jsonify(_fetch_guarded("streams", fetch_streams))


@app.route("/api/steam")
def api_steam():
    return jsonify(_fetch_guarded("steam", fetch_steam))


@app.route("/api/news")
def api_news():
    return jsonify(_fetch_guarded("news", fetch_news))


@app.route("/api/freebies")
def api_freebies():
    return jsonify(_fetch_guarded("freebies", fetch_freebies))


@app.route("/api/crowdfunding")
def api_crowdfunding():
    return jsonify(_fetch_guarded("crowdfunding", fetch_crowdfunding))


@app.route("/api/pc")
def api_pc():
    # 保留中のPC情報。画面には出していないが、取得コードは残してある。
    return jsonify(fetch_pc())


@app.route("/health")
def health():
    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, threaded=True)
