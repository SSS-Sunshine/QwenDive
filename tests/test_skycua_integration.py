"""Regression & integration tests for SkyCUA-27B dual-speed backend in QwenDive Gateway."""
from __future__ import annotations

import asyncio
import base64
import io
import json
from typing import Any

import httpx
import pytest
from PIL import Image

from server import gateway as gw
from server.llm_backend import is_skycua_model, parse_model_registry
from server.skycua_backend import (
    SkyCuaEpisodeState,
    call_skycua_act,
    check_skycua_health,
    inspect_frame_b64,
    normalize_skycua_key,
    should_use_skycua_for_step,
    translate_skycua_response_to_plan,
)


def _sample_jpeg_b64(w: int = 320, h: int = 180) -> str:
    img = Image.new("RGB", (w, h), (30, 40, 50))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_skycua_model_detection_and_registry() -> None:
    assert is_skycua_model("SkyCUA-27B")
    assert is_skycua_model("sky-cua-9b")
    assert is_skycua_model("sky_cua_27b")
    assert not is_skycua_model("Muse-Glimmer-1.5-30B-FP8")
    assert not is_skycua_model("Qwen4-35B-A3B-FP8")

    ordered, mapping = parse_model_registry(
        "Muse-Glimmer-1.5-30B-FP8=http://127.0.0.1:8148/v1;Qwen4-35B-A3B-FP8=http://127.0.0.1:8145/v1;SkyCUA-27B=http://127.0.0.1:8160",
        "Muse-Glimmer-1.5-30B-FP8",
        ["http://127.0.0.1:8148/v1"],
    )
    assert ordered == ["Muse-Glimmer-1.5-30B-FP8", "Qwen4-35B-A3B-FP8", "SkyCUA-27B"]
    assert mapping["SkyCUA-27B"] == ["http://127.0.0.1:8160"]


def test_inspect_frame_b64_jpeg_and_png() -> None:
    b64 = _sample_jpeg_b64(640, 360)
    obs = inspect_frame_b64(b64)
    assert obs["width"] == 640
    assert obs["height"] == 360
    assert obs["encoding"] == "jpeg"
    assert obs["data"] == b64


def test_key_normalization() -> None:
    assert normalize_skycua_key("Return") == "enter"
    assert normalize_skycua_key("Control_L") == "ctrl"
    assert normalize_skycua_key("Escape") == "esc"
    assert normalize_skycua_key("Page_Down") == "pagedown"
    assert normalize_skycua_key("Super_L") == "win"
    assert normalize_skycua_key("BackSpace") == "backspace"


def test_translate_all_desktop_actions() -> None:
    cases = [
        ({"kind": "click", "point": [0.5, 0.25]}, [{"act": "click", "x": 500, "y": 250}]),
        ({"kind": "double_click", "point": [0.1, 0.9]}, [{"act": "double_click", "x": 100, "y": 900}]),
        ({"kind": "right_click", "point": [0.3, 0.4]}, [{"act": "right_click", "x": 300, "y": 400}]),
        ({"kind": "triple_click", "point": [0.2, 0.2]}, [{"act": "double_click", "x": 200, "y": 200}, {"act": "click", "x": 200, "y": 200}]),
        ({"kind": "hover", "point": [0.6, 0.8]}, [{"act": "hover", "x": 600, "y": 800}]),
        ({"kind": "long_press", "point": [0.4, 0.5], "duration_ms": 700}, [
            {"act": "hover", "x": 400, "y": 500},
            {"act": "mouse_hold", "button": "left", "duration_ms": 700},
        ]),
        ({"kind": "drag", "point": [0.1, 0.2], "end_point": [0.8, 0.7]}, [{"act": "drag", "x": 100, "y": 200, "x2": 800, "y2": 700}]),
        ({"kind": "scroll", "point": [0.5, 0.5], "direction": "down", "amount": 4}, [{"act": "scroll", "x": 500, "y": 500, "dy": -480}]),
        ({"kind": "scroll", "point": [0.5, 0.5], "direction": "up", "amount": 3}, [{"act": "scroll", "x": 500, "y": 500, "dy": 360}]),
        ({"kind": "type", "point": [0.5, 0.2], "text": "hello", "clear": True, "enter": True}, [
            {"act": "type", "x": 500, "y": 200, "text": "hello", "clear": True, "press_enter": True, "click_first": True}
        ]),
        ({"kind": "type", "text": "world", "clear": False, "enter": False}, [
            {"act": "type", "text": "world", "clear": False, "press_enter": False, "click_first": False}
        ]),
        ({"kind": "key", "key": "Return"}, [{"act": "hotkey", "keys": ["enter"]}]),
        ({"kind": "hotkey", "keys": ["Control_L", "c"]}, [{"act": "hotkey", "keys": ["ctrl", "c"]}]),
        ({"kind": "open_app", "app": "WeChat"}, [{"act": "open_app", "app": "WeChat"}]),
        ({"kind": "navigate_back"}, [{"act": "browser_op", "op": "back"}]),
        ({"kind": "navigate_home"}, [{"act": "window_op", "op": "show_desktop"}]),
        ({"kind": "wait", "duration_ms": 500}, [{"act": "wait", "ms": 500}]),
    ]
    for raw_act, expected_list in cases:
        resp = {"status": "ok", "route": {"accepted": "fast", "entropy": 0.05}, "plan": {"terminal": None, "actions": [raw_act]}}
        plan, route = translate_skycua_response_to_plan(resp, is_android=False, reply_lang="zh")
        assert route == "fast"
        assert plan["addressed"] is True
        assert plan["done"] is False
        assert len(plan["actions"]) == len(expected_list)
        for got, exp in zip(plan["actions"], expected_list):
            for k, v in exp.items():
                assert got[k] == v, f"Mismatch for {raw_act}: {got} vs {exp}"


def test_translate_android_specific_actions() -> None:
    resp = {
        "status": "ok",
        "route": {"accepted": "native"},
        "plan": {
            "terminal": None,
            "actions": [
                {"kind": "long_press", "point": [0.5, 0.5]},
                {"kind": "navigate_back"},
                {"kind": "navigate_home"},
            ],
        },
    }
    plan, route = translate_skycua_response_to_plan(resp, is_android=True, reply_lang="en")
    assert route == "native"
    assert [a["act"] for a in plan["actions"]] == ["long_press", "phone_op", "phone_op"]
    assert plan["actions"][1]["op"] == "back"
    assert plan["actions"][2]["op"] == "home"


def test_translate_terminal_done_and_fail() -> None:
    p_done, _ = translate_skycua_response_to_plan(
        {"status": "ok", "route": {"accepted": "fast"}, "plan": {"terminal": "done", "actions": [{"kind": "done"}]}},
        reply_lang="en",
    )
    assert p_done["done"] is True
    assert p_done["actions"] == []
    assert p_done["speak"] == "Done."

    p_fail, _ = translate_skycua_response_to_plan(
        {"status": "ok", "route": {"accepted": "native"}, "plan": {"terminal": "fail", "actions": [{"kind": "fail"}]}},
        reply_lang="zh",
    )
    assert p_fail["done"] is True
    assert p_fail["actions"] == []
    assert "无法完成" in p_fail["speak"]


def test_episode_state_history_and_9_frame_cap() -> None:
    ep = SkyCuaEpisodeState()
    b64 = _sample_jpeg_b64()
    obs = inspect_frame_b64(b64)
    for i in range(12):
        req = ep.build_request(task="play game", observation=obs, domain="desktop", mode="skycua_dual", stall_detected=(i == 5))
        assert req["step"] == i
        assert len(req["history"]) == i
        assert len(req["history_frames"]) == min(9, i)
        assert len(req["history_frames"]) <= len(req["history"])
        assert req["routing"]["stall_detected"] is (i == 5)
        fake_resp = {
            "status": "ok",
            "route": {"accepted": "fast"},
            "plan": {"coordinate_protocol": "normalized_0_1", "terminal": None, "actions": [{"kind": "click", "point": [0.5, 0.5]}]},
        }
        ep.set_pending(obs, fake_resp)
        ep.record_execution("ok")


def test_should_use_skycua_for_step_routing_policy() -> None:
    b64 = _sample_jpeg_b64()
    assert should_use_skycua_for_step("点击保存按钮", b64, step=1, force_addressed=True)
    assert should_use_skycua_for_step("帮我玩一把小游戏", b64, step=1, force_addressed=True)
    assert should_use_skycua_for_step("Click Save Changes", b64, step=2, force_addressed=True)
    # Non-GUI turns delegate cleanly to chat VLM
    assert not should_use_skycua_for_step("你好", b64, step=1, force_addressed=True)
    assert not should_use_skycua_for_step("这是什么界面，讲解一下", b64, step=1, force_addressed=True)
    assert not should_use_skycua_for_step("帮我把右上角按钮圈出来", b64, step=1, force_addressed=True)
    assert not should_use_skycua_for_step("切换模型", b64, step=1, force_addressed=True)
    assert not should_use_skycua_for_step("帮我点击保存", b64, qa_lane_mode=True)
    assert not should_use_skycua_for_step("帮我点击保存", b64, annotate_only=True)
    assert not should_use_skycua_for_step("帮我点击保存", "")
    # Ambient unaddressed non-owner voice gates on chat VLM first
    assert not should_use_skycua_for_step("帮我点一下", b64, step=1, force_addressed=False, voiceprint_zone="guest")


def test_call_skycua_act_and_health_mock_transport() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/readyz":
            return httpx.Response(200, json={"ready": True, "backend": "vllm_unified"})
        if request.url.path == "/v1/cua/act":
            body = json.loads(request.content.decode())
            seen.append(body)
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "route": {"accepted": "fast", "entropy": 0.02},
                    "plan": {
                        "coordinate_protocol": "normalized_0_1",
                        "terminal": None,
                        "actions": [{"kind": "click", "point": [0.489, 0.514]}],
                    },
                },
            )
        return httpx.Response(404)

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            assert await check_skycua_health(client, "http://127.0.0.1:8160") is True
            ep = SkyCuaEpisodeState()
            plan, ms, track = await call_skycua_act(
                client,
                "http://127.0.0.1:8160",
                frame_b64=_sample_jpeg_b64(320, 180),
                task="Click Save Changes",
                is_android=False,
                reply_lang="en",
                episode=ep,
            )
            assert plan is not None
            assert track == "skycua_fast"
            assert ms >= 0.0
            assert plan["actions"][0]["act"] == "click"
            assert plan["actions"][0]["x"] == 489
            assert plan["actions"][0]["y"] == 514
            assert seen[0]["domain"] == "desktop"
            assert seen[0]["mode"] == "skycua_dual"

    asyncio.run(_run())


def test_gateway_chat_model_pool_delegates_skycua(monkeypatch: pytest.MonkeyPatch) -> None:
    pool_sky = gw.VllmBackendPool(["http://127.0.0.1:8160"])
    monkeypatch.setitem(gw._model_pools, "SkyCUA-27B", pool_sky)
    m_raw, p_raw = gw._resolve_model_pool("skycua")
    assert m_raw == "SkyCUA-27B"
    assert p_raw is pool_sky
    m_chat, p_chat = gw._resolve_chat_model_pool("SkyCUA-27B")
    assert not is_skycua_model(m_chat)
    assert m_chat == gw.SYSTEM2_MODEL
    assert p_chat is gw._vllm_pool
