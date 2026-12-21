"""Fetch a month from the viewer's public source without browser credentials."""
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from dedupe_index import work_identity
from mgs_series import guess_mgs_cover

BASE = "https://avdanyuwiki.com"
LABELS = {
    "出演者": "actresses", "出演": "actresses", "出演男優": "maleActors", "出演av男優": "maleActors",
    "監督": "director", "配信開始日": "deliveryDate", "商品発売日": "releaseDate",
    "収録時間": "duration", "シリーズ": "series", "メーカー": "maker", "レーベル": "label",
    "ジャンル": "genres", "配信品番": "deliveryCode", "メーカー品番": "makerCode", "品番": "code",
}
RELATIONS = {"actresses", "maleActors", "director", "series", "maker", "label"}
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


class CrawlError(Exception):
    pass


class Node:
    def __init__(self, tag="", attrs=None):
        self.tag, self.attrs, self.children = tag, dict(attrs or ()), []

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()

    def text(self):
        return "".join(child.text() if isinstance(child, Node) else child for child in self.children)

    def classes(self):
        return (self.attrs.get("class") or "").split()


class Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node()
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                self.stack = self.stack[:i]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def lines_with_links(node):
    lines, text, links = [], [], []

    def flush():
        if text:
            lines.append(("".join(text), list(links)))
        text.clear()
        links.clear()

    def visit(item):
        if isinstance(item, str):
            text.append(item)
        elif item.tag == "br":
            flush()
        elif item.tag == "a":
            name = item.text().strip()
            text.append(name)
            if name:
                links.append({"name": name, "url": item.attrs.get("href", "")})
        else:
            for child in item.children:
                visit(child)

    visit(node)
    flush()
    return lines


def parse_page(html):
    if any(marker in html[:10000].lower() for marker in ("cf_chl_", "challenge-form", "just a moment...")):
        raise CrawlError("源站要求人机验证；更新已暂停，现有数据未改变。")
    parser = Tree()
    parser.feed(html)
    root = parser.root
    archive = next((n for n in root.walk() if n.attrs.get("id") == "list"), None)
    if not archive:
        raise CrawlError("未找到原版月份列表，可能是源站页面格式已变化；未入库。")
    links_by_title = {}
    for node in root.walk():
        if node.tag == "h4":
            for link in node.walk():
                if link.tag == "a" and "tooltip-link" in link.classes():
                    title = (link.attrs.get("data-title") or link.text()).strip()
                    links_by_title[title] = link.attrs.get("href", "").split("#")[0]
    articles = [n for n in archive.walk() if n.tag == "article" and "entry-card" in n.classes()]
    works = []
    for article in articles:
        heading = next((n for n in article.walk() if n.tag in ("h1", "h2")), None)
        title = heading.text().strip() if heading else ""
        if not title:
            continue
        work = {"title": title}
        post_id = article.attrs.get("id", "")
        if re.fullmatch(r"post-\d+", post_id):
            work["postId"] = post_id
        report = next((n for n in article.walk() if n.tag == "a" and "report-list-link" in n.classes()), None)
        url = ((report.attrs.get("href", "") if report else "") or links_by_title.get(title, "")).split("#")[0]
        url = urljoin(BASE, url) if url else ""
        date = re.search(r"/(\d{4})/(\d{2})/(\d{2})/", url)
        if date:
            work["url"] = url
            work["date"] = "/".join(date.groups())
        image = next((n for n in article.walk() if n.tag == "img"), None)
        src = image.attrs.get("src", "").strip() if image else ""
        if src and not re.search(r"spacer|blank|1x1", src, re.I):
            work["cover"] = urljoin(BASE, src)
        if not work.get("cover"):
            affiliate = next((n for n in article.walk() if n.tag == "a" and "al.dmm.co.jp" in n.attrs.get("href", "")), None)
            match = re.search(r"[?&]lurl=[^&]*?cid(?:%3D|=)([a-z0-9_]+)", affiliate.attrs.get("href", ""), re.I) if affiliate else None
            if match:
                cid = match.group(1).lower()
                padded = re.match(r"^([a-z]+)(\d{1,4})$", cid)
                if padded:
                    cid = padded.group(1) + padded.group(2).zfill(5)
                work["cover"] = f"https://pics.dmm.co.jp/digital/video/{cid}/{cid}pl.jpg"
        widget = next((n for n in article.walk() if n.tag == "script" and n.attrs.get("id") == "mgs_Widget_affiliate"), None)
        if widget:
            match = re.search(r"[?&]p=([^&]+)", widget.attrs.get("src", ""))
            if match:
                work["widgetCode"] = match.group(1)
                if not work.get("cover"):
                    work["cover"] = guess_mgs_cover(work["widgetCode"])
        candidates = []
        for node in article.walk():
            if node.tag not in ("p", "div"):
                continue
            raw = node.text()
            if (":" in raw or "：" in raw) and re.search(r"発売日|品番|メーカー|出演|配信|収録時間", raw) and any(n.tag == "br" for n in node.walk()):
                candidates.append(node)
        if candidates:
            for line, links in lines_with_links(min(candidates, key=lambda n: len(n.text()))):
                match = re.match(r"^\s*([^:：]{1,20})\s*[:：]\s*(.*?)\s*$", line, re.S)
                if not match:
                    continue
                key = LABELS.get(re.sub(r"[\s\u3000]+", "", match.group(1)).lower())
                value = re.sub(r"[ \t\u3000]+", " ", match.group(2)).strip()
                if key in RELATIONS and (value or links):
                    work[key] = {"text": value, "links": links}
                elif key == "genres" and value:
                    remainder = value
                    for link in links:
                        remainder = remainder.replace(link["name"], " ", 1)
                    work[key] = [*links, *remainder.split()]
                elif key and value:
                    work[key] = value.splitlines()[0].strip()
        if not work.get("maleActors"):
            tags = []
            for node in article.walk():
                if node.tag == "span" and "post-tags" in node.classes():
                    tags.extend({"name": a.text().strip(), "url": a.attrs.get("href", "")} for a in node.walk() if a.tag == "a" and a.text().strip())
            if tags:
                work["maleActors"] = {"text": "　".join(item["name"] for item in tags), "links": tags}
        if not work.get("cover") and work.get("code"):
            cid = str(work["code"]).strip().lower()
            padded = re.match(r"^([a-z]+)(\d{1,4})$", cid)
            if padded:
                cid = padded.group(1) + padded.group(2).zfill(5)
            if re.fullmatch(r"[a-z0-9_]+", cid):
                work["cover"] = f"https://pics.dmm.co.jp/digital/video/{cid}/{cid}pl.jpg"
        works.append(work)
    if not works or len(works) != len(articles):
        raise CrawlError("月份作品列表为空或解析不完整，已停止入库。")
    identifiable = sum(bool(work.get("postId") or work.get("url")) and
                       any(work.get(key) for key in ("code", "deliveryCode", "makerCode", "widgetCode")) for work in works)
    if identifiable * 5 < len(works) * 4:
        raise CrawlError("月份页面的作品字段不完整，可能是源站格式变化；未入库。")
    pages = [int(n.text().strip()) for n in root.walk() if "page-numbers" in n.classes() and n.text().strip().isdigit()]
    return works, max(pages or [1])


def validate_month(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", value):
        raise CrawlError("请选择有效的年份和月份。")
    now = datetime.now()
    max_month = f"{now.year + (now.month == 12):04d}-{now.month % 12 + 1:02d}"
    if value > max_month or value < "2000-01":
        raise CrawlError("月份必须在 2000 年至下个月之间。")
    return value


class SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or target.hostname != "avdanyuwiki.com":
            raise CrawlError("源站跳转地址无效，未入库。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_page(url):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 AV-Atlas/1.0", "Accept": "text/html"})
    try:
        with urllib.request.build_opener(SameHostRedirect).open(request, timeout=30) as response:
            data = response.read(8 * 1024 * 1024 + 1)
    except urllib.error.HTTPError as error:
        if error.code in (403, 429, 503):
            raise CrawlError(f"源站返回 HTTP {error.code}，可能要求人机验证或限制访问；更新已暂停，现有数据未改变。") from error
        raise CrawlError(f"源站请求失败（HTTP {error.code}），未入库。") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise CrawlError("无法连接月份源站，请检查 NAS 网络；现有数据未改变。") from error
    if len(data) > 8 * 1024 * 1024:
        raise CrawlError("月份页面过大，未入库。")
    return data.decode("utf-8", errors="replace")


def detect_latest_month():
    works, _ = parse_page(fetch_page(BASE + "/all/"))
    months = set()
    for work in works:
        match = re.match(r"^(\d{4})/(\d{2})/\d{2}$", str(work.get("date") or ""))
        if match:
            month = "-".join(match.groups())
            try:
                months.add(validate_month(month))
            except CrawlError:
                continue
    if not months:
        raise CrawlError("无法从源站最新列表识别月份，请手动选择月份；现有数据未改变。")
    return max(months)


def download_month(month, progress=lambda *_: None):
    validate_month(month)
    year, number = month.split("-")
    base = f"{BASE}/{year}/{number}/"
    first, last = parse_page(fetch_page(base))
    if last > 500:
        raise CrawlError("源站分页数量异常，未入库。")
    works = list(first)
    seen = {work_identity(work) for work in works}
    progress(1, last, len(works))
    for page in range(2, last + 1):
        time.sleep(0.2)
        current, _ = parse_page(fetch_page(f"{base}page/{page}/"))
        identities = {work_identity(work) for work in current}
        if not identities.difference(seen):
            raise CrawlError("源站返回了重复分页，已停止入库。")
        seen.update(identities)
        works.extend(current)
        progress(page, last, len(works))
    return works
