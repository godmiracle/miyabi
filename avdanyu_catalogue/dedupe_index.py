"""Original viewer work identity helpers."""
import re
CODE = re.compile(r'[A-Za-z0-9_-]{3,40}\Z')

def clean_code_token(raw):
    """从原始番号字段中提取首个有效番号 token（截断换行、描述等杂质）。"""
    if not isinstance(raw, str) or not raw.strip():
        return ''
    first_line = raw.splitlines()[0].strip()
    if CODE.fullmatch(first_line):
        return first_line.lower()
    m = re.match(r'^[A-Za-z0-9_-]{3,40}', first_line)
    if m:
        return m.group(0).lower()
    return ''

def work_identity(work):
    """稳定的作品身份：优先「番号 + 标题」，缺失时回退 URL / postId / 标题。

    这是爬虫、合并、去重共用的唯一规则，避免同一作品在不同脚本里得到不同 ID。
    """
    title = str(work.get('title') or '').strip()
    code = next((work.get(k) for k in ('deliveryCode', 'code', 'makerCode', 'widgetCode') if work.get(k)), None)
    clean = clean_code_token(code)
    if title and clean:
        return f"code:{clean}|{title}"
    url = str(work.get('url') or '').strip()
    # 纯月份归档链接（如 https://avdanyuwiki.com/2017/12/）没有具体文章日，不能作为单部作品身份键
    if re.match(r'https?://[^/]+/\d{4}/\d{2}/?$', url):
        url = ''
    return url or (f"post:{work.get('postId')}" if work.get('postId') else title)
