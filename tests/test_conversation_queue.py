"""Exercise the real gateway dispatcher with deterministic, gated lane workers."""
import asyncio
import os
import unittest
from collections import defaultdict
from unittest.mock import AsyncMock, patch


class ConversationQueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.dict(os.environ, {"NO_PROXY": "*", "no_proxy": "*"}):
            try:
                from server import gateway
            except ModuleNotFoundError as exc:
                if exc.name in {"av", "fastapi", "httpx", "numpy", "PIL"}:
                    self.skipTest("Install requirements-server.txt for gateway tests")
                raise

        self.ws = AsyncMock()
        with patch.object(gateway, "CPU_GATEWAY_ONLY", True), patch.object(gateway, "H264LiveDecoder"):
            self.session = gateway.NativeSkydiveSession(self.ws, None, None)
        self.session.lanes.set_max_lanes(2)
        self.started = asyncio.Queue()
        self.release = defaultdict(asyncio.Event)

        async def run_turn(turn_id, user_text, **kwargs):
            self.started.put_nowait(("action", user_text, kwargs.get("utt_id")))
            await self.release[user_text].wait()

        async def run_qa(lane, item, **kwargs):
            self.started.put_nowait((lane.role, item["text"], item["utt_id"]))
            await self.release[item["text"]].wait()

        self.session.run_turn = run_turn
        self.session._run_qa_lane = run_qa

    async def asyncTearDown(self):
        self.session.closed = True
        tasks = [lane.task for lane in self.session.lanes.active_lanes()]
        self.session.lanes.cancel_all()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def say(self, text):
        await self.session.dispatch_utterance(text, force_direct=True, utt_id=f"id-{text}")

    async def expect(self, role, text):
        started = await asyncio.wait_for(self.started.get(), timeout=2)
        self.assertEqual(started, (role, text, f"id-{text}"))

    async def finish(self, *texts):
        tasks = [lane.task for lane in self.session.lanes.active_lanes()]
        for text in texts:
            self.release[text].set()
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=2)
        self.assertFalse(self.session.turn_queue)
        self.assertFalse(self.session.qa_queue)
        self.assertEqual(self.session.lanes.active_count, 0)
        self.assertTrue(self.started.empty())

    async def test_action_after_qa_saturation_starts_as_soon_as_one_slot_frees(self):
        q1, q2, action = "解释一下这个符号", "这里有几行？", "打开备忘录"
        await self.say(q1)
        await self.expect("qa", q1)
        await self.say(q2)
        await self.expect("qa", q2)
        await self.say(action)
        self.assertEqual([item["text"] for item in self.session.turn_queue], [action])
        self.release[q2].set()
        await self.expect("action", action)
        self.assertEqual(self.session.lanes.active_count, 2)
        await self.finish(q1, action)

    async def test_queued_question_stays_read_only_even_if_actuator_finishes_first(self):
        action, q1, q2 = "打开记事本", "这个标记是什么？", "帮我想个标题"
        await self.say(action)
        await self.expect("action", action)
        await self.say(q1)
        await self.expect("qa", q1)
        await self.say(q2)
        self.assertEqual([item["text"] for item in self.session.qa_queue], [q2])
        self.release[action].set()
        await self.expect("qa", q2)
        self.assertFalse(self.session.lanes.has_active_role("actuator"))
        await self.finish(q1, q2)

    async def test_actions_stay_fifo_while_question_runs_in_parallel(self):
        first, second, third = "打开编辑器", "输入天气", "然后点击保存"
        question = "这里有什么区别？"
        await self.say(first)
        self.assertFalse(any(c.args[0]["type"] == "queued" for c in self.ws.send_json.await_args_list))
        await self.expect("action", first)
        await self.say(second)
        await self.say(question)
        await self.expect("qa", question)
        await self.say(third)
        self.assertEqual([item["text"] for item in self.session.turn_queue], [second, third])
        self.release[first].set()
        await self.expect("action", second)
        self.release[second].set()
        await self.expect("action", third)
        self.assertEqual(len(self.session.lanes.active_lanes("qa")), 1)
        await self.finish(third, question)

    async def test_stop_cancels_both_lanes_and_drops_both_pending_queues(self):
        action, question = "打开日历", "这里是什么意思？"
        await self.say(action)
        await self.expect("action", action)
        await self.say(question)
        await self.expect("qa", question)
        await self.say("新建日程")
        await self.say("下周有几天？")
        self.assertTrue(self.session.turn_queue)
        self.assertTrue(self.session.qa_queue)
        tasks = [lane.task for lane in self.session.lanes.active_lanes()]
        await self.say("停一下")
        await asyncio.wait_for(asyncio.gather(*tasks, return_exceptions=True), timeout=2)
        self.assertTrue(any(call.args[0]["type"] == "barge_in" for call in self.ws.send_json.await_args_list))
        self.assertFalse(self.session.turn_queue)
        self.assertFalse(self.session.qa_queue)
        self.assertEqual(self.session.lanes.active_count, 0)
        self.assertTrue(self.started.empty())
        # Fresh speech still works and no cancelled content is replayed.
        await self.say("打开时钟")
        await self.expect("action", "打开时钟")
        await self.finish("打开时钟")
