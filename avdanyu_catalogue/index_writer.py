"""Incremental index rows using the original avdanyu-viewer cast rules.

The selected helpers below are adapted from scripts/work_repository.py.
"""
import json
import os
import re
import unicodedata
from pathlib import Path
from dedupe_index import clean_code_token, work_identity

CAST_RULES_PATH = Path(__file__).resolve().parent / 'cast_rules.json'
SPLIT_SPACE_RE = re.compile(r'[\s\u3000]+')
PLACEHOLDER_LINE_RE = re.compile(r'^[—–\-\s_]+$')
EXPLICIT_DASH_RE = re.compile(r'^[—–\-\s_－―]+$')
EXPLICIT_PLACEHOLDER_WORDS = {'n/a', 'none', 'null', 'undefined', 'なし', '無し'}

_CAST_RULES = json.loads(CAST_RULES_PATH.read_text(encoding='utf-8'))
AGE_TOKEN_RE = re.compile(_CAST_RULES['ageTokenPattern'], re.ASCII)
NAME_TOKEN_RE = re.compile(_CAST_RULES['nameTokenPattern'], re.ASCII)
MULTI_PARTNER_RE = re.compile(_CAST_RULES['multiPartnerPattern'], re.IGNORECASE | re.ASCII)
NON_ACTOR_MALE_TOKENS = set(_CAST_RULES['nonActorMaleTokens'])
NOT_PERSON_WORDS = set(_CAST_RULES['notPersonWords'])
OCCUPATION_WORDS = set(_CAST_RULES.get('occupationWords') or ())
OCCUPATION_SUFFIXES = tuple(_CAST_RULES.get('occupationSuffixes') or ())
PLACEHOLDER_WORDS = set(_CAST_RULES['placeholderWords'])
CAST_MODE_BITS = {
    '1v1': 1,
    '1vN': 2,
    'Nv1': 4,
    'NvN': 8,
    'femaleOnly': 16,
    'pov': 32,
}
ALIASES_PATH = Path(os.environ.get('AVDANYU_DATA_DIR', '/data')) / 'actor_aliases.json'
ALIAS_PAREN_RE = re.compile(r'([^\s（\(\[【]+)[\(（\[【]([^\)）\]】]+)[\)）\]】]')
_ALIASES_CACHE = {'mtime': 0, 'data': {}}

def norm_text(value):
    if value is None:
        return ''
    return unicodedata.normalize('NFKC', str(value)).lower().strip()

def item_name(item):
    if isinstance(item, dict):
        return str(item.get('name') or '').strip()
    return str(item or '').strip()

def text_token_is_redundant(token, linked_names):
    """「旧名（新名）」这种文本 token，在链接里已经逐名列出来时就是重复项。

    站点常在 actresses.text 里写 `橋本ありな（新ありな）`，而 links 里同时给了
    `橋本ありな` 和 `新ありな`。若照单全收，索引里凭空多出第 3 个「女优」，
    于是演员画像里就冒出「合作女优：橋本ありな（新ありな）」。
    只有当括号外的本名（或没有本名时括号内的所有名字）都已在链接里，才判定为重复。
    """
    token = str(token or '').strip()
    if '（' not in token and '(' not in token:
        return False
    known = {norm_text(x) for x in linked_names}
    base = re.split(r'[（(]', token, maxsplit=1)[0].strip()
    if base:
        return norm_text(base) in known
    inner = re.match(r'^[（(](.+)[）)]$', token)
    if not inner:
        return False
    parts = [p.strip() for p in re.split(r'[、,，/]', inner.group(1)) if p.strip()]
    return bool(parts) and all(norm_text(p) in known for p in parts)

def is_age_annotation(token):
    """「(21)」「(23歳)」这类纯年龄注记不是人名。"""
    return bool(re.fullmatch(r'[（(]\s*\d+\s*(?:歳)?\s*[）)]', str(token or '').strip()))

def is_occupation_name(name):
    """职业/身份描述不是人名：OL、AV女優、大学院生、会社社長、店経営等。"""
    name = str(name or '').strip()
    if not name:
        return False
    candidates = {name}
    # 「OL(社長令嬢)」这类职业+补充说明，按括号前的词判断
    base = re.split(r'[（(]', name, maxsplit=1)[0].strip()
    if base:
        candidates.add(base)
    return any(c in OCCUPATION_WORDS or c in NOT_PERSON_WORDS
               or any(c.endswith(suffix) for suffix in OCCUPATION_SUFFIXES)
               for c in candidates)

def has_profile_descriptor(value):
    """ラグジュTV 式档案文本：同时含年龄和职业词，通常格式是“昵称 年龄 职业 真名”。"""
    if not isinstance(value, dict):
        return False
    tokens = [t for t in SPLIT_SPACE_RE.split(str(value.get('text') or '')) if t]
    has_age = any(AGE_TOKEN_RE.fullmatch(t) for t in tokens)
    has_occupation = any(is_occupation_name(t) for t in tokens)
    return has_age and has_occupation

def _profile_link_names(link_names, text):
    """档案文本有链接时，链接才是站方明确人名；去掉年龄前的拍摄昵称和职业词。"""
    names = []
    for name in link_names:
        name = str(name or '').strip()
        if name and not is_occupation_name(name) and name not in names:
            names.append(name)
    tokens = [t for t in SPLIT_SPACE_RE.split(str(text or '')) if t]
    age_positions = [i for i, t in enumerate(tokens) if AGE_TOKEN_RE.fullmatch(t)]
    # 只有一个年龄时，年龄前的名字是拍摄用昵称；年龄后还有链接名就以前者为准。
    if len(age_positions) == 1 and len(names) > 1:
        split = age_positions[0]
        before = norm_text(' '.join(tokens[:split]))
        after = norm_text(' '.join(tokens[split + 1:]))
        if any(norm_text(n) in after for n in names):
            names = [n for n in names if norm_text(n) in after or norm_text(n) not in before]
    # “新名（旧名、旧名2）”里的旧名是别名，不重复计数；主名优先。
    combined = norm_text(str(text or ''))
    if any(b in combined for b in '()（）【】[]'):
        for m in ALIAS_PAREN_RE.finditer(str(text or '')):
            base = m.group(1).strip()
            inner = [p.strip() for p in re.split(r'[/／、,，\s]+', m.group(2)) if p.strip()]
            if base and base in names:
                for alias in inner:
                    if alias in names and alias != base:
                        names.remove(alias)
    return names

def _profile_text_names(text):
    """无链接的档案文本：剥掉年龄/职业后，只保留年龄后的真名；多年龄则保留多人。"""
    tokens = []
    age_positions = []
    for token in SPLIT_SPACE_RE.split(str(text or '')):
        if not token:
            continue
        if AGE_TOKEN_RE.fullmatch(token):
            age_positions.append(len(tokens))
            continue
        name = person_text_token(token)
        if (name and not is_occupation_name(name)
                and bool(NAME_TOKEN_RE.fullmatch(name))):
            if name not in tokens:
                tokens.append(name)
    if len(age_positions) == 1 and len(tokens) > 1:
        after = [name for i, name in enumerate(tokens) if i >= age_positions[0]]
        return [after[-1] if after else tokens[-1]]
    return tokens

def person_text_token(token):
    """文本里的「新名（旧名、旧名2）」归到新名；没有新名就取括号里第一个。"""
    token = str(token or '').strip()
    if '（' not in token and '(' not in token:
        return token
    base = re.split(r'[（(]', token, maxsplit=1)[0].strip()
    if base:
        return base
    # 半角括号开头的多半是描述（如「(31)中出しOK奥様」），不能截成「31」当人名
    inner = re.match(r'^（(.+)）$', token)
    if inner:
        parts = [p.strip() for p in re.split(r'[、,，/]', inner.group(1)) if p.strip()]
        if parts:
            return parts[0]
    return token

def person_names(value, reject=None):
    """reject 只作用于文本 token：站点链接里的名字始终是站方明确标注的人名，不筛。"""
    if not value:
        return []
    if isinstance(value, list):
        raw = [person_text_token(item_name(item)) for item in value]
    elif isinstance(value, dict):
        links = [item_name(item) for item in value.get('links') or []]
        raw = [person_text_token(name) for name in links]
        for t in (value.get('text') or '').split():
            if text_token_is_redundant(t, links) or is_age_annotation(t):
                continue
            name = person_text_token(t)
            if reject and reject(name):
                continue
            raw.append(name)
    else:
        raw = [person_text_token(t) for t in str(value).split()
               if not is_age_annotation(t) and not (reject and reject(person_text_token(t)))]
    return list(dict.fromkeys(name for name in raw if name))

def entity_names(value):
    if not value:
        return []
    if isinstance(value, dict) and value.get('links'):
        raw = [item_name(item) for item in value['links']]
    elif isinstance(value, dict):
        raw = [value.get('text') or '']
    elif isinstance(value, list):
        raw = [item_name(item) for item in value]
    else:
        raw = [str(value)]
    return list(dict.fromkeys(name.strip() for name in raw if name and name.strip()))

def is_placeholder(value):
    if value is None:
        return True
    text = str(value).strip()
    if not text:
        return True
    return bool(PLACEHOLDER_LINE_RE.fullmatch(text)) or bool(EXPLICIT_DASH_RE.fullmatch(text)) or text.lower() in EXPLICIT_PLACEHOLDER_WORDS or text in PLACEHOLDER_WORDS

def is_explicit_placeholder(value):
    if value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    return bool(EXPLICIT_DASH_RE.fullmatch(text)) or text.lower() in EXPLICIT_PLACEHOLDER_WORDS or text in PLACEHOLDER_WORDS

def get_actor_aliases():
    try:
        if ALIASES_PATH.exists():
            mtime = ALIASES_PATH.stat().st_mtime
            if mtime != _ALIASES_CACHE['mtime']:
                _ALIASES_CACHE['mtime'] = mtime
                _ALIASES_CACHE['data'] = json.loads(ALIASES_PATH.read_text(encoding='utf-8'))
    except Exception:
        pass
    return _ALIASES_CACHE['data']

def distinct_actress_count(ac, raw_text, title, alias_map=None):
    if not ac:
        return 0
    if len(ac) == 1:
        return 1

    parent = {n: n for n in ac}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # 1. 别名表合并（actor_aliases.json）
    if alias_map:
        norm_map = {norm_text(n): n for n in ac}
        for a in ac:
            related = alias_map.get(a) or alias_map.get(norm_text(a))
            if related:
                for b in related:
                    target = parent.get(b) or norm_map.get(norm_text(b))
                    if target:
                        union(a, target)

    # 2. 括号别名合并（如“草凪純（加納瑞穂）”或“黒木麻衣（花野真衣、SHIHO）”）
    combined = ((raw_text or '') + ' ' + (title or '')).strip()
    if any(b in combined for b in '()（）【】[]'):
        for m in ALIAS_PAREN_RE.finditer(combined):
            p1 = m.group(1).strip()
            inner = m.group(2).strip()
            cluster = [p1] + [x.strip() for x in re.split(r'[/／、,\s]+', inner) if x.strip()]
            matched = []
            for c in cluster:
                nc = norm_text(c)
                if not nc:
                    continue
                for n in ac:
                    nn = norm_text(n)
                    if nn == nc:
                        matched.append(n)
                    elif any(b in n for b in '()（）【】[]') and nc in nn:
                        matched.append(n)
            for i in range(1, len(matched)):
                union(matched[0], matched[i])

    return len(set(find(n) for n in ac))

def _genre_names(work):
    genres = work.get('genres')
    if isinstance(genres, list):
        return [item_name(item) for item in genres]
    if isinstance(genres, str) and genres.strip():
        return [genres.strip()]
    return []

def _filtered_cast_names(value, other_value, genres_set):
    if not value:
        return []
    if isinstance(value, list):
        return [name for name in (item_name(item) for item in value) if name]
    if not isinstance(value, dict):
        return []
    other_tokens = set()
    if isinstance(other_value, dict):
        for token in SPLIT_SPACE_RE.split(str(other_value.get('text') or '')):
            if token:
                other_tokens.add(token)
        for link in other_value.get('links') or ():
            if isinstance(link, dict) and link.get('name'):
                other_tokens.add(link['name'])

    out = []
    seen = set()

    def push(raw_token):
        token = str(raw_token or '').strip()
        if token and token not in seen:
            seen.add(token)
            out.append(token)

    def passes(token):
        return (
            bool(token)
            and not AGE_TOKEN_RE.fullmatch(token)
            and bool(NAME_TOKEN_RE.fullmatch(token))
            and token not in NOT_PERSON_WORDS
            and not is_occupation_name(token)
            and token not in other_tokens
            and token not in genres_set
        )

    links = value.get('links') or []
    link_names = [person_text_token(item_name(l)) for l in links]
    text = str(value.get('text') or '')
    profile = has_profile_descriptor(value)
    if links:
        if profile:
            for name in _profile_link_names(link_names, text):
                push(name)
        else:
            for link in links:
                name = person_text_token(item_name(link))
                if name and not is_occupation_name(name):
                    push(name)
            for token in SPLIT_SPACE_RE.split(text):
                name = person_text_token(token)
                if (name not in seen and passes(name)
                        and not text_token_is_redundant(token, link_names)):
                    push(name)
    else:
        if profile:
            for name in _profile_text_names(text):
                push(name)
        else:
            for token in SPLIT_SPACE_RE.split(text):
                name = person_text_token(token)
                if passes(name):
                    push(name)
    return out

def work_cast_mask(work):
    """按与前端 getWorkCastInfo 完全一致的规则计算作品阵容/视角位掩码。"""
    genres = _genre_names(work)
    genres_set = set(genres)
    ac = _filtered_cast_names(work.get('actresses'), work.get('maleActors'), genres_set)
    ma = _filtered_cast_names(work.get('maleActors'), work.get('actresses'), genres_set)
    ma_real = [name for name in ma if name not in NON_ACTOR_MALE_TOKENS]
    male_count = len(ma_real) if ma_real else len(ma)

    male_obj = work.get('maleActors')
    ma_raw_links = male_obj.get('links') if isinstance(male_obj, dict) and isinstance(male_obj.get('links'), list) else []
    ma_links = [link for link in ma_raw_links if isinstance(link, dict) and link.get('name')]
    ma_raw_text = male_obj.get('text').strip() if isinstance(male_obj, dict) and isinstance(male_obj.get('text'), str) else ''
    raw_text_full = male_obj.get('text') if isinstance(male_obj, dict) and isinstance(male_obj.get('text'), str) else ''

    is_pov = any('主観' in name for name in ma) or (
        isinstance(male_obj, dict) and (
            '主観' in raw_text_full
            or any('主観' in str(link.get('name')) for link in ma_raw_links if isinstance(link, dict) and link.get('name'))
        )
    )
    has_no_males = len(ma) == 0 and len(ma_links) == 0
    raw_ac_text = (work.get('actresses', {}).get('text') or '') if isinstance(work.get('actresses'), dict) else str(work.get('actresses') or '')
    title = work.get('title') or ''
    distinct_ac = distinct_actress_count(ac, raw_ac_text, title, get_actor_aliases())

    if distinct_ac >= 2:
        # 多个女优：只要没有男优名字（如女同片通常不写男优），即视为仅女优
        is_female_only = has_no_males and is_placeholder(ma_raw_text)
    elif distinct_ac == 1:
        # 只有1个女优：必须明确没有男优名字（即男优字段明确为 "-" 等占位符），缺省未填的不算
        is_female_only = has_no_males and is_explicit_placeholder(ma_raw_text)
    else:
        is_female_only = False
    has_multi = bool(MULTI_PARTNER_RE.search(title) or any(MULTI_PARTNER_RE.search(g) for g in genres))

    mask = 0
    if distinct_ac == 1 and male_count == 1 and not has_multi:
        mask |= CAST_MODE_BITS['1v1']
    if distinct_ac == 1 and male_count >= 2:
        mask |= CAST_MODE_BITS['1vN']
    if distinct_ac >= 2 and male_count == 1:
        mask |= CAST_MODE_BITS['Nv1']
    if distinct_ac >= 2 and male_count >= 2:
        mask |= CAST_MODE_BITS['NvN']
    if is_female_only:
        mask |= CAST_MODE_BITS['femaleOnly']
    if is_pov:
        mask |= CAST_MODE_BITS['pov']
    return mask

class IndexWriter:
    def _work_row(self, month, ordinal, work):
        # 文本里常混进「20歳」「商品企画部」「物流センター事務」这类注记，
        # 不拦住就会以「合作女优」的身份出现在演员画像里。口径与 cast_mask 一致。
        genres_set = set(_genre_names(work))

        def other_tokens(field):
            if not isinstance(field, dict):
                return set()
            out = set(SPLIT_SPACE_RE.split(str(field.get('text') or '')))
            for link in (field.get('links') or ()):
                name = item_name(link)
                if name:
                    out.add(name)
            return out

        actress_other = other_tokens(work.get('maleActors'))
        actor_other = other_tokens(work.get('actresses'))
        people = {
            'actress': _filtered_cast_names(work.get('actresses'), work.get('maleActors'), genres_set),
            'actor': _filtered_cast_names(work.get('maleActors'), work.get('actresses'), genres_set),
        }
        entities = {
            'director': person_names(work.get('director')),
            'maker': entity_names(work.get('maker')),
            'label': entity_names(work.get('label')),
            'series': entity_names(work.get('series')),
            'genre': entity_names(work.get('genres')),
        }
        codes = [
            clean_code_token(work.get(k)) if isinstance(work.get(k), str) and '\n' in work.get(k) else (work.get(k) or '')
            for k in ('deliveryCode', 'makerCode', 'code', 'widgetCode')
        ]
        search_parts = [work.get('title') or '', work.get('date') or '', work.get('deliveryDate') or '']
        search_parts.extend(codes)
        for group in people.values():
            search_parts.extend(group)
        # 复合名归一到本名后，括号里的旧名仍要能被搜到
        for key in ('actresses', 'maleActors'):
            field = work.get(key)
            if isinstance(field, dict):
                search_parts.extend(str(field.get('text') or '').split())
        for group in entities.values():
            search_parts.extend(group)
        cast_mask = work_cast_mask(work)
        row = (
            month, ordinal, work_identity(work), str(work.get('title') or ''),
            norm_text(work.get('title')), str(work.get('date') or ''),
            str(work.get('deliveryDate') or ''), str(work.get('releaseDate') or ''),
            norm_text('\n'.join(str(c) for c in codes if c)), norm_text('\n'.join(search_parts)),
            cast_mask,
        )
        return row, people, entities
