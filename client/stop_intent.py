"""Recognize direct requests to interrupt the desktop assistant, not quoted words.

Use partial=True for unfinished ASR. A fragment such as "取消" can grow into
"取消订阅", so defer it until the final transcript. Explicit imperatives can
interrupt early. This is a small bilingual grammar, not a speaker detector.
Only the leading command is examined. ASR that drops a dictation prefix or
rewrites an earlier hypothesis can still change the apparent intent.
"""
from __future__ import annotations

import re
import unicodedata

_SEPARATOR = re.compile(r"[,。.!?;:、…]+")
_TRAILING_SEPARATOR = re.compile(r"[,。.!?;、…]+")
_QUOTE_CHARS = frozenset('"\'“”‘’「」『』')
_PREFIX = re.compile(
    r"^(?:(?:hey\s+)?(?:qwen\s*dive|sky\s*dive|千跃|问跃|天问|小云|(?:电脑|ai|小)?助手)"
    r"|ok(?![a-z])|okay(?![a-z])|好了?|行了?|我这|请你?|麻烦你?|你好|你|给我|帮我|哎呀?|喂+|不对|错了|太[笨傻]了"
    r"|please\b|(?:can|could|would) you\b)[\s,。.!?;:、…]*"
)
_URGENT = re.compile(r"^(?:现在就?|先|立刻|马上|立即|赶紧|赶快|快点?|暂时|紧急|千万|全部|全都|都)")
_OBJECT = (
    r"(?:(?:现在|当前|这[个次]|那[个次]|所有|全部|刚[才刚]|手头|眼下|正(?:在)?(?:做|处理|执行|进行|运行))的?){0,2}"
    r"(?:操作|任务|命令|指令|动作|步骤|请求)"
)
_ACTION = (
    r"(?:操作|动手|动|按|点(?:击|开|赞)?|输入|打字|修改|执行|运行|做|弄|滑动|滚动|滚|拖动|控制|移动|"
    r"发送|发布|发|评论|回复|刷新|刷|提交|打开|说话|说)"
    rf"(?:鼠标|键盘|屏幕|电脑|这[个里]|那[个里]|它|下去|评论|消息|内容|帖子|动态|文字|弹幕|信息|回复|{_OBJECT})?"
)
_ZH = re.compile(
    r"(?:"
    r"停(?:一停|下(?:来)?|住|手|一会儿?)?(?:(?:不要|别)动)?|暂停|停止|取消掉?|中止|终止|急停|打住|到此为止"
    rf"|(?:把|将){_OBJECT}(?:先|立刻|马上)?(?:停下(?:来)?|暂停|停止|终止|中止|取消掉?)"
    r"|算了|我操|等(?:一下|一等|一会儿?|会儿?|等)"
    r"|(?:没事[，,\s]*)?我(?:自己)?来(?:就行|就好|吧|弄|做|搜|操作|点|处理)?|(?:不用|别)你(?:了|来|管|弄|操作)?|(?:不用|别)管了"
    rf"|(?:停止|暂停|取消|中止|终止)(?:{_OBJECT}|{_ACTION})"
    r"|(?:不要|不用|别|不许|不准|不必|禁止)(?:再|给我|先|继续|一直){0,3}"
    rf"(?:继续(?:下去|{_OBJECT})?|{_ACTION})"
    r")(?:了|啦|吧|啊|呀|哈|哦|好吗|好不好|一下|谢谢){0,3}"
)
_EN = re.compile(
    r"(?:(?:stop|pause|wait|halt|abort|cancel)"
    r"(?: (?:it|that|this|here|everything|all|(?:the |this |all |current )?(?:operation|task|command)s?"
    r"|typing|clicking|moving|scrolling|posting|sending|doing that|what you(?:'re| are) doing))?"
    r"|wait (?:a |one )?(?:sec(?:ond)?|minute|moment)|hold on|hang on|never ?mind"
    r"|i(?:'ll| will) do it(?: myself)?|let me do it|i got it"
    r"|(?:don't|do not) (?:continue|proceed|click|type|move|post|send|keep (?:clicking|typing|scrolling|posting|sending)"
    r"|(?:click|touch|do|execute|post|send) (?:it|that|anything)))"
    r"(?: (?:now|right now|immediately|please|anymore)){0,2}"
)
_DEFER = {"停", "暂停", "停止", "取消", "中止", "终止", "我操", "算了", "等会", "等会儿",
          "我来", "我来吧",
          "stop", "pause", "wait", "cancel", "halt", "abort"}
_REPEAT_STOP = re.compile(r"停{2,}|(?:停止){2,}(?:操作|任务)?|(?:别动){2,}|stop(?: stop)+")
_MENTION = re.compile(r"^(?:这个(?:词|字|按钮)|是什么|什么意思|怎么|为什么|如何|在哪|what does|what is|how do)")
_LITERAL_LEAD = re.compile(
    r"(?:搜索|搜一下|搜一搜|搜个|查找|查一下|输入|打字|键入|写下|写出|写上|打出来|打出|朗读|读出|念出|告诉我|"
    r"什么意思|是什么意思|不要停|别停|不用暂停|别暂停|不要暂停|不要取消|别取消|不要停止|别停止|"
    r"\b(?:type|write|search|find|say|dictate|don't stop|do not stop|don't pause|do not pause|don't cancel|do not cancel)\b)",
    re.I,
)


def _strip_leading_modifiers(text: str) -> tuple[str, bool]:
    s = text.strip()
    urgent = False
    for _ in range(8):
        prefix = _PREFIX.match(s)
        if prefix:
            s = s[prefix.end():]
            continue
        adverb = _URGENT.match(s)
        if not adverb:
            break
        urgent = True
        s = s[adverb.end():].lstrip(" ,。!")
    return s, urgent


def is_stop_intent(text: str, *, partial: bool = False) -> bool:
    """True for an imperative stop. Never scan arbitrary substrings or quoted payloads."""
    if not isinstance(text, str):
        return False
    s = unicodedata.normalize("NFKC", text).casefold().replace("’", "'").strip()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", s)
    s, urgent = _strip_leading_modifiers(s)
    parts = _SEPARATOR.split(s, maxsplit=1)
    clause = parts[0].strip()
    if not clause or (clause in _DEFER and len(parts) > 1 and _MENTION.match(parts[1].strip())):
        return False
    if _REPEAT_STOP.fullmatch(clause):
        return True
    if partial and clause in _DEFER and not (urgent and clause == "停"):
        return False
    if _ZH.fullmatch(clause) or _EN.fullmatch(clause):
        return True
    # Multi-clause final utterance support (e.g. "把评论区往上滚动，不要再发送评论了" / "不对，停下来"):
    # strictly guarded against partials, quotes, colons (dictation payloads), and search/literal leads!
    if partial or any(ch in text for ch in _QUOTE_CHARS) or ":" in s or "：" in s:
        return False
    if _LITERAL_LEAD.search(clause):
        return False
    clauses = [c.strip() for c in _TRAILING_SEPARATOR.split(s) if c.strip()]
    for idx in range(1, len(clauses)):
        tail, _ = _strip_leading_modifiers(clauses[idx])
        if not tail:
            continue
        if idx + 1 < len(clauses) and tail in _DEFER and _MENTION.match(clauses[idx + 1]):
            continue
        if _REPEAT_STOP.fullmatch(tail):
            return True
        if tail not in _DEFER and (_ZH.fullmatch(tail) or _EN.fullmatch(tail)):
            return True
    return False
