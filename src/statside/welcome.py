"""Handle initial AI setup and /model in the current conversation language.

Ask one question per step and accept numeric choices. Immediately clear pasted keys from the window, exclude them from chat history, and never send them elsewhere.
"""

from __future__ import annotations

import os
import re
from dataclasses import replace

from . import ai, connect, editor_menu, lang
from .lang import L

BACK = re.compile(r"(返回|上一步|back)[。.!！]*", re.I)
CANCEL = re.compile(r"(取消|关闭|退出|算了|cancel|close|exit|quit)[。.!！]*", re.I)
MOST = 6  # Maximum number of models to list


class Guide:
    def __init__(self, desk, first: bool = False):
        self.desk, self.home, self.first = desk, desk.home, first
        self.who, self.house, self.models = "", None, []
        self.step, self.rows = None, []

    # ---------- Prompts and responses ----------

    def ask(self, step, title: str, options: list, *notes: str) -> None:
        """List options as (display text, action) pairs."""
        self.step, self.rows = step, [f for _, f in options]
        close = L("输入“取消”关闭设置。", "Type cancel to close setup.") if step in {self.firm, self.now} else L(
            "输入“返回”重选服务商，或输入“取消”关闭设置。", "Type back to choose a provider or cancel to close setup.")
        self.desk.say(title, *([""] if options else []), *(editor_menu.Option(i, a) for i, (a, _) in enumerate(options, 1)), "", *notes, close)

    def hear(self, q: str) -> None:
        entering = self.step == self.key_typed
        if not entering and connect.contains_key(q):
            return self.desk.work(L("稍等", "One moment"), lambda: self.got_key(q), "[API Key]")
        shown = q
        if entering and not (re.fullmatch(r"[1-9]\s*[.。、]?", q) or BACK.fullmatch(q) or CANCEL.fullmatch(q)):
            shown = connect.mask(q.strip()) if connect.looks_like_key(q) else "[API Key]"
        self.desk.work(L("正在验 Key", "Checking the key") if entering else L("稍等", "One moment"), lambda: self.take(q.strip()), shown)

    def take(self, q: str) -> None:
        n = re.fullmatch(r"([1-9])\s*[.。、]?", q)
        if n and self.rows:
            return self.rows[int(n[1]) - 1]() if int(n[1]) <= len(self.rows) else self.desk.say(L(f"只有 1 到 {len(self.rows)}，再选一次。", f"Pick a number from 1 to {len(self.rows)}."))
        if CANCEL.fullmatch(q):
            return self.leave()
        if BACK.fullmatch(q):
            return self.leave() if self.step in {self.now, self.firm} else self.firms()
        if self.step in {self.firm, self.now} and (requested := lang.preference(q)):
            self.desk.speak(requested)
            return self.firms() if self.step == self.firm else self.now_list()
        self.step(q)

    def leave(self) -> None:
        self.desk.guide = None
        h = connect.house(self.home)
        self.desk.say(L("设置未更改。", "Settings unchanged.") + f" {connect.name(h.who)} · {h.model}" if h else ai.model_required())

    # ---------- First launch ----------

    def start(self) -> None:
        self.firms()

    # ---------- Provider selection ----------

    def current(self) -> None:
        """For /model, list the current provider's models first if connected."""
        h = connect.house(self.home)
        if not h:
            return self.firms()
        self.check(h, current=True)

    def now_list(self) -> None:
        h, some = self.house, self.models[:MOST]
        if h.model in self.models and h.model not in some:
            some = [h.model, *some][:MOST]
        rows = [(m + (" ✔" if m == h.model else ""), lambda m=m: self.use(m)) for m in some]
        notes = []
        if not some:
            rows.append((L("重试", "Try again"), self.current))
        elif h.model not in some:
            notes.append(L("服务商未列出原来的模型。请选择其他模型。", "The provider did not list your previous model. Choose another model."))
        rows += [(L("换服务商", "Another provider"), self.firms), (L("换 API Key", "Change API key"), self.key)]
        if h.who == "other":
            rows.append((L("换服务地址", "Change the base URL"), self.new_address))
        self.ask(self.now, L(f"选择模型 · {connect.name(h.who)}", f"Select model · {connect.name(h.who)}"), rows, *notes)

    def now(self, q: str) -> None:
        self.model_typed(q)

    def firms(self) -> None:
        self.who, self.house, self.models = "", None, []
        have = lambda w: L("  已保存 Key", "  key saved") if connect.saved(self.home, w) else L("  检测到 Key", "  key detected") if connect.found(w) else ""
        about = {"deepseek": L("  推荐", "  recommended")}
        rows = [(connect.name(w) + about.get(w, "") + have(w), lambda w=w: self.pick(w)) for w in connect.FIRMS]
        self.ask(self.firm, L("选择 AI 服务", "Select an AI provider"), rows,
                 L("对话分析需要在线模型和 API Key。", "Chat analysis requires an online model and an API key."))

    def firm(self, q: str) -> None:
        x = q.lower()
        if x in {"其他", "其它", "openai-compatible"} or x.startswith(("其他在线服务", "other online service")):
            return self.pick("other")
        hit = [w for w in connect.FIRMS if w in x or any(n.lower().split()[0] in x for n in ([connect.FIRMS[w][0]] if isinstance(connect.FIRMS[w][0], str) else connect.FIRMS[w][0]))]
        if len(hit) == 1:
            return self.pick(hit[0])
        self.desk.say(L("没有这个选项。", "Not one of the options."))

    def pick(self, who: str) -> None:
        self.who = who
        old = connect.saved(self.home, who)
        if old:  # Switch directly if a key has already been entered.
            return self.check(old)
        if who == "other":
            return self.new_address()
        self.house = connect.House(connect.FIRMS[who][1], connect.url(who), "", "", who)
        self.key()

    def new_address(self) -> None:
        self.models = []
        self.house = connect.House(connect.FIRMS["other"][1], "", "", "", "other")
        self.ask(self.address, L("粘贴兼容 OpenAI 的在线服务地址", "Paste the OpenAI-compatible provider's base URL"), [],
                 L("例如 https://api.example.com/v1", "For example, https://api.example.com/v1"))

    def address(self, q: str) -> None:
        at = q.strip().rstrip("/").removesuffix("/chat/completions")
        try:
            ai.Config(base_url=at).check_endpoint()
        except ai.AIError as e:
            return self.desk.say(str(e))
        self.house = replace(self.house, url=at)
        self.key()

    # ---------- Key ----------

    def key(self) -> None:
        self.models = []
        who, name = self.who, connect.name(self.who)
        env, web = connect.found(who), connect.page(who)
        rows = [(L(f"使用检测到的 Key（{env}）", f"Use the detected key ({env})"), lambda: self.check(replace(self.house, key=os.environ.get(env, "").strip())))] if env else []
        rows += [(L("打开网页获取 Key", "Get a key in the browser"), self.open)] if web else []
        if who == "other":
            rows.append((L("换服务地址", "Change the base URL"), self.new_address))
        self.ask(self.key_typed, L(f"粘贴 {name} API Key", f"Paste your {name} API key"), rows,
                 L("  加密保存在本机，不进聊天记录。", "  Stored encrypted on this computer, never in the chat."))

    def open(self) -> None:
        os.startfile(connect.page(self.who))
        self.desk.say(L("网页已打开。创建 API Key，复制后粘贴到这里。", "Opened in your browser. Create an API key, copy it and paste it here."), L("多数服务要先充值。", "Most providers need a top-up first."))
        self.step, self.rows = self.key_typed, []

    def key_typed(self, q: str) -> None:
        if not connect.looks_like_key(q):
            return self.desk.say(L("这不是 API Key，请完整复制后再粘贴。", "Not an API key. Copy the whole key and paste it again."))
        self.check(replace(self.house, key=q))

    def got_key(self, key: str) -> None:
        """Never automatically verify a key pasted into chat or an unrelated setup step."""
        provider = connect.whose(key)
        hint = connect.name(provider) + " · " if provider else ""
        self.desk.say(hint + L("疑似 API Key，没有发出去。选好服务后，在提示输入 Key 时再粘贴。",
                               "Possible API key detected. It was not sent. Select a provider, then paste the key when asked."))
        self.firms()

    def check(self, h: connect.House, *, current: bool = False) -> None:
        """Offer only models returned for this endpoint and key."""
        error = ""
        try:
            self.models = connect.ask_models(h)
        except ai.AIError as e:
            self.models, error = [], str(e)
        if getattr(self.desk, "halt", False):  # Esc or terminal close during the request.
            return self.leave()
        self.house, self.who = h, h.who
        if not self.models:
            self.desk.say(error or L("没有可用的对话模型。", "No chat models are available."))
            if not current:
                self.house = replace(h, key="")
                return self.key()
        if current:
            return self.now_list()
        want = h.model or connect.FIRMS[h.who][5]
        if want and want in self.models:
            return self.use(want)
        self.ask(self.model_typed, L("选择模型", "Select model"), [(m, lambda m=m: self.use(m)) for m in self.models[:MOST]])

    def model_typed(self, q: str) -> None:
        if q not in self.models:
            near = [m for m in self.models if q and q.lower() in m.lower()]
            if len(near) != 1:
                return self.desk.say(L(f"没有模型“{q[:40]}”。", f"No model called “{q[:40]}”.") + (L("是不是：", " Did you mean: ") + L("、", ", ").join(near[:5]) if near else ""))
            q = near[0]
        if not re.fullmatch(r"[\w.:/\-]{2,100}", q):
            return self.desk.say(L("模型名不对。", "Not a valid model name."))
        self.use(q)

    def use(self, model: str) -> None:
        if not self.house or model not in self.models:
            return self.desk.say(L("请选择服务商列出的对话模型。", "Select a chat model listed by the provider."))
        # Setup can also resume via /model or after a misplaced key.
        first = self.first or connect.house(self.home) is None
        h = replace(self.house, model=model)
        connect.save(self.home, h)
        self.desk.guide = None
        self.desk.brain_changed()
        provider = connect.name(h.who)
        self.desk.say(L(f"已选择 {provider} · {model}", f"Selected {provider} · {model}"),
                      L(f"数据文件留在本机。问题、部分聊天记录、变量和类别、题目、统计输出和获准读取的文档内容可能发送给 {provider}。请先去掉身份信息。",
                        f"Data files stay here. Questions, chat context, variables, categories, item labels, statistical output and approved document text may go to {provider}. Remove identifying details first."))
        if first:
            self.desk.to_data()
