"""Typed one-way ANOVA choices shared by compilation, display and native evidence checks."""

from __future__ import annotations

from .lang import L


OMNIBUS = ("auto", "classic", "welch")
POSTHOC = ("auto", "none", "tukey", "games_howell")


def options(step):
    overall, pairs = step.get("omnibus", "auto"), step.get("posthoc", "auto")
    if (not isinstance(overall, str) or overall not in OMNIBUS
            or not isinstance(pairs, str) or pairs not in POSTHOC):
        raise ValueError(L("请核对方差分析的总体检验和事后比较方法。",
                           "Check the ANOVA omnibus test and post hoc method."))
    return overall, pairs


def use_welch(step, levene):
    overall, _ = options(step)
    return levene <= .05 if overall == "auto" else overall == "welch"


def comparisons(step, welch, p):
    """Explicit comparisons are requested independently of the omnibus decision."""
    _, pairs = options(step)
    if pairs == "auto":
        return ("games_howell" if welch else "tukey") if p < .05 else "none"
    return pairs


def describe(step):
    overall, pairs = options(step)
    test = {"auto": L("按莱文检验选择总体检验", "Choose the omnibus test by Levene’s test"),
            "classic": L("普通 ANOVA", "Classical ANOVA"), "welch": "Welch ANOVA"}[overall]
    after = {"auto": L("总体显著后按所用检验选择事后比较",
                        "Choose post hoc tests by the selected significant omnibus test"),
             "none": L("不做事后比较", "No post hoc comparisons"),
             "tukey": "Tukey", "games_howell": "Games-Howell"}[pairs]
    if pairs in ("tukey", "games_howell"):
        after += L("（不以总体显著为条件）", " (regardless of omnibus significance)")
    return test + " · " + after
