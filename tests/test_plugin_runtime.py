"""通过 Mini 的实际消息流水线验证与 AstrBot 对应的插件声明。"""
# 【第三次调整】新增测试文件：覆盖参数、指令组、过滤器、配置、钩子和插件工具机制。

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.api import AstrBotConfig as PluginConfig
from astrbot_mini.api.event import AstrMessageEvent, filter
from astrbot_mini.api.message_components import At
from astrbot_mini.api.star import Context, Star
from astrbot_mini.core.agent.tool import current_event
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.conversation_mgr import ConversationManager
from astrbot_mini.core.core_lifecycle import AstrBotCoreLifecycle
from astrbot_mini.core.pipeline.context import PipelineContext
from astrbot_mini.core.pipeline.scheduler import PipelineScheduler
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.platform.message_type import MessageType
from astrbot_mini.core.provider.entities import LLMResponse, ToolCall
from astrbot_mini.core.provider.sources.mock_source import MockProvider
from astrbot_mini.core.star.star_handler import EventType, StarHandlerMetadata
from astrbot_mini.core.star.star_manager import PluginManager


class RecordingEvent(AstrMessageEvent):
    """不启动界面，直接在真正发送结果的位置收集回复。"""

    async def send(self, result):
        """记录一条已经发送的回复。

        Args:
            result: 经过装饰后的最终回复。
        """
        replies = self.get_extra("replies", [])
        replies.append(result.text)
        self.set_extra("replies", replies)


class PluginRuntimeTests(unittest.IsolatedAsyncioTestCase):
    """验证随项目提供的示例，以及插件作者使用的运行机制。"""

    async def asyncSetUp(self):
        """为每项测试加载实际插件示例和离线 Agent。"""
        self.conversations = ConversationManager()
        self.manager = PluginManager(Context(self.conversations))
        self.addAsyncCleanup(self.manager.terminate)
        await self.manager.reload()
        self.provider = MockProvider()
        self.config = AstrBotConfig(provider_name="mock", admins_id=[])
        self.scheduler = PipelineScheduler(PipelineContext(
            self.config, self.manager, self.conversations, self.provider,
        ))
        await self.scheduler.initialize()
        self.commands = next(p for p in self.manager.plugins if p.plugin_metadata.get("name") == "commands_lab")
        self.commands.config["greeting"] = "你好"

    async def execute(self, text, session="local", message_type=MessageType.FRIEND_MESSAGE):
        """让一条消息经过实际流水线的所有阶段。

        Args:
            text: 消息正文。
            session: 用于隔离会话历史的会话标识。
            message_type: 用于验证过滤条件的标准消息类别。

        Returns:
            处理结束的事件，其中包含收集到的回复。
        """
        message = AstrBotMessage(text, "learner", session, type=message_type)
        if message_type is MessageType.GROUP_MESSAGE:
            message.self_id = "bot"
            message.message.insert(0, At(message.self_id))
        event = RecordingEvent(message)
        await self.scheduler.execute(event)
        return event

    async def install(self, plugin_type):
        """将实际示例替换为独立的测试插件声明。

        Args:
            plugin_type: 替代内置插件、供管理器发现的测试类。
        """
        module = ModuleType("astrbot_mini.builtin_stars.builtin_commands.main")
        plugin_type.__module__ = module.__name__
        module.Plugin = plugin_type
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.dict(sys.modules, {module.__name__: module}),
                patch("astrbot_mini.core.star.star_manager.get_astrbot_data_path", return_value=Path(directory)),
            ):
                await self.manager.reload()

    async def test_alias_group_and_typed_default_arguments(self):
        """验证别名展开、整数参数转换和缺省参数注入。"""
        first = await self.execute("/实验 问候 小明 2")
        self.assertEqual(first.get_extra("replies"), ["[MiniAstrBot] 你好，小明！"] * 2)
        second = await self.execute("/lab greet 小红")
        self.assertEqual(second.get_extra("replies"), ["[MiniAstrBot] 你好，小红！"])
        self.assertEqual(self.conversations.get_history(first.unified_msg_origin), [])

    async def test_argument_errors_bypass_handlers_and_model(self):
        """在发起任何 Agent 请求前拒绝缺失或无效参数。"""
        with patch.object(self.provider, "text_chat") as run:
            for text in ("/lab greet", "/lab greet 小明 invalid"):
                event = await self.execute(text)
                self.assertEqual(len(event.get_extra("replies")), 1)
                self.assertTrue(event.is_stopped())
                self.assertIsNone(event.get_result())
            run.assert_not_called()

    async def test_greedy_text_and_complete_token_matching(self):
        """验证剩余文本收集，并排除只有名称前缀相同的错误匹配。"""
        event = await self.execute("/lab echo hello   plugin world")
        self.assertEqual(event.get_extra("replies"), ["[MiniAstrBot] hello plugin world"])
        unknown = await self.execute("/laboratory echo hello")
        self.assertIn("/laboratory echo hello", unknown.get_extra("replies")[0])

    async def test_group_body_lists_children_without_model(self):
        """验证根指令组和嵌套指令组只提供声明及子命令帮助。"""
        for text in ("/lab", "/实验 settings"):
            event = await self.execute(text)
            self.assertIn("Subcommands:", event.get_extra("replies")[0])
            self.assertEqual(self.conversations.get_history(event.unified_msg_origin), [])

    async def test_permission_is_independent_of_decorator_order(self):
        """仅拒绝已匹配且受保护的命令，不影响其他命令。"""
        with patch.object(self.commands.config, "save_config") as save:
            denied = await self.execute("/lab settings greeting Hi")
            self.assertIn("Permission denied", denied.get_extra("replies")[0])
            save.assert_not_called()
            self.config.admins_id = ["learner"]
            allowed = await self.execute("/实验 settings greeting Hi")
            self.assertTrue(allowed.is_admin())
            save.assert_called_once()
            self.assertEqual(self.commands.config["greeting"], "Hi")
            unrelated = await self.execute("/sid")
            self.assertIn("UMO:", unrelated.get_extra("replies")[0])

    async def test_filter_priority_extras_and_stop_propagation(self):
        """先执行标注再回复，并验证停止事件前回复已经送达。"""
        event = await self.execute("observe: something")
        self.assertEqual(event.get_extra("events_lab.sender"), "learner")
        self.assertEqual(len(event.get_extra("replies")), 1)
        self.assertTrue(event.is_stopped())
        self.assertEqual(self.conversations.get_history(event.unified_msg_origin), [])

    async def test_failed_message_type_and_custom_filters_allow_normal_chat(self):
        """验证不满足条件的监听器不会拦截群消息或缺少正文的消息。"""
        for text, category in (
            ("observe:", MessageType.FRIEND_MESSAGE),
            ("observe: group", MessageType.GROUP_MESSAGE),
        ):
            event = await self.execute(text, message_type=category)
            self.assertIsNone(event.get_extra("events_lab.sender"))
            self.assertIn("模拟模型", event.get_extra("replies")[0])

    async def test_observer_without_reply_does_not_swallow_chat(self):
        """监听器只做标注时，消息仍能继续进入 Agent。"""
        async def observe(event):
            """只写入事件标注，不生成回复。

            Args:
                event: 当前事件。
            """
            event.set_extra("observer", True)

        self.manager.star_handlers.append(StarHandlerMetadata(
            observe, [filter.RegexFilter("^ordinary$")], "observe",
        ))
        event = await self.execute("ordinary")
        self.assertTrue(event.get_extra("observer"))
        self.assertIn("模拟模型", event.get_extra("replies")[0])

    async def test_parsed_parameters_are_not_passed_to_other_listeners(self):
        """验证命令的关键字参数不会被错误传入另一个处理器。"""
        called = []

        async def observe(event):
            """即使类型化命令已匹配，该监听器也只接收 event。

            Args:
                event: 当前事件。
            """
            called.append(event)

        self.manager.star_handlers.append(StarHandlerMetadata(
            observe, [filter.RegexFilter("^/lab greet")], "observe",
        ))
        event = await self.execute("/lab greet 小明 2")
        self.assertEqual(called, [event])
        self.assertEqual(len(event.get_extra("replies")), 2)
        self.assertNotIn("parsed_params", event.get_extra())

    async def test_model_hooks_resume_generator_and_preserve_plain_history(self):
        """验证展示装饰不进入模型历史，并清理事件中的临时状态。"""
        event = await self.execute("/study 插件如何运行")
        replies = event.get_extra("replies")
        self.assertEqual(len(replies), 3)
        self.assertIn("[学习示例]", replies[1])
        self.assertIn("命令恢复执行", replies[2])
        history = self.conversations.get_history(event.unified_msg_origin)
        self.assertEqual(len(history), 2)
        self.assertNotIn("学习示例", history[-1]["content"])
        self.assertFalse(event.get_extra("llm_lab.active"))
        self.assertIsNone(event.get_extra("provider_request"))
        self.assertIsNone(current_event.get())

    async def test_request_hook_modifies_prompt_context_and_system_instruction(self):
        """验证请求修改在调用模型前生效，且临时系统指令不会保存到历史。"""
        async def modify(event, request):
            """替换模型请求的输入内容。

            Args:
                event: 当前事件。
                request: 可修改的模型请求对象。
            """
            request.prompt = "changed"
            request.contexts = [{"role": "user", "content": "earlier"}]
            request.system_prompt = "temporary instruction"

        self.manager.star_handlers.append(StarHandlerMetadata(
            modify, [], "modify", EventType.OnLLMRequestEvent,
        ))
        with patch.object(self.provider, "text_chat", wraps=self.provider.text_chat) as chat:
            event = await self.execute("normal prompt")
        sent = chat.call_args.args[0]
        self.assertEqual(
            sent[0].to_dict(), {"role": "system", "content": "temporary instruction"}
        )
        self.assertEqual(sent[-2].to_dict(), {"role": "user", "content": "changed"})
        history = self.conversations.get_history(event.unified_msg_origin)
        self.assertEqual(history[0]["content"], "earlier")
        self.assertNotIn("system", [item["role"] for item in history])

    async def test_request_hook_can_stop_before_provider_and_history(self):
        """在调用模型前停止传播，并清理遗留的请求状态。"""
        async def stop(event, request):
            """停止当前请求继续传播。

            Args:
                event: 需要停止传播的事件。
                request: 此处不使用的请求对象。
            """
            event.stop_event()

        self.manager.star_handlers.append(StarHandlerMetadata(stop, [], "stop", EventType.OnLLMRequestEvent))
        with patch.object(self.provider, "text_chat") as run:
            event = await self.execute("/study question")
            run.assert_not_called()
        self.assertEqual(len(event.get_extra("replies")), 1)
        self.assertEqual(self.conversations.get_history(event.unified_msg_origin), [])
        self.assertFalse(event.get_extra("llm_lab.active"))
        self.assertIsNone(event.get_extra("provider_request"))

    async def test_plugin_tool_schema_execution_and_protocol_history(self):
        """模型只看到带类型的工具参数，event 仅由本地框架注入。"""
        tool = next(t for t in self.manager.llm_tools if t.name == "greet_user")
        self.assertEqual(tool.parameters["properties"], {"name": {"type": "string"}})
        self.assertEqual(tool.parameters["required"], ["name"])
        greeting = "Hello, 小明! Session: terminal:FriendMessage:local"
        with patch.object(
            self.provider,
            "text_chat",
            side_effect=[
                LLMResponse(tool_calls=[ToolCall("greet_user", {"name": "小明"})]),
                LLMResponse(completion_text=greeting),
            ],
        ):
            event = await self.execute("/tool_demo 小明")
        self.assertIn("Hello, 小明!", event.get_extra("replies")[0])
        history = self.conversations.get_history(event.unified_msg_origin)
        self.assertEqual([m["role"] for m in history], ["user", "assistant", "tool", "assistant"])
        self.assertEqual(history[1]["tool_calls"][0]["id"], history[2]["tool_call_id"])
        self.assertEqual(history[2]["content"], greeting)

    async def test_plugin_tool_context_is_isolated_between_concurrent_sessions(self):
        """验证两个工具调用交错执行时不会注入错误的事件。"""
        tool = next(t for t in self.manager.llm_tools if t.name == "greet_user")
        original = tool.handler

        async def delayed(event, name):
            """返回工具结果前，先让其他消息任务获得执行机会。

            Args:
                event: 由框架注入的消息事件。
                name: 模型提供的工具参数。

            Returns:
                原工具为当前事件生成的回复。
            """
            await asyncio.sleep(0)
            self.assertIs(current_event.get(), event)
            return await original(event, name)

        tool.handler = delayed

        async def respond(messages, tools):
            """Return one structured tool request and echo its result.

            Args:
                messages: The conversation for the current task.
                tools: The tools offered to the model.

            Returns:
                A tool request or the final response.
            """
            if messages[-1].role == "tool":
                return LLMResponse(completion_text=messages[-1].content)
            self.assertIn(tool, tools)
            return LLMResponse(tool_calls=[ToolCall("greet_user", {"name": "learner"})])

        with patch.object(self.provider, "text_chat", side_effect=respond):
            first, second = await asyncio.gather(
                self.execute("/tool_demo A", session="first"),
                self.execute("/tool_demo B", session="second"),
            )
        self.assertIn("FriendMessage:first", first.get_extra("replies")[0])
        self.assertNotIn("FriendMessage:second", first.get_extra("replies")[0])
        self.assertIn("FriendMessage:second", second.get_extra("replies")[0])
        self.assertIsNone(current_event.get())

    async def test_delivery_hooks_only_run_after_successful_send(self):
        """平台发送失败时，不得触发成功发送钩子。"""
        sent = AsyncMock()
        self.manager.star_handlers.append(StarHandlerMetadata(sent, [], "sent", EventType.OnAfterMessageSentEvent))
        event = RecordingEvent(AstrBotMessage("/sid", "learner", "local"))
        event.send = AsyncMock(side_effect=RuntimeError("transport failed"))
        with self.assertRaisesRegex(RuntimeError, "transport failed"):
            await self.scheduler.execute(event)
        sent.assert_not_awaited()

    async def test_decoration_hook_can_stop_delivery(self):
        """验证结果装饰阶段调用 stop_event 能阻止后续发送。"""
        async def stop(event):
            """阻止发送当前等待中的回复。

            Args:
                event: 需要停止传播的事件。
            """
            event.stop_event()

        self.manager.star_handlers.append(StarHandlerMetadata(stop, [], "stop", EventType.OnDecoratingResultEvent))
        event = await self.execute("/sid")
        self.assertIsNone(event.get_extra("replies"))
        self.assertTrue(event.is_stopped())

    async def test_framework_loaded_hook_runs_after_scheduler_initialization(self):
        """生命周期装配完整后，只调用一次框架加载完成钩子。"""
        from data.plugins.llm_lab.main import LLMLab

        core = AstrBotCoreLifecycle()
        self.addAsyncCleanup(core.stop)
        calls = []

        @filter.on_astrbot_loaded()
        async def ready(plugin):
            """在实际触发加载完成钩子的位置检查组件装配状态。

            Args:
                plugin: 当前钩子绑定的插件实例。
            """
            self.assertTrue(core.scheduler.stages)
            calls.append(plugin)

        with patch.object(LLMLab, "ready", ready):
            await core.initialize(AstrBotConfig(provider_name="mock"))
            self.assertTrue(core.scheduler.stages)
            self.assertEqual(len(calls), 1)

    async def test_inherited_commands_convert_bool_and_float(self):
        """验证继承的处理器可被绑定，并正确解析字符串形式的类型注解。"""
        class BasePlugin(Star):
            """提供供子类继承的命令声明。"""

            @filter.command("typed", alias={"t"})
            async def typed(self, event, amount: "float", enabled: "bool" = False):
                """将完成类型转换的参数组合为回复。

                Args:
                    event: 当前事件。
                    amount: 解析后的浮点数参数。
                    enabled: 解析后的布尔标志，也可能来自参数默认值。

                Yields:
                    用于检查转换结果的参数文本。
                """
                yield event.plain_result(f"{amount}:{enabled}")

        class Plugin(BasePlugin):
            """继承父类声明，无需重新添加装饰器。"""

        await self.install(Plugin)
        for text, expected in (("/t -1.5 yes", "-1.5:True"), ("/typed 2", "2.0:False")):
            event = await self.execute(text)
            self.assertEqual(event.get_extra("replies"), [f"[MiniAstrBot] {expected}"])
        invalid = await self.execute("/typed 2 perhaps")
        self.assertIn("expected bool", invalid.get_extra("replies")[0])

    async def test_group_filters_are_inherited_by_subcommands(self):
        """验证父指令组的权限要求会传递给子命令。"""
        class Plugin(Star):
            """通过一个指令组过滤器保护全部子命令。"""

            @filter.permission_type(filter.PermissionType.ADMIN)
            @filter.command_group("secure", alias={"s"})
            def secure(self):
                """声明受权限保护的父指令组。"""

            @secure.command("run")
            async def run(self, event):
                """仅在父指令组的过滤条件通过后执行。

                Args:
                    event: 当前事件。

                Yields:
                    表示执行成功的回复。
                """
                yield event.plain_result("allowed")

        await self.install(Plugin)
        bare = await self.execute("/secure")
        self.assertIn("Permission denied", bare.get_extra("replies")[0])
        event = await self.execute("/s run")
        self.assertIn("Permission denied", event.get_extra("replies")[0])
        self.config.admins_id = ["learner"]
        event = await self.execute("/secure run")
        self.assertEqual(event.get_extra("replies"), ["[MiniAstrBot] allowed"])

    async def test_duplicate_aliases_clean_up_all_registries(self):
        """拒绝冲突别名，并清理加载中途产生的注册信息。"""
        class Plugin(Star):
            """声明一个与其他命令名称发生冲突的别名。"""

            @filter.command("first", alias={"shared"})
            async def first(self, event):
                """声明第一个命令。

                Args:
                    event: 此处不使用的事件。
                """

            @filter.command("shared")
            async def second(self, event):
                """声明名称冲突的另一个命令。

                Args:
                    event: 此处不使用的事件。
                """

        with self.assertRaisesRegex(RuntimeError, "Duplicate command"):
            await self.install(Plugin)
        self.assertEqual(self.manager.star_handlers, [])
        self.assertEqual(self.manager.plugins, [])
        self.assertEqual(self.manager.llm_tools, [])

    async def test_duplicate_tool_names_are_rejected(self):
        """验证模型工具名称唯一，避免分发歧义。"""
        class Plugin(Star):
            """尝试注册与内置 calculate 工具同名的工具。"""

            @filter.llm_tool("calculate")
            async def calculate(self, event, expression: str):
                """声明名称冲突的工具。

                Args:
                    event: 当前事件。
                    expression: 工具接收的参数。

                Returns:
                    测试中不应实际执行到的返回值。
                """
                return expression

        with self.assertRaisesRegex(RuntimeError, "Duplicate tool"):
            await self.install(Plugin)
        self.assertEqual(self.manager.llm_tools, [])


class PluginConfigurationTests(unittest.TestCase):
    """验证可变默认值互不共享，并正确保存嵌套配置。"""

    def test_fluent_text_appends_and_set_result_accepts_strings(self):
        """验证文本结果接口追加内容，而不是覆盖先前的文本。"""
        event = RecordingEvent(AstrBotMessage("hello", "learner", "local"))
        result = event.make_result().message("first").message("second")
        self.assertEqual(result.get_plain_text(), "first second")
        event.set_result("direct text")
        self.assertEqual(event.get_result().get_plain_text(), "direct text")

    def test_defaults_nested_overlay_and_save_config(self):
        """验证保存值正确覆盖默认值，且默认对象不共享、新增默认字段不丢失。"""
        schema = {"nested": {"type": "object", "items": {
            "values": {"type": "list", "default": [1]},
            "added": {"type": "int", "default": 42},
        }}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config" / "example.json"
            first = PluginConfig(schema, path)
            first["nested"]["values"].append(2)
            first.save_config()
            second = PluginConfig(schema, path)
            self.assertEqual(second["nested"], {"values": [1, 2], "added": 42})
            self.assertEqual(schema["nested"]["items"]["values"]["default"], [1])
            self.assertFalse(path.with_suffix(".json.tmp").exists())


if __name__ == "__main__":
    unittest.main()
