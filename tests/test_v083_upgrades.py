"""Regression tests for v0.8.3 class-level architectural upgrades.

Covers (strictly general class-level behavior, zero app-specific overfitting):
  1. Compound complaint/directive & polite-request routing (`qa_lane` vs `action`/`correction`)
     + third-person `qa_lane` meta-monologue detector + assistant sleep detection.
  2. General desktop window matching boundary & distinct-product/sub-host hygiene
     (`score_window_candidate`, `move_to_primary`, `quit` safety against critical OS procs).
  3. `hover` action primitive binding & post-hover re-observe barrier.
  4. Cross-language `launch_intent` hygiene (English phrasal `open up`, English folder/file nouns,
     pure numeric rejection) + bilingual `local_step` replies.
  5. Financial / wallet / money / payment secondary confirmation gate (`contains_financial_action`,
     benign popup dismissal exemption, bilingual `voice_decision`).
  6. Full UI + Voice + Gateway language sync (`detect_utterance_language`, Gateway `config.language`
     syncing `ui_lang` & `voice_key`, `ACTION_TYPES` containing `hover`, version `0.8.3` / `5.8.3`).
"""
from __future__ import annotations

import pytest

from client.launch_intent import parse_launch_goal, parse_open_request
from client.version import APP_VERSION
from client.win_os_interface import WINDOW_OPS, _terminate_user_process, score_window_candidate
from server.approval import (
    contains_financial_action,
    contains_sensitive_command,
    voice_decision,
)
from server.desktop_policy import bind_actions, local_step
from server.duplex_lanes import classify_duplex_intent
from server.gateway import ACTION_TYPES, NativeSkydiveSession, _is_meta_monologue, app
from server.utterance import (
    detect_utterance_language,
    is_replacement_directive,
    parse_request,
    parse_self_control_intent,
)


# ---- Pillar 1: Speech-Act Routing & QA Meta-Monologue Hygiene ----

@pytest.mark.parametrize(
    "utterance",
    [
        "能帮我打开北京大学官网吗？",
        "可以帮我把那个文件关掉吗？",
        "嗯，你是不是做错了，我让你搜索不求人。",
        "哎，我要你搜索程序员鱼皮那个up主，你怎么干嘛呢？",
        "这没找到啊，我让你在北京大学官网找一下，你看看能不能找到。",
        "怎么是变成这样的？帮我调整一下。",
        "再调整一下，你看看在哪里可以调整。",
        "你自动帮我看广告，刷金币，明白了吗？",
        "问一下他今晚吃什么？",
        "找到那个什么招聘公告。",
    ],
)
def test_actionable_directives_never_routed_to_readonly_qa_lane(utterance: str):
    req = parse_request(utterance)
    assert req.kind in ("action", "correction", "search", "literal"), f"got {req} for {utterance!r}"
    intent_idle = classify_duplex_intent(utterance, actuator_busy=False)
    assert intent_idle != "parallel_qa", f"idle {utterance!r} routed to parallel_qa!"


@pytest.mark.parametrize(
    "pure_question",
    [
        "这网站是什么问题吗？",
        "呃，是官网的服务器故障吗？",
        "当前使用的是什么模型？",
        "为什么刚才失败了？",
        "What is on my screen right now?",
    ],
)
def test_pure_questions_still_route_to_parallel_qa(pure_question: str):
    assert parse_request(pure_question).kind == "question"
    assert classify_duplex_intent(pure_question, actuator_busy=False) == "parallel_qa"


def test_replacement_directive_catches_mistake_plus_correction():
    assert is_replacement_directive("嗯，你是不是做错了，我让你搜索不求人。") is True
    assert is_replacement_directive("这没找到啊，我让你在北京大学官网找一下。") is True
    assert is_replacement_directive("怎么是变成这样的？帮我调整一下。") is True


def test_self_control_sleep_matches_addressed_exit_without_hijacking_app_exit():
    assert parse_self_control_intent("哦，你退出。") == "sleep"
    assert parse_self_control_intent("你退出退出。") == "sleep"
    assert parse_self_control_intent("啊，你退吧你退出吧") == "sleep"
    assert parse_self_control_intent("放到后台就行了，你退出操作") == "sleep"
    # Bare or target-scoped exits MUST NOT put QwenDive to sleep!
    assert parse_self_control_intent("退出") == ""
    assert parse_self_control_intent("再退出") == ""
    assert parse_self_control_intent("退出这个网页") == ""
    assert parse_self_control_intent("退出微信") == ""


def test_meta_monologue_detector():
    assert _is_meta_monologue("用户询问是否看到其操作，直接确认即可。") is True
    assert _is_meta_monologue("用户请求打开官网，当前无活跃的主控执行通道，需由本通道或后续指令执行。") is True
    assert _is_meta_monologue("用户想查看喜欢列表，直接回答该状态即可。") is True
    assert _is_meta_monologue("The user is asking about the status.") is True
    # Normal first-person replies MUST pass cleanly
    assert _is_meta_monologue("看到了，画质已经调到超清。") is False
    assert _is_meta_monologue("I can see your browser is open on the homepage.") is False


# ---- Pillar 2: General Window Matching Boundary & Sub-Host Hygiene ----

def test_window_candidate_rejects_prefix_collision_and_distinct_product_category():
    # Short ASCII query 'QQ' must NOT match 'QQMusic.exe | QQ音乐' or 'QQBrowser.exe'
    assert score_window_candidate("QQ", ("qq",), "QQMusic.exe", "QQ音乐 - 晴天") is None
    assert score_window_candidate("QQ", ("qq",), "QQBrowser.exe", "QQ浏览器") is None
    # Exact process 'QQ.exe' MUST score high
    s_qq = score_window_candidate("QQ", ("qq",), "QQ.exe", "QQ")
    assert s_qq is not None and s_qq >= 10
    # Explicit query 'QQ音乐' MUST still match 'QQMusic.exe | QQ音乐'
    s_music = score_window_candidate("QQ音乐", ("qq音乐", "qqmusic"), "QQMusic.exe", "QQ音乐")
    assert s_music is not None and s_music >= 8


def test_window_candidate_rejects_embedded_browser_subhost_for_main_app():
    # Query '微信' / 'Weixin' must prefer main Weixin.exe and reject embedded WeChatAppEx.exe | 微信浏览器
    assert score_window_candidate("微信", ("微信", "wechat", "weixin"), "WeChatAppEx.exe", "微信浏览器") is None
    s_main = score_window_candidate("微信", ("微信", "wechat", "weixin"), "Weixin.exe", "微信")
    assert s_main is not None and s_main >= 10


def test_window_ops_and_system_process_termination_guard():
    assert "move_to_primary" in WINDOW_OPS
    assert "quit" in WINDOW_OPS
    ok, msg = _terminate_user_process(999999, "explorer.exe")
    assert ok is False and "拒绝" in msg
    ok_self, _ = _terminate_user_process(999999, "QwenDive.exe")
    assert ok_self is False


# ---- Pillar 3: Hover Primitive & Re-Observe Barrier ----

def test_hover_action_in_schema_and_breaks_batch_for_reobserve():
    assert "hover" in ACTION_TYPES
    bound = bind_actions(
        [
            {"act": "hover", "x": 500, "y": 880, "label": "悬停显示播放器控制栏"},
            {"act": "click", "x": 850, "y": 930, "label": "盲点未知位置"},
        ],
        {"screen_w": 1920, "screen_h": 1080, "uia": []},
        scoped=False,
    )
    assert len(bound) == 1
    assert bound[0]["act"] == "hover"
    assert bound[0]["x"] == 500 and bound[0]["y"] == 880


# ---- Pillar 4: Cross-Language launch_intent Hygiene & Localized local_step ----

@pytest.mark.parametrize(
    "utterance",
    [
        "Open books folder.",
        "Open Aldrich folder.",
        "Open up book folder.",
        "Open up Adler folder.",
        "打开2040",
        "Open the second tab",
    ],
)
def test_non_app_folders_and_pure_numbers_not_hijacked_by_launch_intent(utterance: str):
    assert parse_launch_goal(utterance) == ("", "")
    assert parse_open_request(utterance) == ""


def test_english_phrasal_open_up_strips_up_for_real_apps():
    assert parse_open_request("Open up Notepad") == "Notepad"
    assert parse_open_request("open up Microsoft Edge") == "Microsoft Edge"


def test_local_step_respects_language():
    plan_en = local_step("open notepad", {}, launched=False, scoped=False, lang="en")
    assert plan_en is not None
    assert plan_en["speak"] == "Opening notepad."
    plan_zh = local_step("打开记事本", {}, launched=False, scoped=False, lang="zh")
    assert plan_zh is not None
    assert plan_zh["speak"] == "已请求打开记事本。"


# ---- Pillar 5 / 8: Financial / Wallet Secondary Confirmation Gate ----

@pytest.mark.parametrize(
    "actions,user_text,win_ctx",
    [
        ([{"act": "click", "x": 500, "y": 800, "label": "确认支付 ¥99"}], "帮我付一下钱", {}),
        ([{"act": "click", "x": 500, "y": 800, "label": "Pay Now"}], "checkout my cart", {}),
        ([{"act": "open_app", "app": "Wallet", "label": "打开钱包"}], "打开我的钱包", {}),
        ([{"act": "click", "x": 500, "y": 500, "label": "立即充值"}], "充值100元", {}),
        ([{"act": "click", "x": 500, "y": 600, "label": "提交"}], "帮我转账500", {"foreground_title": "手机银行转账"}),
    ],
)
def test_financial_and_wallet_actions_trigger_secondary_confirmation(actions, user_text, win_ctx):
    hit, cat = contains_financial_action(actions, user_text=user_text, win_ctx=win_ctx)
    assert hit is True and cat == "financial"
    assert contains_sensitive_command(actions, user_text=user_text, win_ctx=win_ctx) is True


@pytest.mark.parametrize(
    "actions,user_text,win_ctx",
    [
        ([{"act": "click", "x": 614, "y": 358, "label": "关闭充值弹窗"}], "把充值弹窗关掉", {}),
        ([{"act": "click", "x": 400, "y": 400, "label": "Close payment popup"}], "dismiss billing popup", {}),
        ([{"act": "scroll", "x": 500, "y": 500, "dy": -400, "label": "向下滚动查看账单"}], "看看钱包余额", {"foreground_title": "钱包"}),
        ([{"act": "click", "x": 200, "y": 300, "label": "点击搜索框"}], "搜索天气", {"foreground_title": "Chrome"}),
    ],
)
def test_benign_dismissals_and_normal_actions_bypass_financial_gate(actions, user_text, win_ctx):
    hit, _ = contains_financial_action(actions, user_text=user_text, win_ctx=win_ctx)
    assert hit is False


def test_bilingual_voice_decision():
    assert voice_decision("confirm") is True
    assert voice_decision("Proceed") is True
    assert voice_decision("确认继续") is True
    assert voice_decision("确认支付") is True
    assert voice_decision("cancel") is False
    assert voice_decision("拒绝") is False
    assert voice_decision("取消") is False


# ---- Pillar 7: Full Language Sync & Version Metadata ----

def test_language_detection_and_version_bump():
    assert detect_utterance_language("Open Google Maps please", fallback="zh") == "en"
    assert detect_utterance_language("帮我打开地图", fallback="en") == "zh"
    assert detect_utterance_language("123", fallback="en") == "en"
    assert detect_utterance_language("123", fallback="zh") == "zh"
    assert tuple(int(x) for x in APP_VERSION.split(".")[:3]) >= (0, 8, 3)
    assert tuple(int(x) for x in app.version.split(".")[:3]) >= (5, 8, 3)


def test_session_defaults_to_english_with_english_voice_key():
    sess = NativeSkydiveSession(ws=None, asr=None, tts=None)  # type: ignore[arg-type]
    assert sess.ui_lang == "en"
    assert sess.voice_key == "aria"
