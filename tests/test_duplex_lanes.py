"""Unit tests for QwenDive Multi-Lane Full-Duplex Runtime (2..8 concurrent lanes)."""
import asyncio
import time
import unittest

from server.duplex_lanes import (
    DEFAULT_LANES,
    MAX_LANES,
    MIN_LANES,
    LaneManager,
    LaneSlot,
    SpeculativeResult,
    VllmBackendPool,
    clamp_max_lanes,
    classify_duplex_intent,
    extract_partial_json_string,
    parse_vllm_urls,
)


class BackendPoolAndParsingTests(unittest.TestCase):
    def test_clamp_max_lanes(self):
        self.assertEqual(clamp_max_lanes(None), DEFAULT_LANES)
        self.assertEqual(clamp_max_lanes(1), MIN_LANES)
        self.assertEqual(clamp_max_lanes(7), 7)
        self.assertEqual(clamp_max_lanes(99), MAX_LANES)
        self.assertEqual(clamp_max_lanes("5"), 5)

    def test_parse_vllm_urls_dedup_and_fallback(self):
        self.assertEqual(
            parse_vllm_urls("http://127.0.0.1:8145/v1/, http://127.0.0.1:8146/v1, http://127.0.0.1:8145/v1", "http://x/v1"),
            ["http://127.0.0.1:8145/v1", "http://127.0.0.1:8146/v1"],
        )
        self.assertEqual(parse_vllm_urls("", "http://127.0.0.1:8204/v1/"), ["http://127.0.0.1:8204/v1"])

    def test_vllm_backend_pool_least_inflight_balancing(self):
        urls = [f"http://127.0.0.1:{8200 + i}/v1" for i in range(4)]
        pool = VllmBackendPool(urls)
        acquired = [pool.acquire() for _ in range(7)]
        counts = pool.inflight_counts()
        self.assertEqual(sum(counts.values()), 7)
        self.assertLessEqual(max(counts.values()) - min(counts.values()), 1)

        # Releasing one slot on the first backend makes it the next least-loaded pick
        pool.release(urls[0])
        pool.release(urls[0])
        self.assertEqual(pool.acquire(), urls[0])

    def test_extract_partial_json_string_streaming(self):
        chunks = [
            '{"addressed": true, "explanation": "这是',
            '第一行\\n第二行 \\"引用\\" \\u4e2d',
            '文完整内容", "done": true}',
        ]
        buf = chunks[0]
        self.assertEqual(extract_partial_json_string(buf, "explanation"), "这是")
        buf += chunks[1]
        self.assertEqual(extract_partial_json_string(buf, "explanation"), '这是第一行\n第二行 "引用" 中')
        buf += chunks[2]
        self.assertEqual(extract_partial_json_string(buf, "explanation"), '这是第一行\n第二行 "引用" 中文完整内容')
        # Incomplete trailing escape does not crash
        self.assertEqual(extract_partial_json_string('{"speak": "hello\\u4e', "speak"), "hello")

    def test_classify_duplex_intent_routing(self):
        # Mid-flight abort beats everything when any lane is active
        self.assertEqual(classify_duplex_intent("停一下", actuator_busy=True), "abort")
        self.assertEqual(classify_duplex_intent("取消", actuator_busy=False, qa_busy_count=2), "abort")
        # Read-only questions always spawn parallel QA lanes even while actuator is busy
        self.assertEqual(classify_duplex_intent("右上角那个报错是什么？", actuator_busy=True), "parallel_qa")
        self.assertEqual(classify_duplex_intent("顺便看一下这个参数什么意思", actuator_busy=True, qa_busy_count=2), "parallel_qa")
        # Chained desktop actions queue behind busy actuator
        self.assertEqual(classify_duplex_intent("然后打开浏览器", actuator_busy=True), "queued_action")
        # Short non-QA mid-flight hints steer the busy actuator
        self.assertEqual(classify_duplex_intent("点左边那个", actuator_busy=True), "steering")
        # Idle desktop actions grab the actuator lane
        self.assertEqual(classify_duplex_intent("打开计算器", actuator_busy=False), "actuator")


class LaneManagerConcurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_true_parallel_execution_up_to_7_lanes(self):
        snapshots = []

        async def on_change(snap):
            snapshots.append(snap)

        mgr = LaneManager(max_lanes=7, on_change=on_change)
        all_entered = asyncio.Event()
        release_gate = asyncio.Event()
        entered = 0

        async def worker(lane: LaneSlot):
            nonlocal entered
            entered += 1
            if entered == 7:
                all_entered.set()
            await release_gate.wait()

        # Spawn 1 actuator + 6 simultaneous QA lanes (7 parallel lanes total!)
        a_slot = mgr.spawn_lane("actuator", "操作桌面", worker)
        self.assertIsNotNone(a_slot)
        # Second actuator while first is active must be rejected (mouse exclusivity)
        self.assertIsNone(mgr.spawn_lane("actuator", "抢鼠标", worker))

        qa_slots = [mgr.spawn_lane("qa", f"并发提问 #{i}", worker) for i in range(6)]
        self.assertTrue(all(s is not None for s in qa_slots))
        # 8th lane exceeds max_lanes=7
        self.assertIsNone(mgr.spawn_lane("qa", "超额提问", worker))

        # Wait until ALL 7 lanes are simultaneously inside worker()
        await asyncio.wait_for(all_entered.wait(), timeout=1.0)
        self.assertEqual(mgr.active_count, 7)
        self.assertEqual(len(mgr.active_lanes("actuator")), 1)
        self.assertEqual(len(mgr.active_lanes("qa")), 6)

        release_gate.set()
        await asyncio.gather(*(s.task for s in [a_slot, *qa_slots] if s and s.task))
        self.assertEqual(mgr.active_count, 0)
        self.assertTrue(any(s["active_count"] == 7 for s in snapshots))

    async def test_preempts_speculative_lane_when_pool_is_full(self):
        mgr = LaneManager(max_lanes=2)
        gate = asyncio.Event()

        async def hold(_lane: LaneSlot):
            await gate.wait()

        s1 = mgr.spawn_lane("actuator", "任务1", hold)
        s_spec = mgr.spawn_lane("speculative", "句中预判...", hold)
        self.assertIsNotNone(s1)
        self.assertIsNotNone(s_spec)
        self.assertEqual(mgr.active_count, 2)

        # Real QA lane should automatically preempt the speculative lane
        s_qa = mgr.spawn_lane("qa", "这个按钮是什么？", hold)
        self.assertIsNotNone(s_qa)
        await asyncio.sleep(0.01)
        self.assertTrue(s_spec.cancel_event.is_set())
        self.assertEqual(mgr.active_count, 2)

        gate.set()
        mgr.cancel_all()
        await asyncio.sleep(0.01)
        self.assertEqual(mgr.active_count, 0)

    async def test_speculative_cache_prefix_reuse_and_divergence(self):
        mgr = LaneManager(max_lanes=4)
        plan = {"addressed": True, "explanation": "测试讲解", "actions": [], "done": True}
        mgr.store_speculative(SpeculativeResult("右上角这个报错是", 1.0, plan, 180.0, "fast"))

        # Matching final utterance (>=80% prefix) reuses speculative plan in 0ms
        hit = mgr.consume_speculative("右上角这个报错是什么")
        self.assertIsNotNone(hit)
        self.assertEqual(hit.plan["explanation"], "测试讲解")
        # Consumed once
        self.assertIsNone(mgr.consume_speculative("右上角这个报错是什么"))

        # Divergent utterance is not wrongly reused
        mgr.store_speculative(SpeculativeResult("打开设置", 1.0, plan, 120.0, "fast"))
        self.assertIsNone(mgr.consume_speculative("帮我总结右边代码"))

        # Expired speculative result is ignored
        old = SpeculativeResult("总结右边代码", 1.0, plan, 120.0, "fast", created_at=time.perf_counter() - 10.0)
        mgr.store_speculative(old)
        self.assertIsNone(mgr.consume_speculative("总结右边代码"))
