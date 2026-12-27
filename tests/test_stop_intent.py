"""Pure transcript tests. No microphone, model or Windows imports."""
import unittest

from client.stop_intent import is_stop_intent


class StopIntentTests(unittest.TestCase):
    def test_direct_chinese_commands(self):
        for text in (
            "不要继续了", "你别再操作了", "先别动", "你别再点了", "暂停", "停", "等一下",
            "停一下", "停下来", "立刻停", "别动", "别点", "先停", "停止", "取消", "我操",
            "算了", "停下", "停止修改", "请你先不要再继续操作了！", "别点这个",
            "千跃，你先停一下。", "小云，取消当前操作。", "助手请立刻停止执行！",
            "不要执行", "不对，别动鼠标！", "太傻了别动", "你太笨了！停一下",
            "你 别 再 点 了", "停停停", "急停", "先暂停一下吧", "别再继续了",
            "现在就停止所有任务", "先别再打字了", "停一下，我来操作。",
            "不要继续下去了", "千万不要再点了", "算了吧。", "不要继续，为什么又点错了？",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_stop_intent(text))

    def test_direct_english_commands(self):
        for text in (
            "stop", "PAUSE", "Wait", "Cancel!", "halt.", "abort", "STOP NOW!",
            "Please stop typing", "Hey QwenDive, please cancel the operation.",
            "Stop what you're doing", "Hold on!", "Wait a second", "Don’t continue",
            "Do not click", "stop stop stop", "Can you stop, please?", "Cancel that",
            "Don't keep clicking", "Stop doing that right now", "Don't do that!",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_stop_intent(text))

    def test_early_interrupts_require_a_clear_utterance(self):
        for text in ("不要继续了", "你别再操作了", "先别动", "你别再点了", "停一下",
                     "立刻停", "等一下", "Stop now", "Please stop typing", "do not continue"):
            with self.subTest(text=text):
                self.assertTrue(is_stop_intent(text, partial=True))
        for text in ("停", "暂停", "停止", "取消", "请取消", "帮我暂停", "请停止",
                     "千跃，取消", "stop", "please cancel", "pause", "wait", "abort"):
            with self.subTest(text=text):
                self.assertFalse(is_stop_intent(text, partial=True))
                self.assertTrue(is_stop_intent(text))

    def test_literal_content_is_not_a_stop_at_any_asr_prefix(self):
        for text in (
            "搜索停车场", "打开停车助手", "搜索如何取消订阅", "输入“停止”",
            "程序为什么停止了", "在搜索框里输入暂停", "帮我搜索，停止服务是什么意思？",
            "把下面的字打出来：取消。", "输入你先别动", "告诉我停一下什么意思",
            "你帮我打开停表", "请暂停音乐", "取消订阅", "停止播放", "“暂停”",
            'type "stop"', "open stopwatch", "search how to cancel", "pause the video",
            "cancel the subscription", "why did the app stop", "Please type: stop now",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_stop_intent(text))
                self.assertFalse(any(is_stop_intent(text[:i], partial=True)
                                     for i in range(1, len(text) + 1)))

    def test_negating_a_stop_or_mentioning_it_is_not_an_interrupt(self):
        for text in (
            "不要停", "你别停下来", "不要取消", "千万别暂停", "不用暂停，接着来",
            "并不是让你停", "别停止操作", "不要停止修改", "取消按钮在哪",
            "暂停，什么意思？", "停止是啥意思", "停车", "停止服务", "输入：停",
            "don't stop", "Please do not cancel.", "don't pause, keep going", "nonstop",
            "Stop sign", "cancel my subscription", "there is a stop button", "", "…",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_stop_intent(text))
                self.assertFalse(is_stop_intent(text, partial=True))
