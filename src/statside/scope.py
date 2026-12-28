"""Recognise requests that need case selection or separate subgroup analyses."""

import re
import unicodedata

from .lang import L


# These complete commands already have a specific meaning in Desk.answer.
CLEAN = re.compile(r"(请|帮我)?(把它们|都)?(剔除|去掉|清理)(掉|数据|吧|了|可疑的?答卷|乱填的)*[。！]*"
                   r"|(please )?(remove|exclude|drop)( them| the| all| suspicious| bad| careless| responses| cases)*[.!]*", re.I)
RESTORE = re.compile(r"(不要?剔除|别剔除|恢复|算回来)[了吧。！]*"
                     r"|(keep|restore|add back)( them| all| everything| the| responses| cases)*[.!]*", re.I)

_GROUP = (r"[男女](?:生|性|组|同学|学生)?|大[一二三四五]|[一二三四五六]年级|(?:实验|对照|控制|[a-z]|\d{1,3})组"
          r"|\bgroup [a-z0-9]\b"
          r"|\b(?:women|men|girls?|boys?|females?|males?|freshm[ae]n|sophomores?|juniors?|seniors?"
          r"|(?:first|second|third|fourth)[- ]year students?|(?:control|treatment|experimental) group)\b")
_EXCLUDE = (r"排除|剔除|去掉|去除|删掉|删除|筛掉|不含|不包括|不纳入|不看|不算|不要算|除了?"
            r"|\b(?:exclud(?:e|ing)|except|without|omit(?:ting)?|remov(?:e|ing)|drop(?:ping)?|leave out)\b")
_CASES = (r"样本|学生|被试|受试者|答卷|个案|缺失|异常值|离群|无效|未成年|成年人"
          r"|\b(?:cases?|participants?|students?|subjects?|respondents?|responses?|observations?|rows?"
          r"|outliers?|missing|incomplete|adults?|minors?)\b")
_ONLY = (r"(?:只|仅|限)(?:限于?|在|对|用|看|要|分析|研究|算|做|取|选取?|保留|包含|包括|考虑|针对|纳入|制?于)?"
         r"|(?:光|单独|专门|单)(?:看|算|分析|用|研究|选取|对|给)"
         r"|\bonly(?: use| include| keep| analy[sz]e)?\b"
         r"|\b(?:restrict|limit)(?:ed| (?:the )?(?:analysis|sample))? to\b")
_OP = (r"(?:[=<>]=?|!=|[≠≤≥]|等于|大于|小于|超过|不低于|至少|至多|在\s*\d+\s*[-~到至]\s*\d"
       r"|\bbetween\s+\d+\s+and\s+\d|\b(?:over|under|above|below|at least|at most|greater than|less than)\s*\d)")
_ACTION = re.compile(
    r"相关|关系|联系|系数|预测|回归|信度|平均|均值|标准差|描述统计|方差分析|卡方|频数|分析一下|重新分析|再算|重算|写报告|导出"
    r"|(?:算|做|跑|分析)一(?:次|遍|回)|\bcoefficients?\b"
    r"|\b(?:correlat\w*|relationships?|pearson|spearman|predict\w*|regress\w*|means?|averages?|sd|standard deviations?"
    r"|describ\w*|descriptiv\w*|reliability|cronbach|alpha|anova|chi[- ]square|frequenc\w*|rerun|repeat|export)\b"
)
_CONTRAST = re.compile(
    r"比较|对比|差异|差别|差值|均值差|谁更?[高低]|方差分析|组间|t\s*检验"
    r"|\b(?:compar\w*|contrast\w*|differ\w*|vary|varies|versus|vs|minus|welch|t[- ]?tests?|anova)\b"
)

# Case units keep these distinct from item numbers, analysis steps and test rows.
_COUNT = r"(?:\d{1,12}|[零〇一二两三四五六七八九十百千万]{1,12})"
_CASE_UNIT = r"(?:人|例|(?:[个份条名位]\s*)?(?:有效|完整)?(?:样本|个案|问卷|答卷|记录|数据|学生|被试|受试者|受访者))"
_UNIT = rf"(?:行|{_CASE_UNIT})"
_RECORD = r"(?:cases?|rows?|records?|observations?|participants?|subjects?|students?|respondents?|responses?|questionnaires?)"
_AMOUNT = (r"(?:\d[\d,]*|(?:[a-z]+ )?(?:hundred|thousand)|one|two|three|four|five|six|seven|eight|nine"
           r"|ten|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)")
_SLICE = re.compile(
    rf"(?:[前后]面?|最[初末]|末尾)\s*{_COUNT}\s*{_UNIT}"
    rf"|第\s*{_COUNT}\s*{_CASE_UNIT}"
    rf"|(?:保留|[截选抽]?取)\s*[前后]\s*{_COUNT}\s*[条份](?=$|[,;。!?\s])"
    rf"|{_COUNT}\s*(?:{_UNIT}\s*)?[-~到至]\s*(?:第\s*)?{_COUNT}\s*(?:{_UNIT}|份)"
    rf"|\b(?:first|last|top|bottom|initial|final)\s+{_AMOUNT}\s+(?:(?:valid|complete|survey)\s+)?{_RECORD}\b"
    rf"|\b{_RECORD}\s+(?:from\s+)?#?\d+\s*(?:[-~:]|to|through|thru)\s*#?\d+\b"
)


def _term(name: str) -> str:
    text = re.escape(name)
    return rf"(?<![a-z0-9_]){text}(?![a-z0-9_])" if name.isascii() else text


def _question(question: str) -> str:
    question = question.strip()
    if not question or CLEAN.fullmatch(question) or RESTORE.fullmatch(question):
        return ""
    # NFKC handles full-width input but leaves these range and comparison signs distinct.
    q = unicodedata.normalize("NFKC", question).lower().translate(str.maketrans("–—−≦≧", "---≤≥"))
    # A title or sentence being edited may itself quote a sample restriction.
    q = re.sub(r"(?:(?:标题|段落|句子|文字)(?:改成|改为|换成)|\b(?:title|paragraph|sentence|wording) to\b)[^,;。!?\n]*", " ", q)
    if re.fullmatch(r"[^,;。!?]*?(?:是什么意思|代表什么|指什么)|what does [^,;!?]+ mean", q.rstrip(" ?。")):
        return ""
    return q


def _review(q: str) -> bool:
    if re.search(r"再算|重算|分析一下|重新|导出|写报告|\b(?:rerun|repeat|export|recalculate|run)\b", q):
        return False
    if re.search(r"\bhow (?:many|large)\b[^,;.!?]*\b(?:was|were)\b", q):
        return True
    return bool(re.search(r"刚才|上次|之前|上一(?:次|份)|\b(?:previous|last(?!\s+\d)|earlier|prior)\b", q)
                and re.search(r"多少|几人|人数|结果|查看|解释|how many|what was|what were|results?|sample size", q))


def _new_requests(q: str) -> str:
    """A review or comparison may be accompanied by a new, independent analysis."""
    reviewing = _review(q)
    requests = []
    for clause in re.split(r"[,;。!?\n]|\.(?=\s)|\band (?:also )?(?=compare|run|compute|calculate|fit)", q):
        if _CONTRAST.search(clause) or _review(clause):
            continue
        # Mentioning a statistic in a review does not itself ask to compute it again.
        action = re.search(r"算|做|跑|合并|保留|导出|\b(?:compute|calculate|run|fit|pool|combine|export)\b", clause)
        if action or (not reviewing and _ACTION.search(clause)):
            requests.append(clause)
    return "。".join(requests)


def _cohorts(q: str, profile: dict) -> str:
    # Match literal labels, never inferred numeric codes or Likert item answers.
    levels = set()
    for v in profile.get("variables", []):
        if v.get("role") in {"item", "id"}:
            continue
        labels = v.get("value_labels", {})
        for code in v.get("levels", labels):
            label = labels.get(str(code), labels.get(code, code))
            if isinstance(label, str) and len(label) >= 2 and not label.isnumeric() and label.lower() in q:
                levels.add(label.lower())
    return "(?:" + "|".join([_GROUP, *map(_term, sorted(levels, key=len, reverse=True))]) + ")"


def _pair(group: str) -> str:
    return (rf"(?:男女生?|女男生?|{group}\s*(?:和|与|跟|及|、|或|and|or|&|,|(?=[男女大]))\s*{group}"
            r"|\b(?:groups?|grades?)\s+(?:[a-z]|\d+)\s*(?:and|or|&)\s*(?:(?:group|grade)\s+)?(?:[a-z]|\d+)\b)")


def _group_field(q: str, profile: dict, setup: dict) -> str:
    fields = {"性别", "年级", "组别"}
    for v in profile.get("variables", []):
        if v.get("role") == "demographic" or (v.get("role") not in {"item", "id"} and
                                              (v.get("levels") or v.get("value_labels"))):
            fields.update((v.get("name"), v.get("label")))
    outcomes = {n.lower() for s in setup.get("scales", []) for n in (s.get("name"), s.get("id")) if n}
    names = {n.lower() for n in fields if n and n.lower() in q} - outcomes
    common = r"组(?!变量)|\b(?:(?:age |two )?(?:sub)?groups?|genders?|sex(?:es)?|grades?|stratum)\b"
    return "(?:" + "|".join([common, *map(_term, sorted(names, key=len, reverse=True))]) + ")"


def _split_levels(q: str, group: str) -> bool:
    """Bind separate/each to named cohorts, not a list of outcome variables."""
    for match in re.finditer(_pair(group), q):
        before, after = q[:match.start()].rstrip(), q[match.end():].lstrip()
        if re.search(r"(?:分|(?:分别|分开)(?:在|对|计算|算出?|分析|报告)?)$"
                     r"|\bseparate(?:ly)?(?: \w+){0,3} (?:for|in|by)$", before):
            return True
        if re.match(r"(?:中|内|两组[, ]*)?\s*(?:各自?|分开|分别)"
                    rf"|(?:{_RECORD} )?separately\b", after):
            return True
        if re.match(r"的?[^,;。!?\n]{0,32}(?:系数|相关|均值|平均分|得分)(?:各自?|分别)", after):
            return True
    # A repeated operation can itself express a split.
    repeat = r"\s*(?:各|再)?(?:算|做|跑|分析)一(?:次|遍|回)"
    return bool(re.search(rf"{group}{repeat}[,;。 ]*{group}{repeat}"
                          rf"|\bone(?: \w+)? for {group}[, ]+(?:and )?(?:one|another) for {group}", q))


def split_requested(question: str, profile: dict, setup: dict) -> bool:
    """Identify a request for separate results, not a comparison or a filter."""
    q = _question(question)
    if _review(q):
        q = _new_requests(q)
    if not q:
        return False

    field = _group_field(q, profile, setup)
    group = _cohorts(q, profile)
    # Remove only the declined split, so another requested grouping still counts.
    q = re.sub(r"(?:不(?:要|用|需(?:要)?)?|无需|(?<![性组分])别|勿)\s*"
               rf"(?:按\s*{field}\s*分|(?:做|区|[把将]\s*{_pair(group)})?分(?:组|层|开|别|{field}|男女))"
               r"|\b(?:not|don['’]t|no|without|avoid)\s+(?:run |perform |analy[sz]e [^,.;!?]{1,60} )?"
               r"(?:split\w*|stratif\w*|grouping|separate\w*)\b(?:(?!\bbut\b)[^,;.!?。\n])*", " ", q)
    # Explicit stratification applies even to a comparison within each stratum.
    each = rf"(?:[每各]个?\s*{field}|\b(?:each|every|per)\s+(?:of (?:the )?|(?:level|value|category) of )?{field})"
    if re.search(r"\b(?:split(?:ting)?|stratif(?:y|ied|ying))(?: the (?:data|sample|analysis|file))? by\b"
                 r"|\b(?:within[- ]group|group[- ]specific)\b"
                 rf"|\bwithin {each}|{each}\s*(?:内|中|separately\b)", q):
        return True
    if _CONTRAST.search(q):
        q = _new_requests(q)
        if not q:
            return False
    if re.search(rf"{each}|分\s*{field}|分层(?:分析|计算)|\bseparate(?:ly)?(?: \w+){{0,3}} for (?:the )?{field}", q):
        return True
    # "Predicted by gender" names a predictor, whereas "regressions by gender" splits cases.
    q = re.sub(r"\b(?:predicted|explained) by\b", " ", q)
    if re.search(rf"(?:按|按照|\bby )\s*{field}", q):
        if _ACTION.search(q) or re.search(r"分开|分别|单独|各自?|结果|\b(?:separate\w*|stratified|analy\w+|results?)\b", q):
            return True
    return _split_levels(q, group)


def _restricted_union(q: str, group: str) -> bool:
    """Recognise inclusion and pooling before removing potential comparison pairs."""
    if _review(q):
        q = _new_requests(q)
    if re.search(r"(?:其他|其余)(?:年级|组|样本)(?:不算|不看|不纳入)", q):
        return True
    # Pooling both sexes is a common way to restate a full-sample request.
    q = re.sub(r"男女|女男|[男女](?:生|性)?[和与及][男女](?:生|性)?"
               r"|\b(?:men|women|males?|females?) and (?:men|women|males?|females?)\b", " ", q)
    pair = _pair(group)
    # Keeping or combining cases can restrict a comparison on a different field.
    if re.search(rf"(?:[只仅](?:保留|纳入|选取)|合并|\b(?:pool|combine|merge|(?:use|using) only|within)\b)\s*(?:the )?{pair}", q):
        return True
    for clause in re.split(r"[,;。!?\n]", q):
        if not clause or _CONTRAST.search(clause):
            continue
        if re.search(rf"(?:{_ONLY}|\b(?:among|in)\b)\s*(?:the )?{pair}"
                     rf"|{pair}\s*(?:(?:两组)?(?:合在一起|合并|合起来|放?一起)|(?:学生|样本)?[中内]"
                     r"|(?:only|combined|together)\b)", clause):
            return True
    return False


def _restricted(q: str, profile: dict, setup: dict) -> bool:
    if _SLICE.search(q):
        return True
    fields = {"age", "gender", "sex", "grade", "年龄", "性别", "年级"}
    for v in profile.get("variables", []):
        fields.update((v.get("name"), v.get("label")))
    for scale in setup.get("scales", []):
        fields.update((scale.get("name"), scale.get("id")))
    names = {n.lower() for n in fields if n and n.lower() in q}
    group = _cohorts(q, profile)
    if names:
        field = "(?:" + "|".join(map(_term, sorted(names, key=len, reverse=True))) + ")"
        # "A vs B" orders a comparison. "A and B only" selects a sample.
        level = rf"(?:{group}|[a-z0-9_]+)"
        join = r"vs\.?|versus|减|minus"
        if _CONTRAST.search(q) or not re.search(_ONLY, q):
            join += r"|and|和|与"
        q = re.sub(rf"({field})\s*=\s*{level}\s*(?:{join})\s*\1\s*=\s*{level}", " ", q)
        if re.search(rf"{field}\s*(?:{_OP}|(?:为|是|is)\s*(?:\d|{group}))|\d\s*(?:[<>]=?|[≤≥])\s*{field}", q):
            return True
    if re.search(r"\d{1,3}\s*岁(?:及?以[上下]|起|[到至-]\d+)|(?:超过|不到|满|未满|小于|大于)\s*\d+\s*岁"
                 r"|\baged?\s+\d+\s*(?:\+|or (?:older|younger|higher|lower)\b|(?:to\b|-)\s*\d)|\b(?:over|under)[ -]\d+\b"
                 r"|筛选(?:出|掉)?(?:样本|个案|数据)|\b(?:select if|filter (?:by|out|to)|subset of)\b", q):
        return True

    # Exact ages and ranges can restrict a sample without an explicit inequality.
    if _ACTION.search(q) and re.search(
        r"(?:\d{1,3}|[一二三四五六七八九十两]{1,4})\s*岁"
        r"|\b(?:aged?\s+(?:of\s+)?\d{1,3}\b|\d{1,3}[ -]year[ -]olds?\b)", q
    ):
        return True

    # Exclusions can apply to a comparison too, so check them before removing pairs.
    if re.search(rf"(?:{_EXCLUDE})\s*(?:掉|了|所有|全部|有|the |all |those |with |out )*(?:{group}|{_CASES})"
                 rf"|{group}(?:样本|学生)?(?:排除|剔除|去掉|删掉|不算)", q):
        return True
    if _restricted_union(q, group):
        return True
    # Do not mistake a comparison or subtraction order for a single cohort.
    q = re.sub(rf"男女|女男|{group}\s*(?:和|与|跟|及|、|比|减|[-−]|and|vs\.?|versus|minus)\s*{group}", " ", q)
    if re.search(rf"(?:{_ONLY}|筛选|针对|\bfocus on\b)\s*(?:the |那些|所有)?{group}"
                 rf"|{group}(?:学生|人群|样本|这组|组| students?| participants?)?[\s-]*(?:当?中|内|里|only\b)"
                 rf"|(?:{_ONLY})\s*(?:complete |valid |有效|完整)(?:{_CASES})", q):
        return True

    # Without an explicit filter, distinguish a single cohort from comparisons
    # and questions about statistics already shown.
    if _review(q):
        # A question about a new population can follow a reference to a prior result.
        # A bare “how many were there?” remains a review.
        clauses = re.split(r"[,;。!?\n]|\.(?=\s)", q)
        if not re.search(r"全体|全样本|所有人|现在|这次|改成|换成|\b(?:overall|full sample|now|instead)\b", q):
            return False
        q = " ".join(c for c in clauses[1:] if not _review(c) and re.search(group, c) and _ACTION.search(c))
    # A cohort and the operation can be in different clauses, in either order.
    # Repeating the same cohort never turns it into a two-group comparison.
    cohorts = set(re.findall(group, q))
    if not cohorts:
        return False
    if not _CONTRAST.search(q) and re.search(
            rf"(?:^|[,;。])\s*(?:那|换成|换作|改看|再看|改成)?{group}(?:呢|怎么样|如何|[?。!]|$)"
            rf"|\b(?:and|how about|what about|now|instead) (?:the )?{group}(?: instead)?[.?!]?$", q):
        return True
    if len(cohorts) > 1:
        # Multiple labels left after removing comparison pairs may be an intersection.
        comparison = _CONTRAST.search(q) or re.search(r"减|[高低]于|\bthan\b", q)
        return not comparison and bool(_ACTION.search(q))
    return bool(_ACTION.search(q) or re.search(rf"\b(?:among(?:st)?|within|for|in)\s+(?:the )?{group}", q))


_UNSPECIFIED_GROUP = re.compile(
    r"(?:(?:其中|另(?:外)?|某|这|那|该|同|选定的?|指定的?)一?个?|(?:只|仅)(?:在|对|看|算|分析)?一个?)"
    r"(?:亚组|子组|组|群体)(?!的?(?:题|项目|问题|变量|指标|量表|系数|数值|数字))"
    r"|\b(?:this|that|one|another|a (?:single|specific|particular)|the (?:same|selected|other|chosen|specified)) "
    r"(?:sub)?group\b(?! of (?:variables|items|questions|measures|scores)\b)"
    r"|\bone of (?:the|these|those|my|our)(?: \w+)? (?:sub)?groups\b")

_IMPLICIT_CRITERIA = re.compile(
    r"(?:按|照|沿用|依照|用|保持|和)?(?:之前|刚才|上次|原来|前面|刚刚|同样|相同|上述|前述)(?:说过?|提到|设置|指定|选择)?的?"
    r"(?:筛选条件|条件|限制|范围|筛选|分组|控制变量|约束|选法)"
    r"|\b(?:same|previous|earlier|prior|above) (?:conditions?|criteria|restrictions?|filters?|subsets?|controls?|covariates?)\b")


def correlation_issue(masked: str, profile: dict) -> str:
    """Guard a proposed ordinary correlation independently of the entry-point parser.

    Fields and explicit full-sample phrases have already been masked. A remaining
    cohort is a potentially material restriction, even if the model omitted it.
    """
    q = unicodedata.normalize("NFKC", masked).lower()
    if re.search(r"研究背景|research background", q):
        # A tentative difference in a background paragraph is not a
        # population instruction. Keep every clause that names a restriction,
        # an analysis, or a population for the present study.
        comparison = re.compile(r"(?:可能|通常|往往|一般)(?:会|要)?(?:更|偏|较)[高低]"
                                r"|\b(?:may|might|tend to)\b[^,;.!?]{0,24}\b(?:higher|lower)\b")
        q = "。".join(part for part in re.split(r"[,;。!?\n]|\.(?=\s)", q)
                       if not comparison.search(part) or _ACTION.search(part)
                       or re.search(rf"{_ONLY}|{_EXCLUDE}|本研究|本次|样本|纳入|\b(?:sample|include|this study)\b", part))
    if (_UNSPECIFIED_GROUP.search(q) or _IMPLICIT_CRITERIA.search(q)
            or re.search(_cohorts(q, profile), q)):
        return L("问题里还有未核实的组别或条件，无法直接使用全样本相关。请写明要分析的组别和变量。",
                 "A group or restriction is unresolved. Specify the groups and variables before using a full-sample correlation.")
    return ""


def issue(question: str, profile: dict, setup: dict) -> str:
    """Ask for clarification when the requested sample cannot be guaranteed."""
    q = _question(question)
    if _IMPLICIT_CRITERIA.search(q) and not _review(q):
        return L("请把筛选条件、分组或控制变量和本次分析写在同一条问题里。未执行分析。",
                 "Please specify the filter, groups or controls in the same question as the analysis. No analysis has run.")
    if _UNSPECIFIED_GROUP.search(q) and not _review(q):
        return L("你要分析哪一组？请在同一条问题中写明组别和要分析的变量。尚未运行分析。",
                 "Which group do you mean? Include the group and the variables in one question. No analysis has run.")
    if split_requested(question, profile, setup):
        return L("你要的是分组结果。我无法确认每组的筛选条件，已暂停，不会改用全样本。请分别打开各组的数据后再问。",
                 "You requested separate results for each group. I can’t verify each filter, so I stopped before "
                 "using the full sample. Please open each group’s data separately and ask again.")
    if not q or not _restricted(q, profile, setup):
        return ""
    return L("你可能想筛选或排除部分样本。我无法确认这个条件会生效，已暂停，暂不使用全样本。"
             "请打开只包含目标样本的数据后再问，或说明要用全样本做什么分析。",
             "You may want to filter or exclude cases. I can’t verify that filter, so I stopped before using the full sample. "
             "Please open data containing only the intended cases, or specify the analysis you want for the full sample.")
