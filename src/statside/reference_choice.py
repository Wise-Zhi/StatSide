"""A one-turn local choice bound to the reviewed regression and dictionary."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import ai, casework, desk_commands, plan
from .lang import L

if TYPE_CHECKING:
    from .scope_review import Offer


INSPECT = re.compile(r"/(?:check|paper)|看语法|show (?:spss )?syntax|(?:写|生成|导出)?\s*(?:word\s*)?报告|"
                     r"(?:导出|写)\s*word|word|(?:write|export|generate) (?:a |the )?(?:word )?report", re.I)


def expired():
    return L("没有有效的参照组选项，本次未运行。请重新提问并确认范围。",
             "No current reference group choice. Nothing ran. Repeat the question and confirm scope.")


@dataclass(frozen=True)
class Choice:
    offer: Offer
    field: str
    title: str
    levels: tuple[str, ...]

    @classmethod
    def reviewed(cls, desk, offer):
        ctx = plan.Context(desk.s.ds, desk.setup)
        controls = [ctx.ref(key) for key in offer.sample["controls"]]
        factors = [r for r in controls if not r.continuous and len(r.levels) >= 3]
        if len(factors) != 1:
            raise ai.AIError(L("需要恰好一个有三类或更多类别的分类控制变量。回归未运行。",
                               "Exactly one categorical control with at least three levels is required. No regression ran."))
        factor, = factors
        casework._labels(factor)
        return cls(offer, factor.key, factor.title, tuple(factor.level_names))

    def prompt(self):
        return [
            L("模型已核对变量角色。回归已暂停，尚未运行。",
              "The model verified the variable roles. Regression is paused and has not run."),
            L(f"{self.title}的参照组可选 {'、'.join(self.levels)}。",
              f"Reference group options for {self.title} are {', '.join(self.levels)}."),
            L(f"输入“参照组 {self.levels[0]}”（可替换为其他组名）将创建虚拟变量并立即运行一次回归。输入“取消”放弃。",
              f"Type “reference group {self.levels[0]}” (or use another listed name) to create dummy variables "
              "and run the regression immediately, once. Type “cancel” to discard this choice."),
        ]

    def require_current(self, desk, house):
        if (not self.offer.consumed or not desk.s.analysis_hold or not desk.s.adjustment_pending
                or not self.offer.unchanged(desk, house) or self.reviewed(desk, self.offer) != self):
            raise ai.AIError(expired())

    def steps(self, text):
        level = desk_commands.reference_level(text, self.levels)
        if level is None:
            return None
        # The offer authorizes roles only. Keep the exact local selection
        # outside the editable step and outside the model's proposal.
        if getattr(self.offer, "consumed", False):
            if hasattr(self.offer, "_local_reference"):
                return None
            self.offer._local_reference = (self.field, level)
        sample = self.offer.sample
        return [{"method": "regression", "outcome": sample["outcome"],
                 "predictors": [*sample["predictors"], *sample["controls"]],
                 "reference": {"field": self.field, "level": level}}]

    def consume(self, reference):
        """Spend this offer's single local choice, including a mismatched attempt."""
        selected = getattr(self.offer, "_local_reference", None)
        self.offer._local_reference = None
        if (selected != (self.field, reference["level"]) or reference["field"] != self.field
                or reference["level"] not in self.levels):
            raise plan.PlanError(expired())
