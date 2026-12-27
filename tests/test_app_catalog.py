"""Local launches use registered targets, never the user's text as a command."""
import sys
import threading
import unittest
from unittest.mock import patch

from client.app_catalog import AppCatalog, AppEntry, LaunchResult, _registered_app
from client.launch_intent import parse_launch_goal, parse_open_request


class IntentTests(unittest.TestCase):
    def test_launch_grammar_is_independent_of_application_name(self):
        # Change the name independently of the sentence frame. Locality, politeness
        # and the sequencing of the command must never become part of the lookup key.
        for app in ("影剪", "Arc Studio", "时间管理器", "流光播放器", "文档搜索助手"):
            for frame in (
                "打开我电脑里的{}", "请帮我启动我的电脑上安装好的{}吧，谢谢",
                "麻烦你打开这台笔记本里面的{}这个软件", "你能不能帮我把{}打开一下？",
                "可以帮我在本机上打开{}吗？", "把本地已安装的这款{}启动",
                "打开一个叫做{}的应用", "请在我电脑上打开一下{}好吗？",
            ):
                with self.subTest(frame=frame, app=app):
                    self.assertEqual(parse_launch_goal(frame.format(app)), (app, ""))

    def test_time_connectors_separate_operations(self):
        for join in ("后", "之后", "之后先", "以后，", "然后再", "后，接着", "，再", "，接下来"):
            for target, task in (
                ("数学助手", "帮我算一下38加7"),
                ("Star Library", "搜索哪儿可以看极光"),
                ("绘图工具", "输入谢谢"),
            ):
                for frame in ("打开{target}{join}{task}", "帮我把电脑上的{target}打开{join}{task}"):
                    request = frame.format(target=target, join=join, task=task)
                    with self.subTest(request=request):
                        self.assertEqual(parse_launch_goal(request), (target, task))
                        self.assertFalse(parse_open_request(request))

    def test_preserve_literal_name_and_search_content(self):
        for request, expected in (
            ("打开我的电脑", ("我的电脑", "")),
            ("启动雨后晴空", ("雨后晴空", "")),
            ("打开“飞鸟搜索日记”然后搜索谢谢", ("飞鸟搜索日记", "搜索谢谢")),
            ("把《北极星》打开之后播放音乐", ("北极星", "播放音乐")),
            ("打开红叶助手搜电影", ("红叶助手", "搜电影")),
            ("打开文档编辑器，输入不要打开这个文件", ("文档编辑器", "输入不要打开这个文件")),
        ):
            self.assertEqual(parse_launch_goal(request), expected, request)

    def test_question_cancel_quotation_or_document_is_not_an_app(self):
        for text in (
            "启动失败怎么办", "打开蓝图之后会不会收费", "启动时有问题", "启动日历？",
            "可以打开日历吗？", "请问能不能打开这个应用", "把日历打开以后怎么操作",
            "打开白板，然后别打开了", "打开绘图板，取消", "别给我打开文档助手",
            "我只是说“打开工具”", "“打开星图”", "打开“打开日历”", "打开日历这句话是什么意思",
            "启动这个程序", "打开最近的一个文件", "打开我电脑里的第三个视频",
            "打开第一篇文章", "打开列表中的第12首歌", "打开下一封邮件", "打开最后一份附件",
            "打开桌面上的快捷方式", "打开文件的位置", "打开软件的设置", "打开这个附件",
            "打开网址 example.org", "打开官网首页", "打开在线版画板", "启动系统里的网页",
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_launch_goal(text), ("", ""))

    def test_plain_launch(self):
        for text, name in [
            ("千跃，帮我打开一下星图。", "星图"),
            ("请把电脑上的音乐播放器打开", "音乐播放器"),
            ("打开本机上安装的编辑工具", "编辑工具"),
            ("打开这个设计平台", "设计平台"),
            ("打开一下某某", "某某"),
            ("然后，帮我开一个文档助手", "文档助手"),
            ("打开个人设置", "个人设置"),
            ("please launch My Studio", "My Studio"),
        ]:
            self.assertEqual(parse_open_request(text), name)
            self.assertEqual(parse_launch_goal(text), (name, ""))

    def test_follow_up_needs_its_own_action_after_launch(self):
        for text, app, tail in [
            ("打开影音平台，然后搜索影片", "影音平台", "搜索影片"),
            ("打开编辑器并输入代码", "编辑器", "输入代码"),
            ("打开播放器播放音乐", "播放器", "播放音乐"),
            ("然后打开个这个应用名算一下762乘541", "应用名", "算一下762乘541"),
            ("打开一个数学工具 计算一下 42 加 7", "数学工具", "计算一下 42 加 7"),
            ("open Office Suite then type hello", "Office Suite", "type hello"),
        ]:
            self.assertEqual(parse_launch_goal(text), (app, tail))
            self.assertFalse(parse_open_request(text))

    def test_other_intents_are_not_shortcuts(self):
        for text in [
            "打开它", "打开第二个视频", "帮我打开网页", "打开应用官网", "不要打开日历",
            "打开第一个视频", "打开搜索结果的第一条", "打开当前页面", "打开这个网页",
            "打开选中的文件", "打开这个应用的首页", "打开浏览器去网上找教程", "open this page",
            "打开 https://example.org", "open example.design", "打开刚才那个文件",
            "打开一个文档", "打开日历失败怎么办", "搜一下行程", "打开下载程序",
            "打开cmd /c dir", "打开powershell -File foo", "打开test && echo hi",
            r"打开C:\Apps\Other.exe", "打开foo.lnk", "打开ms-settings:bluetooth",
        ]:
            self.assertEqual(parse_launch_goal(text), ("", ""), text)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.apps = AppCatalog()
        self.editor = AppEntry("星空 Studio", r"C:\Apps\Editor.exe")
        self.music = AppEntry("松林官方音乐平台", r"shell:AppsFolder\Example_abc!Music")
        with patch("client.app_catalog._read_apps", return_value=(self.editor, self.music)):
            self.apps._refresh()

    def test_only_local_argument_free_exe_or_matching_package(self):
        self.assertEqual(_registered_app(self.editor.name, "", "", self.editor.target, ""), self.editor)
        self.assertEqual(_registered_app(self.music.name, "Example_abc!Music", "Example_abc", "", ""), self.music)
        for target in [
            "https://example.org", r"\\server\share\run.exe", "tools.exe", r"C:\App\Setup.exe",
            r"C:\App\unins001.exe", r"C:\App\cmd.exe", r"C:\App\x.url", r"C:\App\go.bat",
        ]:
            self.assertIsNone(_registered_app("工具", "", "", target, ""))
        self.assertIsNone(_registered_app("工具", "", "", self.editor.target, "run"))
        self.assertIsNone(_registered_app("工具", "Other_abc!Music", "Example_abc", "", ""))
        self.assertIsNone(_registered_app("工具", "Other_abc!Music;cmd", "Other_abc", "", ""))

    @patch("os.startfile", create=True)
    @patch("subprocess.Popen")
    def test_normalized_unique_exact_match_only(self, spawn, start):
        result = self.apps.launch("星 空ＳＴＵＤＩＯ")
        self.assertEqual(result.status, "launched")
        self.assertEqual(result.name, self.editor.name)
        self.assertEqual(spawn.call_args.args[0], [self.editor.target])
        start.assert_not_called()
        self.assertEqual(self.apps.launch(self.music.name).status, "launched")
        start.assert_called_once_with(self.music.target)

    @patch("os.startfile", create=True)
    @patch("subprocess.Popen")
    def test_near_miss_duplicate_and_failure_are_not_launches(self, spawn, start):
        guess = self.apps.launch("松灵音乐平台")
        self.assertEqual(guess, LaunchResult("ambiguous", "松灵音乐平台", (self.music.name,)))
        self.assertIn(self.music.name, guess.message)
        self.assertEqual(self.apps.launch("陌生工具").status, "not_found")
        self.assertEqual(self.apps.launch("https://example.org").status, "blocked")
        self.apps._apps += (AppEntry(self.editor.name, r"C:\Other\Editor.exe"),)
        self.assertEqual(self.apps.launch(self.editor.name).status, "ambiguous")
        spawn.assert_not_called()
        start.assert_not_called()
        start.side_effect = OSError("broken shortcut")
        self.assertEqual(self.apps.launch(self.music.name).status, "failed")

    def test_cold_lookup_does_not_wait_or_run_a_delayed_launch(self):
        started, release = threading.Event(), threading.Event()
        catalog = AppCatalog()

        def read_apps():
            started.set()
            release.wait(timeout=2)
            return self.editor,

        with patch("client.app_catalog._read_apps", side_effect=read_apps) as read:
            try:
                catalog.prewarm()
                self.assertTrue(started.wait(timeout=1))
                self.assertEqual(catalog.launch(self.editor.name).status, "unavailable")
                read.assert_called_once()
            finally:
                release.set()


@unittest.skipUnless(sys.platform == "win32", "Windows shortcuts")
class ShortcutTests(unittest.TestCase):
    def test_local_miss_passes_to_gateway_and_web_shortcuts_work(self):
        from client import local_shortcuts as shortcuts

        with patch.object(shortcuts, "launch_local_app", return_value=LaunchResult("not_found", "星图")) as launch:
            sc = shortcuts.try_execute_local_shortcut("打开星图")
            self.assertFalse(sc.matched)
            self.assertFalse(shortcuts.try_execute_local_shortcut("打开星图", annotate_only=True).matched)
            self.assertFalse(shortcuts.try_execute_local_shortcut("打开星图并搜索长河").matched)
            self.assertFalse(shortcuts.try_execute_local_shortcut("搜索长河").matched)
            launch.assert_called_once_with("星图")

        with patch.object(shortcuts, "launch_known_app", return_value=True) as launch_web:
            for phrase in ("打开B站，搜索何子桥", "搜索何子桥，打开B站", "B站搜何子桥"):
                sc = shortcuts.try_execute_local_shortcut(phrase)
                self.assertTrue(sc.matched, phrase)
                self.assertIn("何子桥", sc.label)
            self.assertEqual(launch_web.call_count, 3)
            for call in launch_web.call_args_list:
                self.assertEqual(call.args[0], "https://search.bilibili.com/all?keyword=%E4%BD%95%E5%AD%90%E6%A1%A5")

    def test_local_app_cannot_launch_web_links_or_custom_protocols(self):
        from client.local_shortcuts import launch_known_app, launch_local_app

        with patch("os.startfile") as start, patch("subprocess.Popen") as spawn:
            for text in ["https://example.org", "ms-appinstaller:abc", r"C:\temp\app.exe", "工具 & calc"]:
                self.assertEqual(launch_local_app(text).status, "blocked")
            self.assertFalse(launch_known_app("ms-appinstaller:abc"))
            start.assert_not_called()
            spawn.assert_not_called()
