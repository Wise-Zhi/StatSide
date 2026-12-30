"""Extract one explicit case selection without interpreting the analysis.

Only scope phrases are matched against the local dictionary. Other occurrences
of the same names (predictors, contrasts, adjustments) stay in the question.
"""

import re
import unicodedata
from dataclasses import dataclass

from . import ai, scope, selection
from .lang import L


class ScopeError(ValueError):
    """A case request cannot safely be represented by one selection."""


def _unclear():
    return ScopeError(L("无法核实样本范围。请用数据中的字段和组名写明一个筛选或分组条件。",
                        "Cannot verify the sample. Specify one filter or split using the field and group labels in the data."))


def _compound():
    return ScopeError(L("样本条件有冲突或包含多个限制。请每次只指定一个样本范围。",
                        "Conflicting or multiple sample restrictions. Specify only one sample at a time."))


_YEARS = (
    {"大一", "freshman", "freshmen", "first year", "first-year"},
    {"大二", "sophomore", "sophomores", "second year", "second-year"},
    {"大三", "junior", "juniors", "third year", "third-year"},
    {"大四", "senior", "seniors", "fourth year", "fourth-year"},
)
_SEX = tuple(words | {s + "组" for s in words if len(s) == 1} for words in selection._SEX)
_AGE = set(ai._terms("age"))


def _terms(variable):
    label = re.sub(r"^\s*\d+\s*[、.．:：]\s*|您的|你的|所在|^(?:what is )?your ", "",
                   variable.get("label") or "", flags=re.I).rstrip("?？")
    terms = {selection._normalize(w) for w in (variable["name"], *ai._terms(label)) if w}
    if re.fullmatch(r"年龄\s*\(周?岁\)|age\s*(?:\(years?\)|in years)", selection._normalize(label)):
        terms.update(_AGE)
    for aliases in (*selection._FIELDS, _AGE):
        if terms & aliases:
            terms.update(aliases)
    return terms


def _dictionary(q, variables, setup):
    """Index even unusable fields, so they cannot silently disambiguate a name."""
    words = {}

    def add(word, field, value=None):
        if word and word in q:
            words.setdefault(word, set()).add((field, value))

    for scale in setup.get("scales", []):
        for word in (scale.get("id", ""), *ai._terms(scale.get("name") or "")):
            add(selection._normalize(word), -1)
    for i, v in enumerate(variables):
        terms = _terms(v)
        for word in terms:
            add(word, i)
        if v.get("role") in {"item", "id"}:
            continue
        labels = list((v.get("value_labels") or {}).values())
        labels.extend(t for t in v.get("levels", []) if isinstance(t, str))
        values = {t: selection._normalize(t) for t in labels if isinstance(t, str)}
        names = set(values.values())
        aliases = ()
        if len(names) == 2 and all(names & group for group in _SEX):
            aliases = _SEX
        elif terms & selection._FIELDS[1]:
            aliases = _YEARS
        for value, name in values.items():
            if not name.isnumeric():
                add(name, i, value)
            for group in aliases:
                if name in group:
                    for word in group:
                        add(word, i, value)
    return words


def _mask(question, variables, setup):
    """Match normalized text while retaining offsets into the exact original."""
    chars, offsets = [], []
    for index, char in enumerate(question):
        for c in unicodedata.normalize("NFKC", char).lower():
            if c.isspace() and chars and chars[-1] == " ":
                continue
            chars.append(" " if c.isspace() else c)
            offsets.append(index)
    q = "".join(chars)
    words = _dictionary(q, variables, setup)
    # Only locally generated markers can represent fields (#) or labels (~).
    text = list(re.sub("[#~@]", "\ufffd", q))
    hits = {}
    if words:
        pattern = "|".join(scope._term(w) for w in sorted(words, key=lambda t: (-len(t), t)))
        for m in reversed(list(re.finditer(pattern, q))):
            choices = words[m[0]]
            marker = "~" if any(label is not None for _, label in choices) else "#"
            # A scale and an unlabelled score column can share the same ID.
            # Neither is evidence of groups. Keep real label conflicts visible.
            if (-1, None) in choices and not any(
                    i >= 0 and (variables[i].get("value_labels") or variables[i].get("kind") == "string")
                    for i, _ in choices):
                marker = "@"
            hits[offsets[m.start()]] = choices
            text[m.start():m.end()] = [marker]
            del offsets[m.start() + 1:m.end()]
    # A number is a level only in an explicit equality on a labelled field.
    # Never infer a code from a label's position, or accept a decimal prefix.
    for m in reversed(list(_CODE.finditer("".join(text)))):
        choices = hits[offsets[m.start()]]
        if len(choices) != 1:
            raise _unclear()
        i, _ = next(iter(choices))
        v = variables[i]
        value = v.get("value_labels", {}).get(m[1])
        if value is None or int(m[1]) not in v.get("levels", []):
            raise _unclear()
        hits[offsets[m.start(1)]] = {(i, value)}
        text[m.start(1):m.end()] = ["~"]
        del offsets[m.start(1) + 1:m.end()]
    offsets.append(len(question))
    return "".join(text), offsets, hits


@dataclass(frozen=True)
class _Clause:
    start: int
    end: int
    mode: str
    limit: int = 0


def _bind(clause, text, offsets, hits, variables, profile, setup):
    mode = clause.mode
    if mode in {"first", "last"}:
        if not 1 <= clause.limit < profile.get("rows", 0):
            raise _unclear()
        return mode, "", []
    field = None
    named = []
    for pos in range(clause.start, clause.end):
        if text[pos] not in "#~":
            continue
        choices = hits[offsets[pos]]
        if field is not None and text[pos] == "~":
            choices = {entry for entry in choices if entry[0] == field}
        if len(choices) != 1:
            raise _unclear()
        i, label = next(iter(choices))
        if i < 0 or field not in (None, i) or label in named:
            raise _unclear()
        field = i
        if label is not None:
            named.append(label)
    if mode in {"at_least", "at_most"}:
        if field is None:
            candidates = [i for i, v in enumerate(variables) if _terms(v) & _AGE]
            if len(candidates) != 1:
                raise _unclear()
            field, = candidates
        v = variables[field]
        if (v.get("kind") != "numeric" or v.get("role") not in {"other", "demographic"}
                or v.get("value_labels") or not re.fullmatch(r"[^\W\d]\w*", v["name"])
                or "岁" in text[clause.start:clause.end] and not _terms(v) & _AGE):
            raise _unclear()
        return mode, v["name"], []
    if field is None:
        raise _unclear()
    v = variables[field]
    levels = selection._labels(v, setup)
    if not levels or not set(named) <= set(levels):
        raise _unclear()
    if re.search(rf"{_VALUE}{_RANGE}{_LEVEL}", text[clause.start:clause.end]):
        # Only expand an explicit ordered academic-year range. Dictionary
        # order alone gives no ordering semantics to arbitrary categories.
        years = {n: label for label in levels for n, aliases in enumerate(_YEARS)
                 if selection._normalize(label) in aliases}
        if not _terms(v) & selection._FIELDS[1] or len(named) != 2 or len(years) != len(levels):
            raise _unclear()
        start, end = [next(n for n, label in years.items() if label == name) for name in named]
        if start >= end or not set(range(start, end + 1)) <= years.keys():
            raise _unclear()
        named = [years[n] for n in range(start, end + 1)]
    if mode == "split":
        if named and len(named) != len(levels):
            raise _compound()
        return mode, v["name"], levels
    # "Look only at the difference between A and B" limits the report,
    # not the sample, when A and B exhaust this comparison factor.
    if mode == "include":
        if _ORDER.fullmatch(text[clause.start:clause.end]):
            if len(levels) != 2:
                raise _unclear()
            return None, "", []
        if len(named) == 2 and (difference := _DIFFERENCE.fullmatch(text.strip())) and not difference["measure"]:
            return None, "", []
        if (len(named) == len(levels) and scope._CONTRAST.search(text)
                and text[clause.start:clause.end].startswith(("只看", "仅看", "只研究", "在"))):
            return None, "", []
    pooling = mode == "include" and (
        re.search(r"合并|合在一起|合起来|一起|\b(?:pool|combine)\b", text[clause.start:clause.end], re.ASCII)
        or re.match(r" combined\b", text[clause.end:], re.ASCII))
    if mode == "exclude" or pooling and len(named) == len(levels):
        # SELECT IF on the remaining labels also drops missing cases. Only
        # complement when the snapshot proves all rows have a known value.
        rows = profile.get("rows")
        if (not rows or v.get("missing", 0) != 0 or v.get("valid", rows) != rows
                or not ("missing" in v or "valid" in v)
                or any(m["variable"] == v["name"] for m in setup.get("missing", []))):
            raise ScopeError(L("无法确认缺失个案的处理方式。请直接列出要保留的组。",
                               "Missing cases make this selection ambiguous. List the groups to keep instead."))
        if pooling:
            return None, "", []
    if not named or len(named) >= len(levels):
        raise _unclear()
    return "include", v["name"], [t for t in levels if (t in named) != (mode == "exclude")]


_SLICE = re.compile(
    rf"(?:按当前顺序)?(?:只|仅|限)?(?:使用|取|用|把|看|选取|保留|分析)?\s*"
    rf"(?P<zh>最?前|最?后|最初|末尾)面?\s*(?P<n>{selection._NUMBER})\s*"
    r"(?:行(?:数据)?|人|例|[个份条名位]?\s*(?:样本|个案|问卷|答卷|记录|数据|学生|被试|受试者|受访者)|[条份](?=$|[,;。!?\s]))"
    r"(?:拿来|来)?"
    rf"|\b(?:only )?(?:(?:using|use|in|for|on|among|with|take|keep|select) )?(?:only )?(?:the )?"
    rf"(?P<en>first|last) (?P<count>[1-9][0-9]{{0,8}}) (?:survey )?{scope._RECORD}\b(?: only\b)?", re.ASCII)

_EQ = r"#\s*(?:为|是|等于|=|is|equals?)\s*"
_CODE = re.compile(rf"{_EQ}(-?[0-9]{{1,16}})(?![a-z0-9_]|\.\d)")
_VALUE = r"""(?:“~”|‘~’|「~」|『~』|"~"|'~'|~)"""
_LEVEL = rf"(?:{_EQ})?{_VALUE}"
_RANGE = r"(?:到|至| through | to )"
_JOIN = rf"(?:\s*(?:和|与|跟|及|以及|或|、|,(?: and)?|and|or|&)\s*|{_RANGE})"
_LIST = rf"{_LEVEL}(?:{_JOIN}{_LEVEL})*"
_PAIR = rf"(?:~~|{_LEVEL}(?:{_JOIN}{_LEVEL})+)"
_PEOPLE = r"(?:学生|新生|同学|样本|人群|个案|记录|受试者|受访者|被试|观测值|问卷|答卷|组)"
_EN_PEOPLE = rf"(?: (?:{scope._RECORD}|groups?))?"
_ZH_GROUP = rf"(?:~~|{_LIST})(?:(?:的)?{_PEOPLE})?(?:中|里|内)?"
_EN_GROUP = rf"(?:(?:the|all) )?{_LIST}{_EN_PEOPLE}"

_MINIMUM = r"(?:>=|≥|≧|不低于|不少于|不小于|至少|at least|no less than|not less than)"
_MAXIMUM = r"(?:<=|≤|≦|不高于|不超过|不大于|至多|最多|at most|no more than|not more than)"
_INTEGER = rf"(?:0|{selection._NUMBER})(?![a-z0-9零一二三四五六七八九十百千万]|\s*[.,]\d|\s*%)"
_THRESHOLD = re.compile(
    r"(?:(?:只|仅)(?:看|在|用|分析|保留|纳入|选择|选取|限于?)?|(?:在|保留|纳入|选择|选取|限于?)|"
    r"\b(?:only )?(?:(?:use|using|keep|include|among|in|for|on|where|with|select) )?(?:only )?"
    rf"(?:(?:people|those|{scope._RECORD}) )?(?:(?:with|where|whose) )?)?"
    rf"(?:"
    rf"(?:#|\baged)\s*(?:is )?(?P<op>{_MINIMUM}|{_MAXIMUM})\s*(?P<n>{_INTEGER})(?:周?岁|年| years?(?: old)?)?"
    rf"|(?:#\s*)?(?:年满|满)\s*(?P<age>{_INTEGER})\s*周?岁"
    rf"|(?:#\s*)?(?P<years>{_INTEGER})\s*周?岁及以(?P<side>上|下)"
    rf"|(?:\baged |# )(?P<count>{_INTEGER})(?: years?)? (?:or|and) (?P<direction>older|younger|above|below)\b"
    rf")(?:(?:的)?{_PEOPLE})?(?:中|内|里)?(?:的)?(?: only\b)?", re.ASCII)


def _thresholds(text):
    for m in _THRESHOLD.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        if (_NEGATIVE.search(before) or re.search(r"(?:未|不|没|排除|剔除|去掉|exclude|except|without|[≥≤<>=])\s*$", before)
                or re.search(r"\d\s*(?:到|至|[-–—]|to|through)\s*$", before)
                or re.match(r"\s*[,;]?\s*(?:[<>=≥≤%~]|到|至|且|并且|之间|(?:[-–—]|to|through)\s*\d)", after)):
            raise _unclear()
        number = m["n"] or m["age"] or m["years"] or m["count"]
        limit = selection._number(number)
        if limit > 1_000_000 or not limit and number != "0":
            raise _unclear()
        lower = m["age"] or m["side"] == "上" or m["direction"] in {"older", "above"} or (
            m["op"] and re.fullmatch(_MINIMUM, m["op"]))
        yield _Clause(*m.span(), "at_least" if lower else "at_most", limit)


_SPLIT = re.compile(
    r"(?:按(?:照)?\s*#\s*(?:分组|分层|分开|分(?!别))\s*[,;]?\s*(?:分别|各自|单独)?"
    r"|按(?:照)?\s*#\s*(?:分别|各自|单独)|(?<![总均区])分\s*#(?:分别|单独)?"
    r"|(?:在)?(?:每一?个?|各个?)\s*#(?:中|内|里)(?:\s*,?\s*(?:分别|各自|单独))?"
    r"|(?:每个?|各个?)\s*#(?:分别|各自|单独)|每一?个?\s*#(?=做|用|跑|进行|计算|分析))"
    rf"|(?:把|将|在|按)?{_PAIR}(?:{_PEOPLE})?(?:中|内|两组)?(?:分开|分别|各自?|单独)(?:\s*,?\s*分别)?"
    rf"|(?:分别在|分开对|分别对){_PAIR}(?:{_PEOPLE})?(?:中|内)?"
    r"|\b(?:split(?:ting)?|stratif(?:y|ied|ying)|grouped)(?: (?:the )?(?:data|sample|analysis|file))? by #(?: and\b)?"
    r"|\b(?:separately )?(?:(?:for|in|within|across|by) )?(?:each|every|per) "
    r"(?:(?:level|value|category|group) of |of the )?#(?: separately\b)?"
    r"|\bseparately (?:by|for|within|in) #"
    r"|\bby # separately\b(?! (?:for|in|by|within)\b)"
    rf"|\bseparately (?:for|in|within|by) (?:the )?{_PAIR}{_EN_PEOPLE}"
    rf"|(?:\b(?:for|in) )?{_PAIR}{_EN_PEOPLE} separately\b(?! for\b)", re.ASCII)
_EXCLUDE = re.compile(
    rf"(?:排除|剔除|去掉|去除|删掉|删除|筛掉|不含|不包括|不包含|不带|不纳入|不看|不算|不要|除去|除了?)\s*(?:掉|了|所有|全部)?\s*"
    rf"{_ZH_GROUP}(?:以?外|以?后)?"
    rf"|(?:把|将)?{_ZH_GROUP}(?:先)?(?:排除|剔除|去掉|删掉|不纳入|不算|除外)(?:以?后)?"
    rf"|\bleave {_EN_GROUP} out\b"
    rf"|\b(?:after )?(?:exclud(?:e|ing)|except(?: for)?|without|omit(?:ting)?|remov(?:e|ing)|drop(?:ping)?|leave out"
    rf"|all but|(?:do not|don['’]t) include) "
    rf"(?:(?:those|{scope._RECORD}) (?:in|with|where) )?{_EN_GROUP}", re.ASCII)
_ORDER = re.compile(r"(?:只|仅)看\s*~\s*(?:减去?|[-−])\s*~")
_INCLUDE = re.compile(
    rf"{_ORDER.pattern}"
    rf"|(?:(?:只|仅|光|专门|单独)(?:看|分析|使用|用|选取?|取|保留|纳入|包含|研究|考虑|在|对|限于?|针对)?"
    rf"|限于?|限定|针对|筛选出?|纳入|保留|合并)\s*{_ZH_GROUP}(?:的|的话)?"
    rf"|(?:在|于)?{_LIST}(?:{_PEOPLE})?(?:当?中|里|内)(?:的)?"
    rf"|(?:把|将)?{_PAIR}(?:合并|合在一起|合起来|一起)"
    rf"|\b(?:only(?: (?:for|in|use|include|keep|among|analy[sz]e))?|(?:use|using|include|keep|among|amongst|within|in|for|on|where|pool|combine)"
    rf"(?: only)?|(?:restrict|limit)(?:ed| (?:the )?(?:analysis|sample))? to) +"
    rf"(?:(?:{scope._RECORD}|those) (?:with|in|where) )?{_EN_GROUP}(?: only\b)?"
    rf"|{_LIST}{_EN_PEOPLE} only\b", re.ASCII)
_ASSIGNMENT = re.compile(rf"{_EQ}{_VALUE}(?:{_JOIN}{_LEVEL})*(?:(?:的)?{_PEOPLE})?", re.ASCII)

_UNSUPPORTED = re.compile(
    rf"{scope._COUNT}\s*岁|(?:年满|未满|至少|至多)\s*\d|"
    rf"\b(?:aged? +|over |under |at least |at most |older than |younger than )\d|"
    rf"\b\d+[ -]year[ -]olds?\b|[#@]\s*(?:{scope._OP}|为\s*\d|是\s*\d|is \d)|\d\s*[<>≤≥]=?\s*#"
    r"|[a-z_\u4e00-\u9fff]\s*(?:[<>]=?|[≠≤≥])\s*\d|#\s+\d+\b"
    r"|排序|随机抽|抽取样本|\b(?:sort(?:ed|ing)? by|random(?:ly)? (?:sample|select|pick))\b"
    r"|(?:前|后)\s*\d+\s*(?:%|和后)|\b(?:first|last) \d+ (?:and|or|percent|%)"
    r"|按[^,;。!?]{1,24}(?:和|与|、|及)[^,;。!?]{1,15}(?:分别|分开|分层|分组)"
    r"|\b(?:each|every|(?:split|stratify|stratified)(?: the \w+)? by) # (?:and|or|&) #"
    r"|\b(?:where|if|with) # (?:is|equals?) (?!~)[a-z]+", re.ASCII)
_UNRESOLVED = re.compile(
    rf"(?:{scope._EXCLUDE})\s*(?:{scope._GROUP}|{scope._CASES}|~|[前后]\d)"
    rf"|(?:{scope._ONLY})\s*(?:{scope._GROUP}|~|(?:有效|完整){scope._CASES})"
    r"|(?:只|仅)(?:纳入|保留|筛选|限于)|按[^#,;。!?]{1,16}(?:分别|分开|分层|分组)"
    r"|\b(?:only include|filter (?:to|out|by)|select if|restrict (?:the sample )?to|stratify by|split by)\b"
    r"|\b(?:for|within|in) each (?!item|scale|variable|test|measure|outcome|predictor|score)[a-z]+"
    r"|(?:只|仅)(?:看|用|选|分析)?(?:新生|[高中低]年级|研究生|本科生|[^,;。!?]{1,8}(?:人群|学生|样本))"
    r"|(?:其他|其余)#(?:也|不)|\b(?:where|if) # (?:is|equals?) "
    r"|(?:排除|剔除|删掉|去掉)(?![^,;。!?]*(?:影响|作用|效应))[^,;。!?]+后", re.ASCII)


_PAIR_RE = re.compile(_PAIR, re.ASCII)
_FOLLOWUP = re.compile(scope._followup("~"), re.ASCII)
_BARE = re.compile(rf"(?:^|(?<=[,;。!?])) *(?:对|针对)?{_LEVEL}(?:{_PEOPLE})?的")
_NEGATIVE = re.compile(r"(?:不(?:要|用|需(?:要)?)?|无需|别|勿|\b(?:not|never|don['’]t|without|avoid)"
                       r"(?: (?:analy[sz]e|run|perform|separate|split|splitting|grouping)(?: \w+){0,2})? )\s*$", re.ASCII)
_EXTRA = re.compile(r"\s*(?:和|与|或|以及|、|到|至|~|的?~|[“”「」]|(?:and|or|who|whose|with|without|that|through|"
                    r"aged?|over|under|except|where|eligible|having|excluding|but|provided|if)\b|&)", re.ASCII)
_BY = re.compile(r"按(?:照)?\s*#|\bby #", re.ASCII)
_FULL = re.compile(r"(?:只|仅)(?:看|用|分析|纳入|保留)?(?:全(?:部)?样本|所有(?:人|样本|受访者))"
                   r"|\bonly (?:include|use|keep) (?:all (?:cases|participants|respondents)|"
                   r"(?:the )?(?:whole|full|entire) (?:sample|dataset|data set))\b", re.ASCII)
_AND_ACTION = re.compile(r" and (?=(?:compare|run|fit|describe|calculate|compute|test|analy[sz]e)\b)", re.ASCII)
_DIFFERENCE = re.compile(rf"(?:请)?(?:只|仅)(?:研究|看)(?:~|{scope._GROUP})(?:和|与|跟)(?:~|{scope._GROUP})"
                         r"的?(?:差异|差别|差值方向|(?P<measure>[@#](?:总分|得分)?谁更?[高低]))[。!?]*")
_FOCUS = re.compile(
    r"(?:只|仅|光|专门)(?:看|分析|研究|考虑|使用|用|针对|选取|在|对)|限定于?|限于"
    r"|\b(?:include only|use only|keep only|only (?:include|keep|use|consider|analy[sz]e))\b", re.ASCII)
_MEASURE = re.compile(
    r"(?:[#@](?:量表|得分|总分|分数|均值|平均分)?(?:\s*(?:和|与|及|、|and|&)\s*)?)+"
    r"|(?:显著性|效应量|均值|平均分|标准差|置信区间|差值方向|p\s*值|结果|报告|welch(?:行)?)"
    r"|(?:the )?(?:p[- ]?values?|means?|results?|effect sizes?|confidence intervals?)")


def _unknown_before_contrast(text):
    """An unrecognized population can precede an otherwise complete contrast."""
    for m in _FOCUS.finditer(text):
        tail = text[m.end():].lstrip()
        contrast = scope._CONTRAST.search(tail)
        if not contrast or _NEGATIVE.search(text[:m.start()]):
            continue
        subject = re.split(r"[,;。.!?]|\band\b(?=\s*$)", tail[:contrast.start()], maxsplit=1)[0].strip()
        if subject and not _MEASURE.fullmatch(subject):
            return True
    return False


def _unresolved(text):
    """Remove only non-case uses of ambiguous keywords before the fallback."""
    text = _FULL.sub(" ", text)
    text = re.sub(r"\bonly include (?=[@#](?:(?:, | and )(?:[@#]|[a-z]+))* "
                  r"(?:in|as|for) (?:the |a )?(?:regression|model|predictors?|covariates?|variables?)\b)",
                  "", text, flags=re.ASCII)
    text = re.sub(r"(?:只|仅)(?:纳入|保留)(?=[@#](?:[和与、及][@#])*(?:[一二两三四五\d]个)?"
                  r"(?:自变量|预测变量|协变量|变量))", "", text)
    text = re.sub(r"\bcompare (?:the )?(?:means?|averages?|scores?) for each group\b", " ", text, flags=re.ASCII)
    # The profile may not name the sex field. A stated subtraction order
    # still identifies the two sides of the same comparison.
    text = re.sub(r"按(?:照)?性别分别(?=比较[^。;!?]*[男女](?:生|性|组)?减[男女])", " ", text)
    if _unknown_before_contrast(text) or any(
            not _NEGATIVE.search(text[:m.start()]) for m in _UNRESOLVED.finditer(text)):
        return True
    remaining = scope._WHOLE.sub(" ", text)
    return any(not _NEGATIVE.search(remaining[:m.start()])
               for pattern in (scope._UNMATCHED_FOLLOWUP, scope._UNMATCHED_EXCLUSION)
               for m in pattern.finditer(remaining))


def _comparison(text, match, offsets, hits):
    """Distinguish grouping a contrast from running it within each stratum."""
    start, end = match.span()
    before, after = text[:start], text[end:].lstrip(" ,")
    if match[0].startswith(("~", "在~")) and re.search(r"(?:比较|对比)$", before):
        return True
    if re.search(r"\bcompare\b[^,.;!?]*$", before) and match[0].startswith("for each"):
        return not re.search(r"\b(?:separate|separately|within|by|between)\b|~~", text)
    if match[0].endswith("分组") and scope._CONTRAST.search(after) and not re.search(r"[#~]", after):
        return True
    if not (match[0].startswith("按") and "#" in match[0] and after.startswith(("比较", "对比"))):
        return False
    field = hits[offsets[text.index("#", start)]]
    others = [hits[offsets[j]] for j in range(end, len(text)) if text[j] in "#~"]
    if any((i, None) in field for options in others for i, _ in options):
        return True
    return not others and ("分组" in match[0] or re.search("[和与及、]", after))


def _clauses(text, offsets, hits, variables):
    contrast = scope._CONTRAST.search(text)
    yield from _thresholds(text)
    for m in _SLICE.finditer(text):
        if _NEGATIVE.search(text[:m.start()]):
            raise _unclear()
        mode = "first" if m["zh"] in {"前", "最前", "最初"} or m["en"] == "first" else "last"
        yield _Clause(*m.span(), mode, selection._number(m["n"] or m["count"]))

    for kind, pattern in (("split", _SPLIT), ("exclude", _EXCLUDE), ("include", _INCLUDE),
                          ("condition", _ASSIGNMENT)):
        for m in pattern.finditer(text):
            before, after = text[:m.start()], text[m.end():]
            if _NEGATIVE.search(before):
                continue
            mode = kind
            if mode == "split" and _comparison(text, m, offsets, hits):
                continue
            if mode == "condition":
                if contrast and (len(_ASSIGNMENT.findall(text)) > 1 or m[0].count("~") > 1):
                    continue
                mode = "include"
            if mode == "include":
                if m[0].startswith(("in ", "for ", "on ", "among ")):
                    if re.search(r"\bseparate [^,;.!?]{1,60}$", before, re.ASCII):
                        mode = "split"
                    elif contrast and "only" not in m[0] and (m[0].count("~") > 1 or
                            re.match(r" (?:vs\.?|versus|minus|and) ", after)):
                        continue
            action = _AND_ACTION.match(after) if mode in {"include", "exclude"} else None
            yield _Clause(m.start(), m.end() + (action.end() if action else 0), mode)

    # An enumerated proper subset in a comparison names both the sample
    # and the factor. An exhaustive list (e.g. men and women) just names it.
    for m in _PAIR_RE.finditer(text):
        if not contrast:
            continue
        choices = [hits[offsets[j]] for j in range(*m.span()) if text[j] == "~"]
        common = set.intersection(*({i for i, _ in options} for options in choices))
        if not common:
            continue
        if len(common) != 1:
            raise _unclear()
        i, = common
        names = {label for options in choices for key, label in options if key == i}
        # Bare label lists used for vocabulary lookup have no column type.
        # For a profiled column, incomplete metadata must stop in _bind.
        count = variables[i].get("unique")
        if count is None and not variables[i].get("kind") and not variables[i].get("role"):
            continue
        if len(names) == len(choices) == count:
            continue
        yield _Clause(*m.span(), "factor")

    for m in _BARE.finditer(text):
        if text.count("~") == 1:
            yield _Clause(*m.span(), "include")

    # A result cue supplies context only. Consume just the label, so a more
    # explicit clause can own the same span and the method remains intact.
    for m in _FOLLOWUP.finditer(text):
        start = text.index("~", *m.span())
        yield _Clause(start, start + 1, "include")

    # Bare "by" can name a factor or predictor. Require a positive cue for
    # separate summaries and leave ordinary comparisons to their own parser.
    if not contrast and not re.search(r"预测|解释|\b(?:predict\w*|explain\w*)\b", text, re.ASCII):
        for m in _BY.finditer(text):
            if not _NEGATIVE.search(text[:m.start()]) and (scope._ACTION.search(text) or
                    re.search(r"计算|统计|分析|信度|均值|\b(?:summar\w*|analys\w*|models?)\b", text, re.ASCII)):
                yield _Clause(*m.span(), "split")


def _residual(question, left, right, clause, field):
    before, after = question[:left], question[right:]
    if clause.mode == "factor":
        return before + field + after
    if clause.mode == "split":
        before = re.sub(r"\bseparate\s+(?=[^,;.!?]{1,80}$)", "", before, count=1, flags=re.I)
    if not before.strip() or before.endswith(("请", "帮我")):
        return before.lstrip() + after.lstrip(" \t\r\n,，:：;；")
    before = before.rstrip()
    if not after.strip(" \t\r\n.。!?！？"):
        before = before.rstrip(",，:：;；")
    if after[:1].isspace() and re.search(r"[a-z0-9]$", before, re.I):
        return before + " " + after.lstrip()
    return before + after.lstrip()


def parse(question: str, profile: dict, setup: dict) -> tuple[dict | None, str]:
    """Return one verified selection and the unscoped analysis, or pause."""
    q = scope._question(question)
    if not q or scope._review(q) or re.search(r"(?:标题|段落|句子|文字)(?:改成|改为|换成)|\btitle to\b",
                                             question, re.I):
        return None, question
    variables = profile.get("variables", [])
    text, offsets, hits = _mask(scope._current_request(question), variables, setup)
    if "~" not in text and _DIFFERENCE.fullmatch(text.strip()):
        return None, question
    if _UNSUPPORTED.search(_ASSIGNMENT.sub("~", _THRESHOLD.sub(" ", text))) or scope._UNSPECIFIED_GROUP.search(q):
        raise _unclear()
    found = []
    for clause in _clauses(text, offsets, hits, variables):
        if any(c.start <= clause.start and clause.end <= c.end for c in found):
            continue
        found.append(clause)
    if len(found) > 1:
        raise _compound()
    if not found:
        if scope._SLICE.search(q) or _unresolved(text):
            raise _unclear()
        return None, question

    clause, = found
    remaining = text[:clause.start] + " " + text[clause.end:]
    mode, field, levels = _bind(clause, text, offsets, hits, variables, profile, setup)
    if ((mode and ai._FULL_SAMPLE.search(q)) or _unresolved(remaining) or scope._SLICE.search(remaining)
            or re.search(r"(?:排除|剔除|删去|去掉|除|exclude|except|without|omit|skip)\s*$", text[:clause.start])
            or re.match(r"(?:的)?[前后]\s*\d", text[clause.end:])
            or (clause.mode in {"include", "exclude", "at_least", "at_most"} and _EXTRA.match(text[clause.end:]))
            or re.search(r"~\s*$", text[:clause.start])
            or (remaining.count("~") == 1 and re.search(r"~的", remaining))):
        raise _compound()
    if mode is None:
        return None, question
    rest = _residual(question, offsets[clause.start], offsets[clause.end], clause, field)
    return {"mode": mode, "field": field, "levels": levels, "limit": clause.limit, "controls": []}, rest
