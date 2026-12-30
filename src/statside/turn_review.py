"""Checks that require the original conversation turn, before any trial or submission."""

from __future__ import annotations

import re

from . import ai, intent
from .lang import L


_SAME = re.compile(
    r"(?:刚才|上次|之前|原来|相同|同样|保持|不变|照旧|换成|换用|改成|改用|仍用|还是用|那两|这两|它们|二者)"
    r"|\b(?:same|previous|earlier|unchanged|instead|switch to|change to|between them|those two|as before)\b", re.I)
_EXPLANATION = re.compile(
    r"解释|为什么|怎么(?:理解|解读|看)|什么意思|意味着|是指|什么是|怎么看|怎么用"
    r"|\b(?:explain|interpret|why|what does|what do|definition|meaning of|how to)\b", re.I)

_CLAIM = re.compile(
    r"(?<![a-z0-9_])(?:r|t|f|p|n|b|β|α|ω|χ[2²]|df|sd|m|r[2²]|cohen['’]?s d|chi[- ]?square)"
    r"\s*(?:\([^)]{1,35}\))?\s*[=<>≤≥＝≈]\s*[−–+\-.\d]"
    r"|(?:样本量|有效样本|均值|平均数|标准差|相关系数|显著性|系数|平均分)\s*(?:为|是|有|等于|约|=|：|:)\s*[−–+\-.\d]"
    r"|(?:结果|分析|差异|相关|效应)(?:表明|显示|为|有|不|很|是|达到|统计上){0,3}显著"
    r"|\b(?:was|is|were|are) (?:not )?(?:statistically )?significant\b"
    r"|\b(?:the (?:mean|sample size|coefficient)|we (?:used|included)) (?:is |was )?[\d.\-]"
    r"|(?:本次|实际|有效|共计|选入|纳入|使用了|用了|包含)\s*\d+\s*(?:人|份|例|个样本)", re.I)


def unverified_claim(text: str) -> bool:
    """No estimate can come from a model's pre-execution plan or clarification."""
    return bool(_CLAIM.search(text))


def request_issue(question: str, request: str, steps: list, profile: dict, setup: dict) -> str:
    """Always validate the full request. A bare field title may omit its grouping field."""
    if not request or question == request:
        return ai.request_issue(question, steps, profile, setup)
    if problem := ai.request_issue(request, steps, profile, setup):
        return problem
    problem = ai.request_issue(question, steps, profile, setup)
    if not problem or not profile:
        return problem
    try:
        title = intent.read(question, profile, setup)
    except ai._NameIssue:
        return problem
    if len(title.fields) == 1 and re.fullmatch(r"\s*@\s*[.。]?", title.masked):
        aliases = ai._score_aliases(profile, setup)
        named = ai._step_keys(list(title.fields), aliases)
        if named and any(named <= ai._step_keys(s.get("targets") or s.get("outcome"), aliases) for s in steps):
            return ""
    return problem


def _prior(desk):
    record = desk._recent_result()
    if not record or desk.s.review_issue(record):
        return []
    return record["steps"]


def needs_result(desk, question: str) -> bool:
    """A question about a different estimate cannot be answered from an earlier result."""
    if intent.new_analysis(question):
        return True
    if not desk.s.profile:
        return False
    try:
        request = intent.read(question, desk.s.profile, desk.setup)
    except ai._NameIssue:
        return bool(intent.methods(question.casefold())) and not _EXPLANATION.search(question)
    if not request.methods or not request.fields:
        return False
    # Distinguish conceptual questions and a review of the very same numbers
    # from requests like "What is the Pearson correlation of S1 and age?".
    previous = _prior(desk)
    if not previous and _EXPLANATION.search(question):
        return False
    return not previous or bool(ai.request_issue(question, previous, desk.s.profile, desk.setup))


def context_issue(desk, question: str, steps: list) -> str:
    """Resolve omitted operands only against a completed, verified previous procedure."""
    if not question or not _SAME.search(question) or not desk.s.profile:
        return ""
    try:
        request = intent.read(question, desk.s.profile, desk.setup)
    except ai._NameIssue as error:
        return str(error)
    if not request.methods or len(request.fields) >= 2 and not re.search(
            r"不变|保持|同样|相同|原来|\b(?:same|unchanged|as before)\b", question, re.I):
        return ""
    if not all(isinstance(s, dict) and s.get("method") in intent.FIELDS for s in steps):
        return ""
    previous = _prior(desk)
    aliases = ai._score_aliases(desk.s.profile, desk.setup)
    def signature(step):
        method = step.get("method")
        keys = lambda names: frozenset(ai._step_keys(names, aliases))
        targets = step.get("targets") or []
        fields = tuple(keys(x) for x in targets) if method == "paired" else keys(targets)
        return (method, fields, keys(step.get("group")), keys(step.get("outcome")), keys(step.get("predictors")))
    if (previous and all(s.get("method") in intent.FIELDS and "selection" not in s for s in previous)
            and len(steps) == len(previous) and {signature(s) for s in previous} == {signature(s) for s in steps}):
        return ""
    return L("无法核对上一次使用的变量或分组。请把这次要用的变量和样本写全，尚未运行。",
             "The variables or groups do not match a verified previous result. Restate the variables and sample. Nothing ran.")


def syntax_issue(desk, question: str, steps: list) -> str:
    """A tool title cannot establish what arbitrary code computes. Keep the typed path separate."""
    if not any(s.get("method") == "syntax" for s in steps):
        return ""
    if len(steps) != 1:
        return L("自写语法需要单独提交并核对，不能夹带其他分析步骤。尚未运行。",
                 "Submit custom syntax separately for review. It cannot include other steps. Nothing ran.")
    if not question or not desk.s.profile:
        return ""
    try:
        request = intent.read(question, desk.s.profile, desk.setup)
    except ai._NameIssue as error:
        return str(error)
    if not request.methods:
        return ""
    if intent._simple_regression(request, steps, desk.s.profile, desk.setup):
        return ""
    return L("请按原问题使用内置分析步骤。可在完成后用“看语法”核对实际命令。尚未运行自写语法。",
             "Use the built-in procedure for this request. Review the executed commands with “show syntax”. No custom syntax ran.")
