"""Read one explicit case scope and one bivariate correlation from a request.

This positive grammar serves the optional confirmation path. A failed match
says nothing about the sample. Nothing here selects cases or runs a plan.
"""

import re
import unicodedata

from . import ai
from .recognize import MISSING_WORDS


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).lower().split())


_DIGITS = "零一二三四五六七八九"
_NUMBER = r"(?:[1-9][0-9]{0,8}|[一二三四五六七八九两十百零〇]{1,6})"
_SLICE = re.compile(
    rf"(?:按当前顺序)?(?:只|仅)?(?:使用|取|用|把|看|选取)?(?P<zh>最前|最后|前|后)\s*(?P<n>{_NUMBER})\s*"
    r"(?:行(?:数据)?|人|[个份条名位]?\s*(?:样本|个案|问卷|答卷|记录|学生|被试|受试者|受访者))(?:拿来|来)?"
    r"|\b(?:(?:using|use|in|for|on|among|with) )?(?:only )?(?:the )?(?P<en>first|last) (?P<count>[1-9][0-9]{0,8}) "
    r"(?:cases?|rows?|records?|observations?|participants?|subjects?|students?|respondents?|responses?|questionnaires?)"
    r"(?: only)?(?: to| for)?\b", re.ASCII)


def _number(text: str) -> int:
    """Accept unambiguous counts only. In particular, 一百二 could mean 120."""
    if text.isascii():
        return int(text)
    text = text.replace("两", "二").replace("〇", "零")
    d = "[一二三四五六七八九]"
    match = re.fullmatch(rf"(?:({d})百)?(?:({d}?)十({d}?)|(零?{d}))?", text)
    if not match:
        return 0
    hundreds, tens, units, rest = match.groups()
    if (rest and bool(hundreds) != rest.startswith("零")) or (hundreds and tens == ""):
        return 0
    return (100 * _DIGITS.index(hundreds or "零") + 10 * _DIGITS.index("一" if tens == "" else tens or "零")
            + _DIGITS.index((units or rest or "零")[-1]))


_SEX = (set(ai._SEX_LABELS[0]) | {"men", "man", "males", "boys", "男同学", "男学生"},
        set(ai._SEX_LABELS[1]) | {"women", "woman", "females", "girls", "女同学", "女学生"})
_FIELDS = ({"gender", "sex", "性别"}, {"grade", "year of study", "年级"})


def _labels(v: dict, setup: dict) -> list[str] | None:
    """Keep only categories that can be bound to distinct, exact numeric codes."""
    codes, labels = v.get("levels"), v.get("value_labels")
    if (v.get("kind") != "numeric" or v.get("role") not in {"demographic", "other"}
            or not isinstance(codes, list) or not 2 <= len(codes) == v.get("unique") <= 12
            or not isinstance(labels, dict) or not re.fullmatch(r"[^\W\d]\w*", v.get("name", ""))):
        return None
    if any(type(c) not in (int, float) or not abs(c) < 2**53 or not float(c).is_integer() for c in codes):
        return None
    if len(set(codes)) != len(codes):
        return None
    if any(m["variable"] == v["name"] and m["value"] in codes for m in setup.get("missing", [])):
        return None
    values = [labels.get(str(c)) for c in codes]
    if any(not isinstance(t, str) or not 1 <= len(t) <= 65 or t != " ".join(t.split())
           or t.isnumeric() or MISSING_WORDS.search(t)
           for t in values):
        return None
    return values if len(set(map(_normalize, values))) == len(values) else None


def _tokens(q: str, profile: dict, setup: dict):
    """Replace one field by # and its levels by ~, retaining source identities."""
    terms = {}
    ambiguous = {word for s in setup.get("scales", []) for word in (s["id"].lower(), *ai._terms(s["name"]))}
    for v in profile["variables"]:
        names = {_normalize(v["name"]), *ai._terms(v.get("label") or v["name"])}
        for aliases in _FIELDS:
            if names & aliases:
                names.update(aliases)
        if not (values := _labels(v, setup)):
            # Even a field we cannot use can make a name ambiguous.
            ambiguous.update(names)
            if v.get("role") not in {"item", "id"}:
                raw = [*v.get("value_labels", {}).values(), *v.get("levels", [])]
                ambiguous.update(_normalize(t) for t in raw if isinstance(t, str))
            continue
        labels = list(map(_normalize, values))
        binary = len(labels) == 2 and all(group.intersection(labels) for group in _SEX)
        for index, label in enumerate(labels):
            words = next(group for group in _SEX if label in group) if binary else {label}
            for word in words:
                if word in q:
                    terms.setdefault(word, []).append((v["name"], values, index))
        for name in names:
            if name and name in q:
                terms.setdefault(name, []).append((v["name"], values, None))
    if not terms:
        return None

    def literal(word):
        term = re.escape(word)
        if word == "a":
            # A is also an article immediately before an analysis name.
            term += r"(?! (?:pearson |spearman |separate )?correlations?\b)"
        return rf"(?<![a-z0-9_]){term}(?![a-z0-9_])" if word.isascii() else term

    pattern = "|".join(map(literal, sorted(terms, key=len, reverse=True)))
    pieces, selected, field, end = [], set(), "", 0
    for match in re.finditer(pattern, q):
        hits = terms[match[0]]
        if len(hits) != 1 or match[0] in ambiguous:
            return None
        name, values, index = hits[0]
        if (field and field != name) or index in selected:
            return None
        field = name
        if index is not None:
            selected.add(index)
        pieces.extend((q[end:match.start()], "#" if index is None else "~"))
        end = match.end()
    if not field:
        return None
    pieces.append(q[end:])
    # Only unwrap matching quotes around a complete, uniquely resolved label.
    text = re.sub(r"""“~”|‘~’|「~」|『~』|"~"|'~'""", "~", "".join(pieces))
    return text, field, values, [t for i, t in enumerate(values) if i in selected]


_LIST = r"~(?:\s*(?:和|与|及|、|,|and|&)\s*~)*"
_ZH_FIELD = r"(?:按(?:照)?|分)\s*#(?:分组|分层|分开)?"
_BY_FIELD = re.compile(
    rf"{_ZH_FIELD}|(?:在)?(?:每个?|各个?)\s*#(?:内|中)?"
    r"|\b(?:split|stratify) (?:the (?:sample|data) )?by #(?: and\b)?"
    r"|\b(?:separately |stratified )?(?:by|within each|for each|per) (?:(?:level|value|category) of )?#", re.ASCII)
# A redundant grouping field is safe only when _tokens identified one field
# and _scope verified that the named levels exhaust its dictionary.
_BY_LEVEL = re.compile(
    rf"(?:{_ZH_FIELD}(?:计算|分析|求|算(?:一下)?)?\s*,?\s*)?"
    rf"(?:把|在)?(?:~~|{_LIST})(?:中|内)?(?:分开|分别|各自?(?:算一次)?)(?:的)?|(?:分别|分开)(?:在|对)?{_LIST}"
    rf"|(?:\bseparately |(?<=\bseparate correlations ))(?:for|in) {_LIST}"
    rf"|(?:\bfor )?{_LIST} separately\b", re.ASCII)
_POOL = re.compile(r"合在一起|合并|合起来|一起算|\b(?:pool|combine)\b", re.ASCII)
_INCLUDE = re.compile(
    rf"(?:只|仅|光|单独)(?:看|分析|用|保留|纳入|选取|在|对|限于?)?\s*(?:#(?:为|是))?{_LIST}"
    rf"(?:的)?(?:学生|同学|样本|人群|记录|个案|观测值)?(?:中|里|内|的话)?"
    r"|在~(?:学生|同学|样本|人群)?(?:中|里|内)"
    rf"|合并{_LIST}|(?:把)?{_LIST}(?:合在一起|合并|合起来|一起算)"
    rf"|\b(?:only )?(?:use|using|for|among|in|within|on) (?:only )?(?:the )?{_LIST}"
    rf"(?: (?:students|participants|respondents|group))?(?: only)?(?: to| for)?"
    rf"|\b(?:pool|combine|only(?: include)?|restrict to) {_LIST}(?: to| for)?|{_LIST} only\b", re.ASCII)
_GROUP_COUNT = re.compile(rf",?(?:看|给出|显示)({_NUMBER})组结果$")


def _mark(q: str, match: re.Match) -> str:
    # Preserve position so a qualifier embedded in just one target cannot
    # silently become a common case restriction on both variables.
    return q[:match.start()] + " § " + q[match.end():]


def _scope(q: str, profile: dict, setup: dict):
    if match := _SLICE.search(q):
        limit = _number(match["n"] or match["count"])
        if not 2 < limit < profile.get("rows", 0):
            return None
        mode = "first" if match["zh"] in {"前", "最前"} or match["en"] == "first" else "last"
        return _mark(q, match), mode, "", [], limit

    tokens = _tokens(q, profile, setup)
    if not tokens:
        return None
    q, field, levels, named = tokens
    if not named or named == levels:
        if count := _GROUP_COUNT.search(q):
            if _number(count[1]) != len(levels):
                return None
            q = q[:count.start()]
        split = _BY_LEVEL if named else _BY_FIELD
        if match := split.search(q):
            return _mark(q, match), "split", field, levels, 0
    elif match := _INCLUDE.search(q):
        # Only a complement of this same dimension is redundant with inclusion.
        q = re.sub(r",?(?:其他|其余)#(?:不算|不看|不纳入)$", "", q)
        if _POOL.search(match[0]) and len(named) == 1:
            return None
        if len(named) > 1 and not (_POOL.search(match[0]) or re.search(r"只|仅|\b(?:only|restrict to)\b", match[0])):
            return None
        return _mark(q, match), "include", field, named, 0
    return None


_METHOD = re.compile(r"\b(?:spearman(?:['’]s)?(?: rank)?|pearson(?:['’]s)?)\b|斯[皮庇]尔[曼门](?:秩|等级)?|皮尔[逊森]", re.ASCII)
_PAIR = r"@(?:量表|得分|总分|scores?)?(?:和|与|跟|及|、|,|&|and|with)@(?:量表|得分|总分|scores?)?"
_CORRELATION = re.compile(
    rf"(?:请|帮我|我想|看|算(?:一下)?|计算|分析|做|求|进行|检验)*+"
    rf"(?:{_PAIR}(?:之间)?(?:的|做|算|是否|是否有|有|有没有)?(?:相关(?:性|系数|分析)?|关系|关联)"
    rf"|(?:相关(?:性|系数|分析)?)[,：:]?{_PAIR})(?:是多少|如何|吗|呢)?"
    rf"|(?:(?:could|can|would)you)?(?:please)?(?:calculate|compute|run|show|report|find|test|what(?:is|'s))?(?:the|a)?"
    rf"(?:(?:correlations?(?:coefficient)?|relationship)(?:between|of|for)?{_PAIR}|correlate{_PAIR})"
    rf"|(?:are)?{_PAIR}(?:correlated|related)|(?:is|does)?@(?:correlatewith|correlatedwith|relatedto)@")


def _analysis(q: str, profile: dict, setup: dict, split: bool):
    if split:
        q = re.sub(r"分别|各自|单独|\bseparate(?:ly)?\b", " ", q, count=1, flags=re.ASCII)
    fields, text = ai._match_request(q, profile, setup)
    if len(fields) != 2 or text.count("@") != 2 or any(f["groups"] for f in fields):
        return None
    targets = [f["key"] for f in fields]
    if text.count("§") != 1 or "§" in text.split("@")[1]:
        return None
    if split:
        # The group clause may precede the question ending, e.g. “相关，男女各是多少”.
        text = re.sub(r",\s*§\s*(?=是多少$|如何$|呢$)", "", text)
    text = text.replace("§", "").strip()
    for key, tail in zip(targets, text.split("@")[1:]):
        variables = [v for v in profile["variables"] if v["name"].lower() == key.lower()]
        scales = [s for s in setup.get("scales", []) if s["id"].lower() == key.lower()]
        if len(variables) + len(scales) != 1:
            return None
        if tail.lstrip().startswith("总分") and (not scales or scales[0].get("score") == "mean"):
            return None
        if variables:
            v = variables[0]
            if (v["kind"] != "numeric" or v["role"] not in {"other", "demographic"}
                    or v["unique"] <= 2 or v["value_labels"]):
                return None
    method = _METHOD.search(text)
    kind = "spearman" if method and method[0].startswith(("spearman", "斯")) else "pearson"
    text = _METHOD.sub("", text, count=1)
    clause = re.sub(r"^(请|please)\s*,", "", text)
    if _CORRELATION.fullmatch(re.sub(r"\s+", "", clause).strip(",")):
        return targets, kind
    return None


def parse(question: str, profile: dict, setup: dict) -> dict | None:
    """Return the complete requested scope or abstain, without consulting a plan."""
    if not isinstance(question, str) or not isinstance(profile, dict) or not isinstance(setup, dict):
        return None
    q = _normalize(question).rstrip(".。!?")
    if not q or any(c in q for c in "@#~§") or ai._FULL_SAMPLE.search(q):
        return None
    try:
        scope = _scope(q, profile, setup)
        if scope:
            rest, mode, field, levels, limit = scope
            if analysis := _analysis(rest, profile, setup, mode == "split"):
                targets, kind = analysis
                return {"mode": mode, "field": field, "levels": levels, "limit": limit,
                        "targets": targets, "kind": kind}
    except (ai._NameIssue, KeyError, TypeError, AttributeError):
        # Ambiguous names and incomplete profiles cannot certify a scope.
        return None
    return None
