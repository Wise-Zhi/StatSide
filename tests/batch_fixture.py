"""Synthetic example of an already specified analysis batch for replay tests."""
from statside import plan


def example_steps(profile: dict, setup: dict, ds) -> list[dict]:
    """Follow the usual order for Chapter 4 of a thesis. Summarize the sample, assess reliability and correlations, then compare groups. Skip infeasible steps independently."""
    ctx = plan.Context(ds, setup)
    scales = [s["id"] for s in setup["scales"]]
    demo = [v["name"] for v in profile["variables"] if v["role"] == "demographic" and v["kind"] != "date"]
    refs = {n: ctx.ref(n) for n in demo}
    groups = [n for n in demo if not refs[n].continuous and 2 <= len(refs[n].levels) <= 8
              and min(ctx.valid(n).value_counts()) >= 5]  # Compare only groups with at least five participants each.
    want = [{"method": "descriptives", "targets": [n for n in demo if refs[n].continuous or len(refs[n].levels) <= 12] + scales}]
    if scales:
        want.append({"method": "reliability", "targets": scales})
    if len(scales) > 1:
        want.append({"method": "correlation", "targets": scales})
    want += [{"method": "ttest" if len(refs[n].levels) == 2 else "anova", "group": n, "targets": scales} for n in groups if scales]
    good = []
    for s in want:
        try:
            plan.build(ds, setup, [s])
            good.append(s)
        except plan.PlanError:
            pass
    return good
