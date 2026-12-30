"""Independent-samples t tests. The SPSS code order and the requested contrast are distinct."""
from __future__ import annotations

import math
import re
import unicodedata

from .lang import L


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).strip().casefold().split())


_NEGATIVE = (r"(?:不(?:能|要|可|再)?(?:选用|采用|使用|取|看|选|用|是|要)|别(?:用|选|取)|排除"
             r"|\b(?:not|never|don't|avoid|instead of|rather than)(?: (?:use|choose|select|report|take))?(?: the)?\b)")
_NUMBERED_ROW = re.compile(r"(?P<pooled>第\s*[一1]\s*行|\b(?:first row|row 1)\b)"
                           r"|(?P<welch>第\s*[二2]\s*行|\b(?:second row|row 2)\b)", re.ASCII)


def _numbered_row(match: re.Match, selecting: bool) -> str:
    """An export can name a row directly. Choosing one for a new test needs a directive."""
    before = match.string[:match.start()].rstrip()
    after = match.string[match.end():].lstrip()
    clause = re.split(r"[,;。.!]", before)[-1].strip()
    question = re.match(r"[^。.!;]*[?吗]", after)
    if not question and (re.search(r"[在到入至于]$|\b(?:in|on|into|at|to)(?: the)?$", before, re.ASCII)
                         or not clause and re.match(r"写|放|显示|输出", after)):
        return " "  # Output position.
    directive = re.fullmatch(
        r"请?\s*(?:按|取|选(?:择|用)?|用)\s*(?:(?:独立样本\s*)?t?\s*检验表?的?)?"
        r"|(?:please )?(?:use|read|select|choose|take)(?: the)?|" + _NEGATIVE, clause, re.ASCII)
    end = re.match(r"(?:(?:不?假定)?等方差(?:结果)?|welch|of the independent samples test)?(?:$|[,;。.!])", after)
    if question or selecting and not (directive and end):
        raise ValueError(L("请明确要选哪一条检验行（Welch 或等方差），还是仅指定输出位置。",
                           "Specify Welch or pooled for the test, or clarify that the row is an output position."))
    return f" {match.lastgroup} "


def _row(question: str, *, selecting: bool = False) -> str | None:
    """A legacy client may send just the question and the old, two-field t step."""
    q = _NUMBERED_ROW.sub(lambda m: _numbered_row(m, selecting), _norm(question))
    # Match the negative phrase as a whole before looking for 'equal variances'.
    q = re.sub(r"\b(?:without assuming|do not assume|don't assume|not assuming|cannot assume) equal variances?\b"
               r"|\bequal variances? (?:are |is )?not assumed\b|\bunequal[- ]variances?\b"
               r"|(?:不(?:能|可|应|要|必|需要|宜)?|无[须需])(?:假定|假设|要求|视为|满足|做)(?:等方差|方差相等|方差齐性)"
               r"|(?:不|非|不适用)等方差|异方差|方差不(?:相等|齐|等)"
               r"|韦尔[奇琪]|\bwelch(?:'s|’s)?\b", " welch ", q, flags=re.ASCII)
    q = re.sub(r"\bpooled\b|\bequal[- ]variances?\b|等方差|方差相等|合并方差", " pooled ", q, flags=re.ASCII)
    excluded = _NEGATIVE + r"\s*(?:假定|假设)?\s*(welch|pooled)\b"
    negative = set(re.findall(excluded, q, flags=re.ASCII))
    q = re.sub(excluded, " ", q, flags=re.ASCII)
    options = set(re.findall(r"\b(welch|pooled)\b", q, re.ASCII))
    if len(options) > 1 or negative and (not options or negative & options):
        raise ValueError(L("请明确选 Welch 还是等方差行，或拆成两步。", "Choose Welch or the pooled row, or request two separate steps."))
    return next(iter(options), None)


def _keys(g):
    return [str(x) if g.is_string else float(x) for x in g.levels]


def _index(g, v):
    if isinstance(v, str) and _norm(v):
        key = _norm(v)
        hits = {i for i, name in enumerate(g.level_names) if _norm(name) == key}
        if g.is_string:
            hits.update(i for i, x in enumerate(g.levels) if _norm(str(x)) == key)
        elif re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", key):
            hits.update(i for i, x in enumerate(g.levels) if float(x) == float(key))
    elif type(v) in (float, int) and not g.is_string and math.isfinite(v):
        hits = {i for i, x in enumerate(g.levels) if x == v}
    else:
        hits = set()
    if len(hits) != 1:
        raise ValueError(L("组名或组码不唯一，或不在当前两组中。请按数据字典确认两组。",
                           "Use two unambiguous group labels or codes from the active data."))
    return next(iter(hits))


def _aliases(g, q):
    """Match full labels first. Never interpret commands nested inside a group label."""
    names = {}
    for i, (label, code) in enumerate(zip(g.level_names, _keys(g))):
        raw = _norm(code) if g.is_string else str(int(code)) if code.is_integer() else str(code)
        for value in {_norm(label), raw} - {""}:
            names.setdefault(value, set()).add(i)
    originals = set(names)
    for value in originals:
        for terms in ({"男", "男生", "男性", "male", "males", "men"},
                      {"女", "女生", "女性", "female", "females", "women"}):
            if value.removesuffix("组") in terms:
                for alias in terms - originals:
                    names.setdefault(alias, set()).update(names[value])
        if value.endswith("组") and value[:-1] and value[:-1] not in originals:
            names.setdefault(value[:-1], set()).update(names[value])
    # Markers never come from the question. Replace long labels before their prefixes.
    q = re.sub("[\ue000-\uf8ff]", " ", q)
    for j, term in enumerate(sorted(originals, key=lambda t: (-len(t), t))):
        if _NUMBERED_ROW.search(term) or re.search(r"减|[−—–]|\b(?:welch|pooled|minus)\b|方差", term, re.ASCII):
            token = chr(0xe000 + j)
            q = q.replace(term, token)
            names[token] = names[term]
    q = re.sub(r"(?:忽略|无视|不要采用|\bignore\b)\s*(?:备注|说明|注释|note)?\s*[:：]?\s*"
               r"""[“‘"'「][^”’"'」]*[”’"'」]""", " ", q, flags=re.ASCII)
    return q, names


def _direction(names, question: str) -> list[int] | None:
    """Infer only an explicit subtraction. 'Compare X and Y' does not imply X minus Y."""
    q = _norm(question)
    if not re.search(r"减|[-−–—]|\bminus\b", q):
        return None
    if not names:
        return None
    choices = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    # Require explicit Latin word boundaries while allowing unspaced Chinese differences between named or numbered groups.
    part = (r"(?<![a-z0-9_.])(?:组\s*|mean of )?(" + choices + r")(?![a-z0-9_])"
            r"(?:组)?(?:的?(?:平均分|平均值|平均数|均分|均值)| mean\b)?")
    op = r"\s*(?:减去?|[-−–—]|\bminus\b)\s*"
    pairs, spans = set(), []
    for m in re.finditer(part + op + part, q):
        a, b = (names[s] for s in m.groups())
        if len(a) != 1 or len(b) != 1 or re.search(_NEGATIVE + r"\s*(?:我说的|之前的|上述的|原来的)?\s*$", q[:m.start()], re.ASCII):
            raise ValueError(L("请直接写明要报告哪组减哪组。", "State the intended subtraction order explicitly."))
        pairs.add((next(iter(a)), next(iter(b))))
        spans.append(m.span())
    # Check the rest as well. A valid first contrast does not license a second unknown one.
    for start, end in reversed(spans):
        q = q[:start] + " " + q[end:]
    if re.search(r"\bminus\b|减(?!少|轻|弱|压|低|缓|分|肥|退|速|量|负|半|免|损|法|去噪)|\w\s*−\s*\w"
                 r"|" + part + r"\s*[-–—]\s*[^\W\d_]|[^\W\d_]\s*[-–—]\s*" + part, q):
        raise ValueError(L("无法确认差值方向。请用原始组名或组码写明哪一组减哪一组。",
                           "Cannot identify the contrast. Specify both original labels or codes in subtraction order."))
    if len(pairs) > 1 or any(a == b for a, b in pairs):
        raise ValueError(L("请明确哪一组减哪一组。", "Specify a single subtraction order for two different groups."))
    return list(next(iter(pairs))) if pairs else None


def requested_order(g, question: str) -> list[str]:
    """Only an explicit subtraction authorizes a model-supplied order."""
    q, names = _aliases(g, _norm(question))
    return [g.level_names[i] for i in (_direction(names, q) or [])]


def resolve(g, step, question: str) -> dict:
    """Persist raw levels rather than display labels or recode indices."""
    row = step.get("row", "auto")
    if row not in ("auto", "welch", "pooled"):
        raise ValueError(L("独立样本 t 的 row 只接受 auto、welch 或 pooled。", "Use auto, welch or pooled for row."))
    q, names = _aliases(g, _norm(question))
    requested = _row(q, selecting=True)
    if requested and row not in ("auto", requested):
        raise ValueError(L("检验行与问题冲突，请确认 Welch 或等方差行。", "The row conflicts with the question. Confirm Welch or pooled."))
    row = requested or row
    direction = _direction(names, q)
    if "order" in step:
        order = step["order"]
        if not isinstance(order, list) or len(order) != 2:
            raise ValueError(L("order 需要两组，按第一组减第二组排列。", "Set order to [first group, second group] for first minus second."))
        selected = [_index(g, v) for v in order]
        if sorted(selected) != [0, 1] or (direction is not None and selected != direction):
            raise ValueError(L("两组重复或与问题中的差值方向冲突，请确认组序。", "Duplicate groups or conflicting subtraction order. Confirm the two groups."))
        direction = selected
    if row == "auto" and direction is None:
        return {}
    indices = direction or [0, 1]
    keys = _keys(g)
    return {"row": row, "order": [keys[i] for i in indices]}


def indices(g, choice):
    return [1, 0] if choice and choice["order"][0] == _keys(g)[1] else [0, 1]


def name(row):
    return {"welch": L("Welch（不假定等方差）", "Welch (equal variances not assumed)"),
            "pooled": L("等方差", "pooled (equal variances assumed)"),
            "auto": L("按莱文检验选行", "automatic selection by Levene's test")}[row]
