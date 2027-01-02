"""Console transcript classification. No window, microphone or network needed."""
import unittest


class EdgeTranscriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from client import qwendive_app
        except ImportError as exc:
            raise unittest.SkipTest(f"Missing client dependencies: {exc}")
        cls.classify = staticmethod(lambda body: qwendive_app._CodexTranscriptView._classify(None, body))

    def test_audio_event_list_does_not_leak_into_the_transcript(self):
        # Same shape as the log line written in _finalize_local_utterance: `aed=` is a list.
        for aed_tags in ([], ["BGM"], ["BGM", "Laughter"]):
            line = f"[端侧 12ms | 声纹:owner(0.91) | aed={aed_tags}] 打开计算器"
            self.assertEqual(self.classify(line), ("user", "打开计算器"), aed_tags)

    def test_brackets_spoken_by_the_user_are_kept(self):
        line = "[端侧 12ms | 声纹:owner(0.91) | aed=[]] 输入 [草稿] 两个字"
        self.assertEqual(self.classify(line), ("user", "输入 [草稿] 两个字"))


if __name__ == "__main__":
    unittest.main()
