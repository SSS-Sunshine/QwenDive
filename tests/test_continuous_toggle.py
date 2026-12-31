import importlib
import unittest
from unittest.mock import AsyncMock, patch


class ContinuousToggleTests(unittest.IsolatedAsyncioTestCase):
    async def test_triggers_are_generic_and_exit_is_not_trigger(self) -> None:
        gw = importlib.import_module("server.gateway")
        for s in ("一直帮我运营下去", "持续运营这个游戏", "自动管理", "挂机托管", "你自己开一把玩一下"):
            self.assertTrue(gw.is_continuous_goal(s), s)
        for s in ("帮我打开记事本", "打开浏览器写一篇文章", "帮我搜一下自行车", "我自己看看就好"):
            self.assertFalse(gw.is_continuous_goal(s), s)
        for s in ("停一下", "stop", "关闭持续模式", "turn off continuous mode"):
            self.assertTrue(gw.is_continuous_exit(s), s)
        for s in ("帮我打开记事本", "好了，一直帮我玩下去", "click Done"):
            self.assertFalse(gw.is_continuous_exit(s), s)

    async def test_sticky_mode_keeps_loop_until_done_or_off(self) -> None:
        gw = importlib.import_module("server.gateway")
        sess = gw.NativeSkydiveSession(AsyncMock(), None, None)
        sess.turn_id = 1
        sess.continuous_mode = True
        n = {"c": 0}

        async def _frame(**kw):
            return "f", {"foreground_title": "notepad.exe", "uia": []}

        async def _plan(**kw):
            n["c"] += 1
            self.assertTrue(kw["addressee_ctx"]["continuous_mode"])
            self.assertEqual(kw["addressee_ctx"]["max_steps"], 0)
            if n["c"] == 5:
                sess.continuous_mode = False
            return (
                {
                    "addressed": True,
                    "done": False,
                    "sensitive": False,
                    "actions": [{"act": "click", "x": 100 + n["c"], "y": 100}],
                },
                3.0,
                "plan",
            )

        sess.request_fresh_frame = _frame
        sess.execute_batch_on_client = AsyncMock(
            return_value={"ok": True, "win_ctx": {"foreground_title": "notepad.exe", "uia": []}}
        )
        sess.speak = AsyncMock()
        with patch.object(gw, "_plan_skydive_windows_batch", side_effect=_plan):
            # A normal sentence still runs unlimited because the toggle is on.
            await sess.run_turn(1, "继续帮我整理这个任务", force_addressed=True)
        # Off toggle stops the loop after the current step.
        self.assertEqual(n["c"], 5)

    async def test_toggle_off_ends_loop(self) -> None:
        gw = importlib.import_module("server.gateway")
        sess = gw.NativeSkydiveSession(AsyncMock(), None, None)
        sess.turn_id = 1
        sess.continuous_mode = True
        n = {"c": 0}

        async def _frame(**kw):
            return "f", {"foreground_title": "notepad.exe", "uia": []}

        async def _plan(**kw):
            n["c"] += 1
            if n["c"] == 3:
                sess.continuous_mode = False
            return (
                {
                    "addressed": True,
                    "done": False,
                    "sensitive": False,
                    "actions": [{"act": "click", "x": 100 + n["c"], "y": 100}],
                },
                3.0,
                "plan",
            )

        sess.request_fresh_frame = _frame
        sess.execute_batch_on_client = AsyncMock(
            return_value={"ok": True, "win_ctx": {"foreground_title": "notepad.exe", "uia": []}}
        )
        sess.speak = AsyncMock()
        with patch.object(gw, "_plan_skydive_windows_batch", side_effect=_plan):
            await sess.run_turn(1, "继续帮我整理这个任务", force_addressed=True)
        self.assertEqual(n["c"], 3)
        sess.speak.assert_awaited_with(1, "持续模式已关闭。")


if __name__ == "__main__":
    unittest.main()
