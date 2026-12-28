"""Recognise requests that may require selecting cases before an analysis."""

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
_ONLY = (r"(?:只|仅|限)(?:限于?|在|对|用|看|要|分析|研究|算|做|选取?|保留|包含|包括|考虑|针对|纳入|制?于)?"
         r"|(?:光|单独|专门|单)(?:看|算|分析|用|研究|选取|对|给)"
         r"|\bonly(?: use| include| keep| analy[sz]e)?\b"
         r"|\b(?:restrict|limit)(?:ed| (?:the )?(?:analysis|sample))? to\b")
_OP = (r"(?:[=<>]=?|!=|[≠≤≥]|等于|大于|小于|超过|不低于|至少|至多|在\s*\d+\s*[-~到至]\s*\d"
       r"|\bbetween\s+\d+\s+and\s+\d|\b(?:over|under|above|below|at least|at most|greater than|less than)\s*\d)")
_ACTION = re.compile(
    r"相关|关系|预测|回归|信度|平均|均值|标准差|描述统计|方差分析|卡方|频数|分析一下|重新分析|再算|重算|写报告|导出"
    r"|\b(?:correlat\w*|relationships?|pearson|spearman|predict\w*|regress\w*|means?|averages?|sd|standard deviations?"
    r"|describ\w*|descriptiv\w*|reliability|cronbach|alpha|anova|chi[- ]square|frequenc\w*|rerun|repeat|export)\b"
)


def _term(name: str) -> str:
    text = re.escape(name)
    return rf"(?<![a-z0-9_]){text}(?![a-z0-9_])" if name.isascii() else text


def _restricted(q: str, profile: dict, setup: dict) -> bool:
    # Use metadata as literal names only. Never infer a group's numeric code.
    fields = {"age", "gender", "sex", "grade", "年龄", "性别", "年级"}
    levels = set()
    for v in profile.get("variables", []):
        fields.update((v.get("name"), v.get("label")))
        if v.get("role") in {"item", "id"}:
            continue
        for code in v.get("levels", []):
            label = v.get("value_labels", {}).get(str(code), code)
            if isinstance(label, str) and len(label) >= 2 and not label.isnumeric():
                levels.add(label.lower())
    for scale in setup.get("scales", []):
        fields.update((scale.get("name"), scale.get("id")))
    names = {n.lower() for n in fields if n and n.lower() in q}
    group = "(?:" + "|".join([_GROUP, *(_term(x) for x in sorted(levels) if x in q)]) + ")"
    if names:
        field = "(?:" + "|".join(map(_term, sorted(names, key=len, reverse=True))) + ")"
        # Two explicit levels of the same field can specify a comparison.
        level = rf"(?:{group}|[a-z0-9_]+)"
        q = re.sub(rf"({field})\s*=\s*{level}\s*(?:vs\.?|versus|and|和|与|减|minus)\s*\1\s*=\s*{level}", " ", q)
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
    # Do not mistake a comparison or subtraction order for a single cohort.
    q = re.sub(rf"男女|女男|{group}\s*(?:和|与|跟|及|、|比|减|[-−]|and|vs\.?|versus|minus)\s*{group}", " ", q)
    if re.search(rf"(?:{_ONLY}|筛选|针对|\bfocus on\b)\s*(?:the |那些|所有)?{group}"
                 rf"|{group}(?:学生|人群|样本|这组|组| students?| participants?)?[\s-]*(?:当?中|内|里|only\b)"
                 rf"|(?:{_ONLY})\s*(?:complete |valid |有效|完整)(?:{_CASES})", q):
        return True

    # Without an explicit filter, distinguish a single cohort from comparisons
    # and questions about statistics already shown.
    if (re.search(r"刚才|上次|之前|上一(?:次|份)|\b(?:previous|last|earlier|prior)\b", q)
            and re.search(r"多少|几人|人数|结果|是多少|how many|what was|what were|results?|sample size", q)
            and not re.search(r"再算|重算|分析一下|重新|导出|rerun|repeat|export|recalculate", q)):
        return False
    # A cohort and the operation can be in different clauses, in either order.
    # Repeating the same cohort never turns it into a two-group comparison.
    cohorts = set(re.findall(group, q))
    if len(cohorts) != 1:
        return False
    return bool(_ACTION.search(q) or re.search(rf"\b(?:among(?:st)?|within|for|in)\s+(?:the )?{group}", q))


def issue(question: str, profile: dict, setup: dict) -> str:
    """Ask for clarification when the requested sample cannot be guaranteed."""
    question = question.strip()
    if not question or CLEAN.fullmatch(question) or RESTORE.fullmatch(question):
        return ""
    # NFKC handles full-width input but leaves these range and comparison signs distinct.
    q = unicodedata.normalize("NFKC", question).lower().translate(str.maketrans("–—−≦≧", "---≤≥"))
    # A title or sentence being edited may itself quote a sample restriction.
    q = re.sub(r"(?:(?:标题|段落|句子|文字)(?:改成|改为|换成)|\b(?:title|paragraph|sentence|wording) to\b)[^,;。!?\n]*", " ", q)
    if re.fullmatch(r"[^,;。!?]*?(?:是什么意思|代表什么|指什么)|what does [^,;!?]+ mean", q.rstrip(" ?。")):
        return ""
    if not _restricted(q, profile, setup):
        return ""
    return L("你可能想筛选或排除部分样本。我无法确认这个条件会生效，已暂停，暂不使用全样本。"
             "请打开只包含目标样本的数据后再问，或说明要用全样本做什么分析。",
             "You may want to filter or exclude cases. I can’t verify that filter, so I stopped before using the full sample. "
             "Please open data containing only the intended cases, or specify the analysis you want for the full sample.")
