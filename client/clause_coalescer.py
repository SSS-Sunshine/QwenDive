"""General syntactic-openness detector & multi-breath utterance coalescer (ZH + EN).

Solves a broad class of real-time speech endpointing failures: when a speaker
pauses briefly mid-sentence (~500-900 ms) after an open verb, classifier,
coverb/preposition, or conjunction to choose the object/payload, aggressive
VAD cuts the thought in half.

Design principles (zero overfitting):
  - Pure linguistic / grammatical openness rules (Chinese + English), never
    hardcoded app names, user names, or single-case phrases.
  - Zero latency overhead (0 ms) on complete commands, stop words, approvals,
    complete questions, and standalone contextual OS actions ("保存", "刷新",
    "发送", "click this", etc.).
  - Shared single source of truth imported by both `client/` and `server/`.
"""
from __future__ import annotations

import os
import re

if __package__:
    from .stop_intent import is_stop_intent
else:
    try:
        from client.stop_intent import is_stop_intent
    except ImportError:
        from stop_intent import is_stop_intent

DEFAULT_COALESCE_MS = 1100
MAX_COALESCE_MS = 2500
MAX_SPEECH_EXTENDED_HOLD_S = 8.0
MAX_COALESCE_MERGES = 4


def resolve_coalesce_ms(raw: str | int | None = None, default: int = DEFAULT_COALESCE_MS) -> int:
    """Resolve configurable incomplete-clause grace window in milliseconds (0 disables)."""
    val = os.environ.get("QWENDIVE_COALESCE_MS", "") if raw is None else str(raw)
    try:
        ms = int(str(val).strip()) if str(val).strip() else int(default)
    except ValueError:
        ms = int(default)
    if ms <= 0:
        return 0
    return max(200, min(MAX_COALESCE_MS, ms))


# Complete standalone decisions / acknowledgements / contextual OS verbs that MUST fire in 0 ms.
_COMPLETE_STANDALONE = frozenset({
    # Confirmations / short replies
    "好", "好的", "行", "行吧", "可以", "是的", "对", "不是", "算了", "没事", "没关系",
    "确认", "确定", "批准", "同意", "允许", "拒绝", "取消", "跳过",
    "yes", "no", "ok", "okay", "confirm", "approve", "reject", "cancel", "skip",
    # Complete contextual / intransitive OS commands
    "保存", "刷新", "复制", "粘贴", "剪切", "撤销", "重做", "全选", "截图", "截屏",
    "返回", "后退", "前进", "回车", "提交", "发送", "静音", "取消静音", "关机", "重启",
    "最大化", "最小化", "全屏", "退出全屏", "关闭", "关掉", "退出", "继续", "暂停", "播放",
    "下一页", "上一页", "放大", "缩小", "往下滑", "往上滑", "往下滚", "往上滚", "向下滑", "向上滑",
    "结束回合", "跳过回合", "继续玩", "随便玩",
    "save", "refresh", "reload", "copy", "paste", "cut", "undo", "redo", "back", "forward",
    "enter", "submit", "send", "mute", "unmute", "close", "quit", "exit", "continue",
    "resume", "pause", "play", "scroll down", "scroll up", "next page", "previous page",
    "maximize", "minimize", "fullscreen", "screenshot",
})

# Explicit trailing open punctuation indicating an unfinished clause
_OPEN_PUNCT_RE = re.compile(r"[，,、：:…]+$")

# Trailing Chinese discourse linkers, conjunctions, or hesitation fillers
_ZH_TRAILING_LINKER_RE = re.compile(
    r"(?:然后|并且|而且|但是|不过|或者|以及|还有|接着|接下来|顺便|比如|比如说|就是说|就是|同时|的同时|呃|额|嗯)$"
)

# Subordinated temporal / conditional clauses that grammatically require a main clause to follow
_ZH_TRAILING_SUBORD_RE = re.compile(
    r"(?:之后|以后|的时候|时候|的话)$"
)

# Bare polite/request opener with no action verb or object yet
_ZH_BARE_FRAME_RE = re.compile(
    r"^(?:(?:喂|那个|这个|先|再|请|请你|帮我|给我|麻烦|麻烦你|替我|我想|我要|我希望你?|我需要你?|你可以|能不能|能否|可不可以|帮他|帮她)[\s，,]*)+$"
)

# Dangling Chinese coverb / preposition at the very end
_ZH_DANGLING_COVERB_RE = re.compile(r"(?:把|将|给|往|向|朝|从)$")

# Action verbs that turn a prepositional/coverb phrase into a completed predicate
_ZH_PREDICATE_VERB_RE = re.compile(
    r"打开|启动|关闭|关掉|新建|创建|写|输入|键入|打字|填写|搜索|搜|查|查找|找|点|点击|双击|右键|"
    r"删|删除|移除|保存|发|发送|回复|播放|放|看|买|下载|安装|卸载|编辑|改|换|复制|粘贴|剪切|"
    r"画|做|生成|翻译|运行|执行|拖|拖动|拉|滑|滚|移|移动|切|切换|跳转|选中|选择|关闭|退出|导出|导入|重命名|"
    r"无关|没关系|一样|不同|差不多"
)

# Unresolved coverb/locative frame with NO verb predicate yet:
#   - "在这个目录里面" / "我现在需要你在最小的代码范围内" (locative phrase, no action verb)
#   - "把这个文档" / "我希望你把..." (把 + NP, no action verb)
#   - "给产品经理" (给 + recipient, no action verb)
_ZH_OPT_LEAD = r"(?:(?:我(?:现在)?(?:需要|希望|想要|想让|要)你|请|请你|帮我|给我|麻烦你?|先|再|然后|现在|接着)[\s，,]*)*"
_ZH_OPEN_LOCATIVE_RE = re.compile(
    rf"^{_ZH_OPT_LEAD}在[^，,。！？?!]{{1,20}}(?:里|里面|内|中|上|下|边|旁边|这边|那边|这里|那里)$"
)
_ZH_OPEN_BA_RE = re.compile(
    rf"^{_ZH_OPT_LEAD}(?:把|将)[^，,。！？?!]{{1,16}}$"
)
_ZH_OPEN_RECIPIENT_RE = re.compile(
    rf"^{_ZH_OPT_LEAD}(?:给|跟)[^，,。！？?!]{{1,10}}$"
)
# Action verb + bare locative without object (e.g. "打开桌面上", "看屏幕上"; keeps "打开桌面" at 0 ms)
_ZH_OPEN_LOC_VERB_RE = re.compile(
    r"(?:打开|点击|点|找|看|关闭|关掉)(?:一下)?(?:当前|现在)?(?:桌面|屏幕|网页|页面|窗口|浏览器|文件夹|任务栏)(?:上|上面|里|里面|中)$"
)
# Dangling naming / copula / temporal-object-less verb (e.g. "然后要指定一本叫", "大概是在", "找一找上周")
_ZH_OPEN_NAMING_COPULA_RE = re.compile(
    r"(?:(?:叫做?|称为|名叫|大概是在|大约是在|应该是在|就是说|比如说我是|我是|是在)$"
    r"|(?:找(?:一找|一下)?|搜(?:一搜|一下)?|查(?:一查|一下)?|看(?:一看|一下)?)(?:上周|本周|下周|昨天|今天|明天|最近|刚才|刚刚)$)"
)
# Standalone adjectives / colors / confirmations ending in 的 that ARE complete (must remain 0 ms)
_ZH_COMPLETE_DE_TAIL_RE = re.compile(
    r"(?:好的|是的|对的|真的|假的|可以的|行的|没问题的|一样的|差不多的|新的|旧的|大的|小的|高的|低的|"
    r"长的|短的|快的|慢的|多的|少的|色的|[红蓝绿黑白黄紫橙灰粉棕金银]的|来的|去的|了的|做的|写的|说的|给的)$"
)
_ZH_COMPLETE_DE_LEAD_RE = re.compile(r"^(?:请|请你|帮我|给我)?(?:点|点击|选|选中|用|换|改|买|看|画|要|留|删|关闭|关掉|打开)")

# Transitive verb + optional aspect + open indefinite numeral-classifier WITHOUT a head noun:
#   e.g. "帮我写一个", "给他发一条", "新建一份", "画一张", "找一篇"
#   Excludes complete contextual commands like "换一个", "选一个", "点这个", "打开那个".
_ZH_OPEN_CLASSIFIER_RE = re.compile(
    r"(?:写|打|输入|填|填写|发|发送|回|回复|新建|创建|建|做|制作|画|生成|翻译|改|搜|搜索|查|查找|找|"
    r"打开|启动|下载|安装|复制|加|添|添加|插|插入|留|说|问|讲|起|取|举|列)"
    r"(?:一下|下|一)?(?:一?[个份段条张句篇封首部本款只些点位名套组页行])$"
)

# Strictly object-requiring transitive verbs or quotative/content introducers at the end
# (Excludes contextual screen commands like "翻译一下", "解释一下", "介绍一下", "点一下")
_ZH_OPEN_TRANSITIVE_RE = re.compile(
    r"(?:(?:打开|启动|搜索|查找|检索|输入|键入|填写|写入|写下|写上|新建|创建|安装|下载|卸载)(?:一下|下)?|"
    r"搜一下|搜一搜|搜个|搜下|查一下|查一查|百度一下|谷歌一下|命名为|叫做|改成|改为|换成|换为|"
    r"切换到|切到|跳转到|告诉我|问一下|问他|问她|发给|转给|发消息给|回复给)$"
)
_ZH_OPEN_QUOTATIVE_RE = re.compile(
    r"(?:(?:发(?:消息|信息|微信|邮件|评论|短信)?|回复|回他|回她|跟[^，,。]{1,8}|对[^，,。]{1,8})说|"
    r"(?:我(?:说|指|想说|要说)的是|意思是)|"
    r"(?:内容|正文|标题|文件名|名称|名字)(?:是|为|叫|写成|改成))$"
)
_ZH_OPEN_HELPER_VERB_RE = re.compile(
    r"(?:帮我|给我|请你?|麻烦你?)(?:写|做|画|查|找|搜|发|改|建|编|起|填)$"
)
_ZH_OPEN_LOC_ATTR_RE = re.compile(
    r"(?:桌面|电脑|屏幕|网页|页面|窗口|目录|文件夹|任务栏|列表)(?:上|里|里面|中|左[侧边]|右[侧边])的$"
)
# General sequential dictation / character-by-character / partial-code continuation openness
# (e.g. "先是大写的P", "然后再是A", "密码是大写的P", "我的验证码是814", "手机号是159")
_ZH_OPEN_DICTATION_RE = re.compile(
    r"(?:^(?:(?:嗯|呃|额|然后|接着)?(?:再|先)?是(?:大写的|小写的)?[A-Za-z0-9_@.\-]{1,4})$"
    r"|(?:密码|账号|地址|网址|编号)(?:是|为)?(?:大写的|小写的)[A-Za-z0-9]{1,3}$"
    r"|(?:验证码|校验码|动态码|口令)(?:是|为)?\s*\d{2,4}$"
    r"|(?:手机号|手机号码|电话|电话号码)(?:是|为)?\s*\d{3,8}$"
    r"|(?:然后|接着)(?:再)?(?:是|加)(?:大写的|小写的)?[A-Za-z0-9艾特下划线点杠]{1,4}$)",
    re.I,
)
# Trailing open mental/desire verb or existential determiner awaiting its object/clause
# (e.g. "不要快照，我想", "桌面上有一个", "发给刚才我打开的那个", "右下角有一个哦")
_ZH_OPEN_EXISTENTIAL_OR_DESIRE_RE = re.compile(
    r"(?:(?:[，,]\s*|^)(?:我|你)?(?:想|想要|希望|打算|准备|需要)$"
    r"|有一个(?:哦|啊|呀)?$"
    r"|(?:刚才|刚刚|前面|上面|下面)(?:我|你)?(?:打开|看到|说的|提到|进入|选)的(?:那个|这个)$)"
)

# Unclosed prepositional topic phrase (e.g. "写一个关于端侧", "针对手机端")
# or dangling relational/temporal attributive awaiting a head noun (e.g. "关于AI的", "明天的", "智能的相关").
# Headless nominalizations ("点那个蓝色的", "换一个大的", "好的") stay 0ms!
_ZH_OPEN_TOPIC_PREP_RE = re.compile(r"(?:关于|针对|对于|围绕)[^，,。！？?!]{0,4}$")
_ZH_OPEN_ATTRIBUTIVE_RE = re.compile(
    r"(?:(?:关于|针对|对于|围绕|按照|根据)[^，,。！？?!]{1,14}|"
    r"(?:相关|有关|方面|昨天|今天|明天|最近|最新|上周|本周|下周|去年|今年|明年|"
    r"(?:近|最近|过去|未来)?\s*[\d一二两三四五六七八九十百]+\s*(?:天|周|月|年|小时|分钟)))的$"
    r"|(?<![不无没])(?:相关|有关)$"
)
# English open syntactic endings: trailing determiners, prepositions, conjunctions, or strictly transitive verbs
_EN_OPEN_END_RE = re.compile(
    r"(?:^|\s)(?:"
    r"and|or|but|then|so|because|while|when|if|that|which|about|with|for|to|from|into|onto|of|in|on|at|by|"
    r"the|a|an|my|your|his|her|their|our|please|could\s+you|can\s+you|um|uh|"
    r"open|launch|search(?:\s+for)?|find|look\s+up|type|write|enter|create|make|new|"
    r"send|reply\s+to|tell|ask|switch\s+to|go\s+to|navigate\s+to|change\s+to|rename\s+to|"
    r"move\s+to|copy\s+to|click\s+on|install|download|saying"
    r")$",
    re.I,
)


def is_incomplete_clause(text: str) -> bool:
    """Return True when `text` is syntactically open and likely awaiting a brief continuation."""
    raw = (text or "").strip()
    if not raw:
        return False

    # Never hold stop commands or explicit complete questions (e.g. "这是什么？", "What time is it?")
    if is_stop_intent(raw):
        return False
    if raw.endswith(("?", "？")):
        return False

    # Explicit open trailing punctuation (comma, colon, ellipsis)
    if _OPEN_PUNCT_RE.search(raw):
        return True

    # Strip SenseVoice auto-appended terminal period/exclamation for grammatical inspection
    body = raw.rstrip("。.！! \t")
    if not body:
        return False

    norm_low = re.sub(r"\s+", " ", body).strip().lower()
    if norm_low in _COMPLETE_STANDALONE:
        return False

    # 1. Trailing hesitation / coordinating conjunction / subordinated clause / bare polite opener
    if _ZH_TRAILING_LINKER_RE.search(body) or _ZH_TRAILING_SUBORD_RE.search(body) or _ZH_BARE_FRAME_RE.match(body):
        return True

    # 2. Dangling coverb/preposition or unresolved prepositional/把/给 frame without a verb
    if _ZH_DANGLING_COVERB_RE.search(body) or _ZH_OPEN_LOC_VERB_RE.search(body) or _ZH_OPEN_NAMING_COPULA_RE.search(body):
        return True
    if not _ZH_PREDICATE_VERB_RE.search(body):
        if (
            _ZH_OPEN_LOCATIVE_RE.match(body)
            or _ZH_OPEN_BA_RE.match(body)
            or _ZH_OPEN_RECIPIENT_RE.match(body)
            or _ZH_OPEN_LOC_ATTR_RE.search(body)
        ):
            return True

    # 2.5 General dangling Chinese attributive modifier (`...的` / `...出的那个`) awaiting its head noun
    if body.endswith(("的那个", "的这个")) and not _ZH_COMPLETE_DE_LEAD_RE.match(body):
        return True
    if (
        body.endswith("的")
        and 3 <= len(body) <= 14
        and not _ZH_COMPLETE_DE_TAIL_RE.search(body)
        and not _ZH_COMPLETE_DE_LEAD_RE.match(body)
    ):
        return True

    # 3. Open indefinite numeral-classifier / strictly transitive verb / quotative introducer / dangling attributive
    if (
        _ZH_OPEN_CLASSIFIER_RE.search(body)
        or _ZH_OPEN_TRANSITIVE_RE.search(body)
        or _ZH_OPEN_QUOTATIVE_RE.search(body)
        or _ZH_OPEN_HELPER_VERB_RE.search(body)
        or _ZH_OPEN_TOPIC_PREP_RE.search(body)
        or _ZH_OPEN_ATTRIBUTIVE_RE.search(body)
        or _ZH_OPEN_DICTATION_RE.search(body)
        or _ZH_OPEN_EXISTENTIAL_OR_DESIRE_RE.search(body)
    ):
        return True

    # 4. English syntactically open endings
    if _EN_OPEN_END_RE.search(body):
        return True

    return False


def stitch_clauses(head: str, tail: str) -> str:
    """Seamlessly join two fragments of a multi-breath utterance without stray mid-sentence periods."""
    h = (head or "").strip()
    t = (tail or "").strip()
    if not h:
        return t
    if not t:
        return h

    # Drop auto-inserted terminal period on the open head (keep commas/colons intact)
    h = re.sub(r"[。.]+$", "", h).rstrip()
    if not h:
        return t

    # Keep contiguous multi-breath digit chunks joined cleanly (e.g. OTP "814" + "649" -> "814649"),
    # while still inserting a space between ASCII words (e.g. "open" + "chrome" -> "open chrome").
    if h[-1].isdigit() and t[0].isdigit():
        return f"{h}{t}"
    if h[-1].isascii() and h[-1].isalnum() and t[0].isascii() and t[0].isalnum():
        return f"{h} {t}"
    return f"{h}{t}"
