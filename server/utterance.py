"""Split the request from its arguments before routing it or choosing a search scope."""
from __future__ import annotations

import re
from dataclasses import dataclass

# Trim at clause boundaries only. Never normalize spaces or punctuation in a query.
_PREFIX = re.compile(
    r"^(?:hey\b|qwen\s*dive|sky\s*dive|千跃|问跃|天问|小云|助手|请你?|麻烦你?|帮我|给我|"
    r"帮忙|请帮忙|劳驾|我想(?:请你)?|你能不能|能不能|能否|可不可以|你可以|你能|可以帮我|能帮我|能给我|可以给我|"
    r"(?:等|等到)(?:你|助手)?(?:做|处理|执行|操作)完(?:了|之后|以后|后)?|"
    r"(?:你)?(?:自动|自己|随便)|"
    r"(?:来|喂+|哎+|诶|嗯+|啊+|那个|对了|(?:这是)?新问题|新任务|调整(?:一下)?刚才的(?:操作|任务)?)[，,\s]+|"
    r"现在|先|再|然后|接着|接下来|顺便|继续|please\b|could you\b|can you\b|would you\b|will you\b)[\s，,。:：]*", re.I,
)
_HERE = re.compile(
    r"^(?:(?:只|仅|就|仅仅)?在(?:这(?:里|儿|边)|里(?:面|边)?|这(?:个|一)?|当前|刚(?:刚|才)打开的?)"
    r"(?:面|个)?(?:页面|网页|网站|窗口|应用|软件|平台|程序|界面|标签页|站点|页|app)?(?:里(?:面)?|内|中|上)?"
    r"|(?:只|仅|就)?在?(?:站内|本(?:页面?|窗口|站|应用))(?:中|内|上|里)?|within (?:this|the current) (?:page|site|app)\b)[，,\s]*", re.I,
)
_WEB = re.compile(r"^(?:全网|上网|去网上|到网上|在网上|网上|搜索引擎|用(?:浏览器|搜索引擎)|在浏览器(?:里|中)|web\s+search\b|search (?:the )?web\b)", re.I)
_SEARCH = re.compile(
    r"^(?:搜[索素](?![框栏结果引擎历史记录页条])|搜一搜|搜下|搜一下|搜个|搜(?![狗索素])|查找|查一下|查一查|查查|查下|检索|search(?:\s+for)?\s+|find\s+)"
    r"(?:一下)?[ \t:：]*(.+)$", re.I,
)
_LITERAL = re.compile(
    r"^(?:输入|键入|打字|打出|填写|写入|写下|写上|粘贴|复制|朗读|念出|读出|听写|"
    r"(?:在|往)[^，。；！？\n]{1,32}?(?:里|中|上)?(?:输入|写入|写上|写下|填入|键入)|"
    r"把.{1,80}(?:写入|输入|填入|记在|复制到)|(?:type|write|enter|paste|dictate)\b)", re.I,
)
_QUERY = re.compile(
    r"^(?:(?:你|我|你们|它|刚才|刚刚|刚|刚才的|之前|这次|上次|这一步|能解释一下|能告诉我|到底|请问)[，,\s]*){0,5}"
    r"(?:为什么|怎么会|怎么又|怎么才|怎么能|怎么做|怎么用|怎么操作|怎样|如何|为啥|是否|是不是|"
    r"解释|讲解|介绍一下|总结|分析一下|描述|告诉我|翻译|what\b|why\b|where\b|when\b|how\b|explain\b|describe\b|translate\b)", re.I,
)
_MENTION = re.compile(
    r"(?:什么意思|是什么意思|这个词怎么(?:读|说|写)|这句话怎么(?:读|说|翻译)|为何失败|是怎么回事|为什么会这样)[？?。！!]*$"
)
_CORRECT = re.compile(
    r"^(?:(?:你|你又|现在|正在|刚才|刚刚|又|还是|这次|一直|都|操作|根本|已经|我说的)[，,\s]*){0,6}"
    r"(?:错了|不对|不是[这那]|我说的是|我指的是|应该(?:点|选|按|输)|"
    r"我没(?:有)?让你|谁让你|不是让你|我让你|我是说(?:让你|你)|我是让你|"
    r"(?:画|写|打|点|选|开|发|找|搜)的?都是错的|"
    r"(?:顺序|方向|位置|对象|目标|内容|左右|上下|弄|搞|拖|选|放)(?:弄|搞)?(?:反|错|颠倒)了|"
    r"(?:不是|不要|别|不要再|不用)[^，,。；;！？\n]{1,32}[，,。；;]\s*(?:而?是|应该|直接|改|换|要|请|选|点|用|我没)|"
    r"(?:打开|输入|选择|点击|[按点输选搜找开做答])(?:错|偏|歪)(?:了|啦|对象|位置|地方)?|"
    r"没(?:打开|输入|选择|点击|[按点输选搜找开做答])(?:对|中|到)|"
    r"换成|改成|换一个|换旁边|换到|重新来|重来|(?:点|在|选)?[左右上下](?:边|面)(?:那|这)?|"
    r"往[左右上下]|再[低高快慢]一点|快一点|慢一点|wrong\b|no[, ]|instead\b)", re.I,
)
# Two-clause repairs can refer to an arbitrary attribute. Require both a
# negative assessment and an explicit replacement, outside literal content.
_REPAIR = re.compile(
    r"^(?:不是|别选|不要|不用|[^，。；！？\n]{0,32}(?:错了|偏了|不对|反了))[^，。；！？\n]{0,30}"
    r"[，,。；;]\s*(?:我(?:说|指|想要)的是|应该|而?是|直接|改(?:成|为|选)|换|往|向|请|用)"
    r"|^[^，,。；;！？\n]{2,18}[，,]\s*(?:不用|不要|别)[^，,。；;！？\n]{1,12}"
    r"|(?:你)?不要(?:再)?(?:下载|打开|安装|点|点击|选|加注|发送|删|删除|关闭|搜索)[^，,。；;！？\n]{1,20}[，,。]\s*(?:我没|我没有|不是)"
)
_CONTROL = re.compile(
    r"^(?:打开|启动|关闭|关掉|点击|点|按|选择|选中|选第|双击|右键|拖|拖动|拉到|滑|滑动|滚|翻到|"
    r"画(?:个|一|张|幅|出|线|圆|框|图|的)|涂(?:成|色|上)|绘制|擦除|清空|清理|勾选|取消勾选|折叠|展开|"
    r"下载|克隆|拉取|解压|安装|配置|创建|生成|"
    r"开一把|开一局|玩一下|玩几关|打一把|出牌|结束回合|跳过回合|继续玩|"
    r"给[^，,。；;！？?!\n]{1,20}(?:发|说|回|点|转|留)|跟[^，,。；;！？?!\n]{1,16}(?:说|发)|告诉(?!我)[^，,。；;！？?!\n]{1,16}|"
    r"问(?:一下|一问|问)(?:他|她|它|对方|老板|同事|朋友|群里|客服)|"
    r"调整|调节|修改|改动|旋转|翻页|调[高低大小到至成]|放到|放入|移到|移动到|传到|传给|发给|总结到|汇总到|整理到|写到|"
    r"找到(?!原因|问题)|刷(?:金币|广告|视频|一下)|"
    r"松开|快捷键|新建|删除|删了|删掉|卸载|发送|提交|保存|切换|切到|最小化|最大化|执行|运行|重启|"
    r"播放|下一页|上一页|算|计算|回车|把|将|跳转|回到|刷新|设置|退出|截[屏图]|剪切|全选|撤销|撤回|全屏|恢复|"
    r"在.{1,28}(?:搜|查找|找|点击|打开|拖动|输入)|\d+\s*[加减乘除+*/-]|"
    r"(?:open|launch|search|find|click|drag|swipe|scroll|press|select|close|save|adjust|rotate|move|send|delete|"
    r"minimize|maximize|restore|refresh|switch|play|pause|mute|unmute|copy|paste|undo|redo|zoom)\b)", re.I,
)
_PAIRS = {'“': '”', '「': '」', '『': '』', '"': '"', '‘': '’'}


@dataclass(frozen=True)
class Request:
    kind: str
    query: str = ""
    current_view: bool = False


_SPEECH_FRAME_PREFIX = re.compile(
    r"^(?:(?:我(?:说|找|指|要|想|让)的是|我的意思是|我是说|我是让|我让你?|我要你|我叫你|而?是|直接|说|你)(?:帮我|给我|去|再)?[\s，,：:]*)+",
    re.I,
)
_REJECTION_LEAD_RE = re.compile(
    r"^(?:(?:呃|额|嗯|哎|喂|你|刚才|刚刚)[，,\s]*)*"
    r"(?:(?:[这那][个里边]?[^，,。！？?]{0,8})?(?:不对|错了|没找到|搞错了|做错了)|"
    r"你是不是(?:做错了|搞错了|点错了|搜错了)|不用|不要|别|不是|为什么你|你怎么|怎么(?:是|变成|歪了)|谁让你|我没(?:有)?让你)",
    re.I,
)


def _strip_clause_frames(clause: str) -> str:
    c = clause.strip()
    for _ in range(10):
        pm = _PREFIX.match(c)
        if pm:
            c = c[pm.end():]
            continue
        hm = _HERE.match(c)
        if hm:
            c = c[hm.end():]
            continue
        sm = _SPEECH_FRAME_PREFIX.match(c)
        if sm:
            c = c[sm.end():]
            continue
        break
    return c


def _is_imperative_clause(clause: str) -> bool:
    c = _strip_clause_frames(clause)
    if not c or _MENTION.search(c):
        return False
    return bool(_CONTROL.match(c) or _LITERAL.match(c) or _WEB.match(c) or _SEARCH.match(c))


def _has_trailing_imperative(body: str) -> bool:
    """True when a compound sentence starts with a question/complaint/rejection but contains an explicit action clause."""
    sub_clauses = [c.strip() for c in re.split(r"[？?。！!；;，,]+", body) if c.strip()]
    if len(sub_clauses) < 2:
        return False
    return any(_is_imperative_clause(tail_c) for tail_c in sub_clauses[1:])


def _has_leading_imperative_with_tail_check(body: str) -> bool:
    """True when a sentence leads with an explicit action/directive and ends with a confirmation/rhetorical tag
    (e.g. '我要你搜索X，你怎么干嘛呢？', '你自动帮我看广告刷金币，明白了吗？', '再调整一下，你看看在哪里可以调整')."""
    sub_clauses = [c.strip() for c in re.split(r"[？?。！!；;，,]+", body) if c.strip()]
    if not sub_clauses:
        return False
    return _is_imperative_clause(sub_clauses[0])


def is_replacement_directive(text: str) -> bool:
    """True when the user rejects the active wrong action AND issues an explicit replacement command.

    Examples (zero app-specific patterns):
      - "不用画了，直接关闭"
      - "不是打开文件，是把窗口拖过来"
      - "为什么你去找文件了呢？我是说打开那个软件"
      - "这个不对，关闭"
    """
    body = (text or "").strip(" \t，,。！？?!")
    if not body or not _REJECTION_LEAD_RE.match(body):
        return False
    return _has_trailing_imperative(body)


def parse_request(text: str) -> Request:
    """Classify the leading speech act. Unclear speech may need model review."""
    body = text.strip(" \t，,。")
    here = False
    for _ in range(12):
        if prefix := _PREFIX.match(body):
            body = body[prefix.end():]
        elif location := _HERE.match(body):
            body = body[location.end():]
            here = True
        else:
            break
    if _WEB.match(body):
        return Request("action")
    if search := _SEARCH.match(body):
        query = search[1].strip()
        if len(query) >= 2 and _PAIRS.get(query[0]) == query[-1]:
            query = query[1:-1].strip()
        return Request("search", query, here)
    if _LITERAL.match(body):
        return Request("literal")
    if _QUERY.match(body) or _MENTION.search(body):
        if _has_trailing_imperative(body):
            return Request("action")
        return Request("question")
    if body[:1] in _PAIRS:
        return Request("question" if any(c in body for c in "？?") else "unclear")
    if _CORRECT.match(body) or _REPAIR.match(body):
        return Request("correction")
    if _CONTROL.match(body):
        return Request("action")
    # Leading framed directive followed by rhetorical complaint/confirmation (e.g. "我要你搜索X，你怎么干嘛呢？")
    if _has_leading_imperative_with_tail_check(body):
        return Request("correction" if re.search(r"你怎么|干嘛呢|搞什么|错了|不对|没找到|不是让你", body) else "action")
    # Explicit UI scroll / locate-box / game-play directives override casual fillers like "看看" / "怎么都行"
    if re.search(
        r"往下滑|往上滑|滑一滑|往下滚|往上滚|滚一滚|翻一下|找到.{0,12}(?:框|按钮|区|栏)|"
        r"评论一下|发(?:一条|个)?评论|点赞|收藏|点进|点开|刷.{0,10}朋友圈|发出去|"
        r"开一把|开一局|玩一下|玩几关|一直玩|继续玩|随便玩|怎么玩都行|结束回合|拖动.{0,8}(?:卡|牌|滑块)",
        body,
    ):
        return Request("correction" if re.search(r"好像|错了|不对|刚刚发的是|不是", body) else "action")
    # Strip concessive "随便怎么都行/怎么玩都行" before checking interrogative "怎么"
    q_body = re.sub(r"(?:随便)?怎么(?:玩|弄|搞|做|样)?都行", "", body)
    if _has_trailing_imperative(body):
        return Request("correction" if _REJECTION_LEAD_RE.match(text.strip()) else "action")
    if re.search(r"什么意思|什么|怎么|解释|哪[个里]|多少|几个|有没有|区别|对比|报错|帮我想|想个|看看|[？?]$", q_body):
        return Request("question")
    return Request("unclear")


# Meaningful content check: at least one Unicode letter, CJK ideograph, or ASCII digit.
# Pure punctuation/symbol typos like "、", "。", "...", "," carry zero semantic intent.
_MEANINGFUL_CHAR_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\u00c0-\u024f\u0400-\u04ff]")

# Generic guard so OS/external-app audio commands ("把电脑静音", "把系统音量关了", "会议里闭麦")
# are NEVER hijacked by QwenDive's own microphone self-control channel.
_EXTERNAL_AUDIO_SCOPE_RE = re.compile(
    r"系统|电脑(?:声音|音量|静音)|扬声器|喇叭|外放|媒体音量|音量|通话|会议|游戏|直播|连麦|里面|里的|对方|speaker|system\s+volume",
    re.I,
)
_SELF_MUTE_MIC_RE = re.compile(
    r"^(?:(?:那|好|好的|请|请你|帮我|给我|先|现在|我|我可以|你|你可以|可以|能不能|可不可以|不是|我已经让你|让我)[\s，,]*){0,6}"
    r"(?:闭麦|关麦|关闭麦克风|把麦克风关(?:了|掉|闭)?|关掉麦克风|静音麦克风|"
    r"不要(?:再)?听(?:我说话|语音)|别(?:再)?听(?:我说话|语音)|"
    r"(?:切(?:换)?(?:到|成|为)?|用|改为|改成|开启|进入)?(?:纯文本|仅文字|纯文字)(?:控制|模式|输入)?|"
    r"(?:可以)?不(?:用)?语音[，,\s]*(?:纯文本|仅文字|打字)(?:控制|输入)?|"
    r"只用(?:文字|打字)(?:控制|输入)?|"
    r"mute(?:\s+(?:the|your|my))?\s+mic(?:rophone)?|text[- ]only(?:\s+mode)?)"
    r"(?:了)?(?:吧|啊|呀|吗|呢|行吗|可以吗|好吗|please)?[？?。！!\s]*$",
    re.I,
)
_SELF_UNMUTE_MIC_RE = re.compile(
    r"^(?:(?:请|请你|帮我|给我|先|现在|我|我可以|你|你可以|可以|能不能|可不可以)[\s，,]*){0,5}"
    r"(?:开麦|打开麦克风|把麦克风打?开|开启麦克风|恢复麦克风|取消闭麦|恢复语音(?:控制|输入)?|"
    r"开始听我说话|unmute(?:\s+(?:the|your|my))?\s+mic(?:rophone)?)"
    r"(?:了|吧|啊|呀|吗|呢|please)?[？?。！!\s]*$",
    re.I,
)
_SELF_CTRL_LEAD_RE = re.compile(
    r"^(?:(?:hey\s+)?(?:qwen\s*dive|sky\s*dive|千跃|问跃|天问|小云|(?:电脑|ai|小)?助手)|喂+|哎+|诶|嗯+|啊+|哦+|那个|好了?|对了|听我说)[\s，,。!！:：]+",
    re.I,
)
_SELF_SLEEP_RE = re.compile(
    r"^(?:"
    r"(?:(?:好的?|那|请|请你|你|先|现在)[\s，,]*){0,3}"
    r"(?:去?休眠|进入休眠|待机|去待机|退下|先退下|闭嘴退下|关掉你自己|关闭你自己|退出操作(?:模式)?|go\s+to\s+sleep|standby\s+mode)"
    r"|(?:(?:好的?|那|请|请你|放到后台(?:就行了)?|放在后台(?:就行了)?)[，,\s]*){0,2}"
    r"(?:你(?:可以|先|就)?[\s，,]*)(?:退吧|退出(?:吧|操作(?:模式)?)?)(?:[\s，,]*你?退(?:出)?(?:吧)?)?"
    r")(?:吧|了|啊|呀|please)?[。！!\s]*$",
    re.I,
)
_SELF_CONT_ON_RE = re.compile(
    r"^(?:(?:好的?|那|请|请你|帮我|给我|先|现在|把)[\s，,]*){0,4}"
    r"(?:(?:开启|打开|进入|启动|切(?:换)?(?:到|成)?)\s*持续模式|"
    r"(?:turn\s+on|enable|start|enter)\s+continuous(?:\s+mode)?)"
    r"(?:吧|了|啊|呀|一下|please)?[。！!\s]*$",
    re.I,
)
_SELF_CONT_OFF_RE = re.compile(
    r"^(?:(?:好的?|那|请|请你|帮我|给我|先|现在|把)[\s，,]*){0,4}"
    r"(?:(?:关闭|关掉|退出|停止|取消|结束)\s*持续模式|"
    r"(?:turn\s+off|disable|stop|exit)\s+continuous(?:\s+mode)?)"
    r"(?:吧|了|啊|呀|一下|please)?[。！!\s]*$",
    re.I,
)
_SELF_TTS_ON_RE = re.compile(
    r"^(?:(?:好的?|那|我|请|请你|帮我|给我|先|现在|把)[\s，,]*){0,5}"
    r"(?:(?:打开|开启|恢复|启用|取消静音)(?:你的)?(?:[语声][音言](?:播报|回复|朗读|播放|输出|模式)|声音播报|播报声音)|"
    r"(?:打开|开启)你的声音|(?:取消|关闭|退出)静音(?:回复|模式)|"
    r"(?:打开|开启)(?:这个)?回复(?:的?时候)?有声音|(?:可以)?发出(?:声音|语音)|"
    r"(?:turn\s+on|enable|unmute)\s+(?:voice\s+reply|tts|speech\s+output))"
    r"(?:吧|了|啊|呀|一下|吗|可以吗|行吗|好吗|please)?[？?。！!\s]*$",
    re.I,
)
_SELF_TTS_OFF_RE = re.compile(
    r"^(?:(?:好的?|那|我|请|请你|帮我|给我|先|现在|把)[\s，,]*){0,5}"
    r"(?:(?:关闭|关掉|停止|取消)(?:你的)?(?:[语声][音言](?:播报|回复|朗读|播放|输出|模式)|声音播报|播报声音)|"
    r"(?:切回|切换(?:到|成)?|开启|进入)?静音(?:回复|模式)|(?:不要|别)(?:再)?(?:出声|说话|[语声][音言]播报)了?|"
    r"(?:turn\s+off|disable|mute)\s+(?:voice\s+reply|tts|speech\s+output))"
    r"(?:吧|了|啊|呀|一下|吗|可以吗|行吗|好吗|please)?[？?。！!\s]*$",
    re.I,
)
_SIDEBAND_COMPOUND_RE = re.compile(r"然后|接着|并且|再去|再帮|打开|启动|搜索|点击|输入|[\"'“”‘’「」]")
_SIDEBAND_VOL_GET_RE = re.compile(
    r"^(?:(?:请|请你|帮我|给我|麻烦你?|先|现在)?[\s，,]*){0,4}"
    r"(?:(?:查(?:看|一下|查)?|检测(?:一下)?|测试(?:一下)?|告诉我|读取|看看)?(?:(?:电脑|系统)?(?:当前|现在)|(?:当前|现在)(?:电脑|系统))(?:的)?(?:声音|音量)(?:是多少|多大|多少|状态)?|"
    r"(?:what(?:'s|\s+is)\s+(?:the\s+)?(?:current\s+)?(?:system\s+)?volume|check\s+(?:system\s+)?volume))"
    r"(?:吧|了|啊|呀|吗|呢|一下|please)?[？?。！!\s]*$",
    re.I,
)
_SIDEBAND_VOL_SET_RE = re.compile(
    r"^(?:(?:请|请你|帮我|给我|麻烦你?|先|现在)?[\s，,]*){0,4}"
    r"(?:把|将)?(?:电脑|系统)?(?:的)?(?:声音|音量)(?:调(?:到|至|成|节到|节至)?|设(?:置)?(?:为|成|到)?|改(?:到|至|为|成)?)\s*"
    r"(\d{1,3})\s*(?:%|个?百分点|分)?(?:吧|了|啊|呀|一下)?[。！!\s]*$",
    re.I,
)
_SIDEBAND_VOL_DOWN_RE = re.compile(
    r"^(?:(?:请|请你|帮我|给我|麻烦你?|先|现在)?[\s，,]*){0,4}"
    r"(?:(?:把|将)?(?:电脑|系统)?(?:的)?(?:声音|音量)(?:调低|降低|减小|调小|小一点|低一点)(?:一点|一些|下|一下)?|"
    r"(?:调低|降低|减小|调小)(?:一点|一些|下|一下)?(?:电脑|系统)?(?:的)?(?:声音|音量)|"
    r"(?:turn|lower)\s+(?:the\s+)?(?:system\s+)?volume\s*(?:down)?|volume\s+down)"
    r"(?:吧|了|啊|呀|一下|please)?[。！!\s]*$",
    re.I,
)
_SIDEBAND_VOL_UP_RE = re.compile(
    r"^(?:(?:请|请你|帮我|给我|麻烦你?|先|现在)?[\s，,]*){0,4}"
    r"(?:(?:把|将)?(?:电脑|系统)?(?:的)?(?:声音|音量)(?:调高|提高|加大|增大|调大|大一点|高一点)(?:一点|一些|下|一下)?|"
    r"(?:调高|提高|加大|增大|调大)(?:一点|一些|下|一下)?(?:电脑|系统)?(?:的)?(?:声音|音量)|"
    r"(?:turn|raise)\s+(?:the\s+)?(?:system\s+)?volume\s*(?:up)?|volume\s+up)"
    r"(?:吧|了|啊|呀|一下|please)?[。！!\s]*$",
    re.I,
)
_SIDEBAND_VOL_MUTE_RE = re.compile(
    r"^(?:(?:请|请你|帮我|给我|麻烦你?|先|现在)?[\s，,]*){0,4}"
    r"(?:(?:把|将)?(?:电脑|系统)(?:的)?(?:声音|音量)?(?:静音|关(?:了|掉|闭))|"
    r"(?:取消|解除)(?:电脑|系统)(?:的)?静音|"
    r"(?:mute|unmute)\s+(?:the\s+)?(?:system|computer)\s+(?:volume|audio|sound))"
    r"(?:吧|了|啊|呀|一下|please)?[。！!\s]*$",
    re.I,
)


def is_meaningless_noise(text: str) -> bool:
    """True when text has no letters, CJK characters, or digits (e.g. stray '、', '。', '...')."""
    return not bool(_MEANINGFUL_CHAR_RE.search((text or "").strip()))


def detect_utterance_language(text: str, fallback: str = "en") -> str:
    """Lightweight language detector ('zh' | 'en') with UI-language fallback."""
    s = (text or "").strip()
    if not s:
        return "zh" if (fallback or "").lower().startswith("zh") else "en"
    cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in s if ("a" <= ch.lower() <= "z"))
    if cjk >= 2 or (cjk >= 1 and latin == 0):
        return "zh"
    if latin >= 2 and cjk == 0:
        return "en"
    return "zh" if (fallback or "").lower().startswith("zh") else "en"


def parse_sideband_system_op(text: str) -> dict[str, str] | None:
    """Recognize focus-free OS audio/system primitives that can run immediately without waiting behind busy GUI tasks."""
    clean = (text or "").strip()
    if not clean or len(clean) > 42 or _SIDEBAND_COMPOUND_RE.search(clean):
        return None
    for _ in range(3):
        m = _SELF_CTRL_LEAD_RE.match(clean)
        if not m:
            break
        clean = clean[m.end():].strip()
    if not clean:
        return None
    if _SIDEBAND_VOL_GET_RE.fullmatch(clean):
        return {"act": "system_op", "op": "volume_get", "label": "读取当前系统音量"}
    if m := _SIDEBAND_VOL_SET_RE.fullmatch(clean):
        pct = max(0, min(100, int(m.group(1))))
        return {"act": "system_op", "op": "volume_set", "value": str(pct), "label": f"设置系统音量{pct}%"}
    if _SIDEBAND_VOL_DOWN_RE.fullmatch(clean):
        return {"act": "system_op", "op": "volume_down", "label": "调低系统音量"}
    if _SIDEBAND_VOL_UP_RE.fullmatch(clean):
        return {"act": "system_op", "op": "volume_up", "label": "调高系统音量"}
    if _SIDEBAND_VOL_MUTE_RE.fullmatch(clean):
        return {"act": "system_op", "op": "volume_mute", "label": "切换系统静音"}
    return None


def parse_self_control_intents(text: str) -> list[str]:
    """Parse one or more direct assistant self-control directives (e.g. '同时开启语音播报和持续模式')."""
    single = parse_self_control_intent(text)
    if single:
        return [single]
    clean = (text or "").strip()
    if not clean or len(clean) > 96 or _EXTERNAL_AUDIO_SCOPE_RE.search(clean):
        return []
    if re.search(r"同时(?:开启|打开)|都(?:开启|打开)|一起(?:开启|打开)|并(?:开启|打开)", clean):
        found: list[str] = []
        if re.search(r"[语声][音言](?:播报|回复|播放)|听语音", clean):
            found.append("tts_on")
        if re.search(r"持续模式|连续对话|持续对话", clean):
            found.append("continuous_on")
        if re.search(r"开麦|打开麦克风", clean):
            found.append("unmute_mic")
        if found:
            return found
    return []


def parse_self_control_intent(text: str) -> str:
    """Parse direct assistant self-control directives -> 'mute_mic' | 'unmute_mic' | 'tts_on' | 'tts_off' | 'sleep' | 'continuous_on' | 'continuous_off' | ''."""
    clean = (text or "").strip()
    if not clean or len(clean) > 48 or _EXTERNAL_AUDIO_SCOPE_RE.search(clean):
        return ""
    for _ in range(4):
        m = _SELF_CTRL_LEAD_RE.match(clean)
        if not m:
            break
        clean = clean[m.end():].strip()
    if not clean:
        return ""
    if _SELF_CONT_OFF_RE.fullmatch(clean):
        return "continuous_off"
    if _SELF_CONT_ON_RE.fullmatch(clean):
        return "continuous_on"
    if _SELF_TTS_OFF_RE.fullmatch(clean):
        return "tts_off"
    if _SELF_TTS_ON_RE.fullmatch(clean):
        return "tts_on"
    if _SELF_UNMUTE_MIC_RE.fullmatch(clean):
        return "unmute_mic"
    if _SELF_MUTE_MIC_RE.fullmatch(clean):
        return "mute_mic"
    if _SELF_SLEEP_RE.fullmatch(clean):
        return "sleep"
    return ""
