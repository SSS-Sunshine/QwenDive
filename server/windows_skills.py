"""Dynamic Windows Power-User Skill Playbooks for open-weight VLMs.

Injects compact (80-160 token), context-matched Windows expert operational guidance
into the dynamic per-step user prompt — keeping the static System Prompt untouched
so vLLM GPU Prefix Cache stays 100% hot while teaching an unmodified open-weight VLM
how Windows power users operate browsers, Explorer, IDEs, Settings, and visual-only apps.
"""
from __future__ import annotations

import re
from typing import Any

_BROWSER_RE = re.compile(r"\b(?:msedge|chrome|firefox|brave|opera|vivaldi|browser)\.exe\b|edge|chrome|firefox", re.I)
_FILE_DIALOG_RE = re.compile(r"另存为|save\s*as|打开文件|选择文件|导出|export\s+as|open\s+file|\|\s*(?:打开|保存|open|save)\s*$", re.I)
_TEXT_EDITOR_RE = re.compile(r"\b(?:notepad|wordpad|notepad\+\+|sublime_text)\.exe\b|记事本", re.I)
_EXPLORER_RE = re.compile(r"\bexplorer\.exe\b|文件资源管理器|此电脑|desktop", re.I)
_IDE_RE = re.compile(r"\b(?:code|cursor|antigravity|pycharm|idea64|devenv|windowsterminal|powershell|cmd)\.exe\b|visual studio|vscode", re.I)
_CHAT_IM_RE = re.compile(r"\b(?:qq|weixin|wechat|wechataappex|feishu|lark|dingtalk|telegram|discord)\.exe\b", re.I)
_OFFICE_RE = re.compile(r"\b(?:winword|excel|powerpnt|wps|et|wpp|onenote|notion|obsidian|visio)\.exe\b", re.I)
_MEDIA_PLAYER_RE = re.compile(
    r"\b(?:qqmusic|cloudmusic|spotify|kugou|kuwo|potplayer|vlc|foobar2000|music\.ui|wmplayer)\.exe\b|音乐|播放器",
    re.I,
)
_CANVAS_PAINT_RE = re.compile(
    r"\b(?:mspaint|paintdotnet|krita|gimp|photoshop|sai|clipstudiopaint|figma|excalidraw)\.exe\b|画图|画板|白板",
    re.I,
)
_SAVE_INTENT_RE = re.compile(r"保存|另存为|存到|存为|导出|save\s+as|save\s+to", re.I)
_SETTINGS_INTENT_RE = re.compile(
    r"设置|蓝牙|wi-?fi|无线网|网络|代理|音量|声音|亮度|显示|分辨率|存储|电源|壁纸|默认应用|开机启动|更新|剪贴板|复制|粘贴",
    re.I,
)
_WINDOW_INTENT_RE = re.compile(
    r"最大化|最小化|还原|关闭(?:窗口|这个|当前)(?!标签)|分屏|左半屏|右半屏|切回|切换窗口|返回桌面|显示桌面|全屏",
    re.I,
)


def _has_file_dialog_uia(uia: list[dict[str, Any]]) -> bool:
    names = " ".join(str(c.get("n") or "") for c in uia)
    has_fname = bool(re.search(r"文件名|file\s*name", names, re.I))
    has_save_open = bool(re.search(r"保存|打开|save|open", names, re.I))
    return has_fname and has_save_open


def classify_windows_domain(ctx: dict[str, Any] | None, user_text: str = "") -> list[str]:
    """Return ordered list of active Windows skill domains (at most 2) for the current turn."""
    ctx = ctx or {}
    fg = str(ctx.get("foreground_title") or "")
    uia = ctx.get("uia") or []
    ocr = ctx.get("ocr") or []
    domains: list[str] = []

    if ctx.get("uipi_blocked"):
        domains.append("uipi_elevated")

    if _FILE_DIALOG_RE.search(fg) or _has_file_dialog_uia(uia):
        domains.append("file_dialog")
    elif _TEXT_EDITOR_RE.search(fg):
        domains.append("text_editor")
    elif _BROWSER_RE.search(fg):
        domains.append("browser")
    elif _EXPLORER_RE.search(fg):
        domains.append("explorer")
    elif _IDE_RE.search(fg):
        domains.append("ide_terminal")
    elif _CHAT_IM_RE.search(fg):
        domains.append("chat_im")
    elif _OFFICE_RE.search(fg):
        domains.append("office_doc")
    elif _CANVAS_PAINT_RE.search(fg):
        domains.append("canvas_paint")
    elif _MEDIA_PLAYER_RE.search(fg):
        domains.append("media_player")
    elif not uia and (fg or ocr):
        domains.append("visual_only")

    if _SETTINGS_INTENT_RE.search(user_text) and "system_settings" not in domains:
        domains.append("system_settings")
    elif _WINDOW_INTENT_RE.search(user_text) and "window_mgmt" not in domains:
        domains.append("window_mgmt")

    return domains[:2]


_SKILL_PLAYBOOKS: dict[str, str] = {
    "uipi_elevated": (
        "[WIN_SKILL:UIPI] 当前前台窗口处于高完整性保护级别，Windows 会拦截普通输入；切勿重复无效点击，直接告知用户即可。"
    ),
    "file_dialog": (
        "[WIN_SKILL:FILE_DIALOG] 当前为标准系统文件对话框（另存为/打开）："
        "1) **优先使用 `UIA_CONTROLS` 里的 `target_id`** 点击左侧栏「桌面」(TreeItem)、「文件名(N):」(Input)与「保存(S)」(Btn)，严禁在 UIA 已可见时盲目改用 `click_text` OCR；"
        "2) 严禁在文件名框输入未展开的 `%USERPROFILE%` 或 `~`；请先点 UIA 左侧栏「桌面」再点「文件名(N):」并 `clear:true` 输入纯文件名（或 `press_enter:true` 提交）；"
        "3) 点保存或回车后系统会自动核验文件是否已真实落盘。"
    ),
    "text_editor": (
        "[WIN_SKILL:EDITOR] Windows 11 记事本会自动恢复上次关闭的旧标签页！"
        "若用户要求新建/写字并保存到指定新文件名："
        "1) 如果当前标题不是「无标题/Untitled」（已有旧文件名），**先按 `hotkey:[\"ctrl\",\"n\"]` 或点 UIA「添加新标签页」新建空白页**，绝不要往旧文件里写字后直接 `Ctrl+S` 覆盖旧文件；"
        "2) 触发保存对话框优先用 `hotkey:[\"ctrl\",\"shift\",\"s\"]`（或新建空白页后 `ctrl+s`），且保存快捷键后必须结束本批次、观察下帧确认弹窗已出现再填文件名！"
    ),
    "browser": (
        "[WIN_SKILL:BROWSER] 1) 优先使用语义原语 `browser_op`（goto/new_tab/close_tab/next_tab/prev_tab/switch_tab/back/refresh/find），"
        "少去瞄准浏览器顶部小图标；站内搜索可直接用当前页搜索框或直达搜索 URL，关闭当前页用 `browser_op(close_tab)`；"
        "2) **批量关闭多个标签页严禁在同一批连发多个固定坐标的点击**：关掉第 1 个标签后其余标签会动态左移重排，后续坐标必偏！请逐个观察关闭，或选中后用 `browser_op(close_tab)` / `Ctrl+W`；"
        "3) 若网页富文本/评论框普通 `type` 未输上，可点击输入框后用 `system_op(clipboard_paste, value=文本)` 稳定粘贴。"
    ),
    "explorer": (
        "[WIN_SKILL:EXPLORER] 打开已知路径优先用 `system_op(explorer_path, value=路径)`；"
        "在资源管理器内可用 `Alt+D` 聚焦地址栏、`F2` 重命名、`Ctrl+Shift+N` 新建文件夹、`Ctrl+C/V` 复制粘贴。"
    ),
    "ide_terminal": (
        "[WIN_SKILL:IDE] 编辑器/终端内优先用快捷键与语义原语：`Ctrl+P` 快速打开文件、`Ctrl+Shift+P` 命令面板、"
        "`Ctrl+F` 搜索、`Ctrl+S` 保存；长文本输入优先 `system_op(clipboard_paste, value=...)`。"
    ),
    "chat_im": (
        "[WIN_SKILL:CHAT_IM] 当前为桌面即时通讯软件："
        "1) **聊天文字输入区位于工具栏小图标（表情/截图/发文件）的下方空白区域**（通常在聊天窗口底部 12%~18% 处）！"
        "点击输入框时 y 坐标务必落到下方打字空白区，**切勿点偏到上方工具栏图标**（容易误弹出文件选择对话框）；"
        "2) 发送消息优先用 `type(..., press_enter:true)` 回车发送，少用易漏检的 `click_text(\"发送\")`；"
        "3) 搜索联系人时严格逐字核对同音字，只点击已有会话/联系人，除非明确要求否则绝不点击「加好友/群」。"
    ),
    "office_doc": (
        "[WIN_SKILL:OFFICE] 通用办公套件（表格/文档/演示文稿）操作准则："
        "1) **新建空白文档防卡模板页**：若关闭模板弹窗或单击「空白文档」一次后窗口仍停留在首页/新建页（标题仍是新建文档/首页），**严禁重复同样的单击空转**，立即改用 `hotkey:[\"ctrl\",\"n\"]` 或 `double_click` 空白文档卡片进入编辑区；"
        "2) **表格选区与公式**：选中多行/大范围单元格区域时，优先点左上角名称框或按 `hotkey:[\"ctrl\",\"g\"]`（定位）输入区域回车，切勿编造不存在的快捷键或把 `drag` 拖出屏幕边界；批量计算直接输入标准公式（如 `=AVERAGE(范围)` / `=SUM(范围)`）回车；"
        "3) **跨文档类型新建**：在表格/文档中按 `Ctrl+N` 只会新建**同类型**文件；若要新建其他类型文档（如在表格中新建演示文稿/文字文档），必须点顶部新建/首页菜单选择对应组件，或直接 `open_app` 启动对应应用；"
        "4) **多行或长文本写入（>=24字）**：点击文档正文编辑区后**务必优先使用 `system_op(clipboard_paste, value=正文内容)` 整段粘贴**（切勿用逐字 `type` 容易丢失或被输入法吞字）；任何 `hotkey` 都必须带明确的 `keys` 数组。"
    ),
    "canvas_paint": (
        "[WIN_SKILL:CANVAS_PAINT] 通用绘图/白板软件操作准则："
        "1) **工具只选一次**：选定画笔/铅笔工具后，后续步骤切勿每画一笔都重复去点工具栏图标，直接在画布区域连续合并 3~5 段 `drag` 笔画即可；"
        "2) **禁止 `mouse_hold` 配 `mouse_up`**：画连续线条只用 `drag(x,y,x2,y2)`，或严格配对 `mouse_down -> mouse_move_relative -> mouse_up`；"
        "3) 除非用户明确要求圈出标注，否则绝不要在画布上叠发 `annotate` 屏幕红圈。"
    ),
    "media_player": (
        "[WIN_SKILL:MEDIA] 通用桌面音视频播放器准则："
        "1) 切换歌曲/搜索前先确认播放器窗口已聚焦，搜索输入务必 `clear:true, press_enter:true`；点搜索框优先用播放器窗口内部的精确坐标，切勿用宽泛的 `click_text(\"搜索\")` 误点到 Windows 任务栏；"
        "2) **搜索回车只是打开结果列表，尚未播放！** 必须再点击/双击结果列表中的目标原版歌曲行（若用户未要求伴奏/翻唱/Live 优先选原版），绝不能在仅搜完或 `wait` 后就提前宣告 `done:true`；"
        "3) 必须以播放器底部/顶部「正在播放」曲名栏已切换为目标歌曲作为完成依据，切勿用 `annotate` 画圈充当播放完成。"
    ),
    "visual_only": (
        "[WIN_SKILL:VISUAL_UI] 当前窗口无 UIA 控件树（如游戏/卡牌/Canvas/Qt/Electron）："
        "1) **严格服从用户指定的操控方式**：若用户明确说「鼠标左键点击走/点地面」就用 `click`/`mouse_hold`，不要顽固连按 WASD；放数字技能直接用 `hotkey:[\"1\"]` 等按键，不要用 `click_text` 去找数字；"
        "2) 可见文字按钮用 `{\"act\":\"click_text\",\"text\":\"屏幕原字\"}` 时，text 只能填屏幕真实短字（如「开始游戏」），严禁填动作描述（如「点击开始游戏按钮」）；"
        "3) 若涉及**拖动出牌、滑动条、拖拽物品、翻页滑动**或单击无效，务必使用 `{\"act\":\"drag\",\"x\":起点x,\"y\":起点y,\"x2\":终点x,\"y2\":终点y,\"duration_ms\":380}`，动态场景可合并 2~4 个连贯动作！"
    ),
    "system_settings": (
        "[WIN_SKILL:SYSTEM] 调系统设置/蓝牙/Wi-Fi/显示/声音/存储/剪贴板/音量，优先直接用 `system_op` "
        "（settings/volume_up/volume_down/volume_mute/clipboard_copy/clipboard_paste/clipboard_read），比翻菜单更快更准。"
    ),
    "window_mgmt": (
        "[WIN_SKILL:WINDOW] 最大化/最小化/分屏/关闭窗口/返回桌面优先用 `window_op` "
        "（maximize/minimize/restore/close/close_all/snap_left/snap_right/switch_prev/show_desktop），不要去瞄准右上角小按钮。"
        "用户说「关闭所有窗口」时**直接调用 `window_op(op=\"close_all\")`**，严禁在桌面或空窗口循环发送 `Alt+F4`（会导致弹出 Windows 关机弹窗）！"
    ),
}


_MAC_PLAYBOOK = (
    "[MAC_SKILL] 用户的电脑是 macOS，不是 Windows。WINS 只列应用名，open_app/focus_window 用 Mac 应用名"
    "（Safari、Finder、Notes、Calculator、System Settings）。快捷键写 cmd/option/control/shift，没有 Win 键、开始菜单和 .exe。"
    "browser_op、click_text、system_op(settings/clipboard/volume) 可用；explorer_path 用 Mac 路径，在 Finder 中打开。"
    "window_op 可用 maximize/minimize/close/snap_left/snap_right。bg_subtask 只允许 sw_vers、uname -m、df -h、uptime。"
)


def build_windows_skill_hint(ctx: dict[str, Any] | None, user_text: str = "") -> str:
    """Return compact dynamic Windows expert skill hint string for the current step (or '')."""
    if (ctx or {}).get("platform") == "macOS":
        return _MAC_PLAYBOOK
    domains = classify_windows_domain(ctx, user_text)
    if not domains:
        return ""
    return " ".join(_SKILL_PLAYBOOKS[d] for d in domains if d in _SKILL_PLAYBOOKS)
