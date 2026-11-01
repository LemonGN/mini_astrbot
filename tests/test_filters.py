"""Verify command matching and the lifecycle of bound handler metadata."""

import sys
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from astrbot_mini.api.event import AstrMessageEvent, filter
from astrbot_mini.api.star import Context, Star
from astrbot_mini.core.config import AstrBotConfig
from astrbot_mini.core.conversation_mgr import ConversationManager
from astrbot_mini.core.platform.astrbot_message import AstrBotMessage
from astrbot_mini.core.star.star_manager import PluginManager


class CommandMatchingTests(unittest.TestCase):
    """Match declared command tokens while preserving handler input text."""

    def test_arguments_are_preserved_and_prefix_collisions_are_rejected(self) -> None:
        """Accept trailing text without treating similarly named commands as matches."""
        config = AstrBotConfig(provider_name="mock")
        condition = filter.CommandFilter("hello")
        for text, expected in [
            ("/hello", True),
            (" /hello extra text ", True),
            ("/hello\tworld", True),
            ("/helloworld", False),
            ("hello", False),
            ("", False),
        ]:
            with self.subTest(text=text):
                event = AstrMessageEvent(AstrBotMessage(text, "learner", "local"))
                self.assertEqual(condition.filter(event, config), expected)
                self.assertEqual(event.message_str, text)

    def test_decoration_does_not_execute_or_wrap_the_handler(self) -> None:
        """Leave function identity intact until PluginManager binds an instance."""
        calls = []

        async def original(event: AstrMessageEvent) -> None:
            """Record an explicit handler call.

            Args:
                event: Event passed only when a caller executes this handler.
            """
            calls.append(event)

        decorated = filter.command("hello")(original)
        self.assertIs(decorated, original)
        self.assertEqual(calls, [])
        self.assertIsInstance(decorated.event_filters[0], filter.HandlerFilter)


class HandlerRegistryTests(unittest.IsolatedAsyncioTestCase):
    """Keep metadata synchronized with plugin resources across reload and errors."""

    async def test_reload_replaces_bound_handlers_and_preserves_shared_commands(
        self,
    ) -> None:
        """Replace plugin instances without accumulating registrations or stale lists."""
        from data.plugins.helloworld.main import MyPlugin

        manager = PluginManager(Context(ConversationManager()))
        shared_commands = manager.context.commands
        with (
            patch.object(MyPlugin, "initialize", new_callable=AsyncMock) as initialize,
            patch.object(MyPlugin, "terminate", new_callable=AsyncMock) as terminate,
        ):
            try:
                await manager.reload()
                original_handler = manager.handlers["helloworld"]
                original_names = [
                    item.handler_full_name for item in manager.star_handlers
                ]
                await manager.reload()
                self.assertEqual(
                    [item.handler_full_name for item in manager.star_handlers],
                    original_names,
                )
                current_handler = manager.handlers["helloworld"]
                self.assertIsNot(current_handler.__self__, original_handler.__self__)
                metadata = next(
                    item
                    for item in manager.star_handlers
                    if item.handler == current_handler
                )
                self.assertEqual(metadata.handler_name, "helloworld")
                self.assertTrue(metadata.event_filters)
                self.assertIs(manager.context.commands, shared_commands)
                self.assertIn("helloworld", shared_commands)
                self.assertEqual(initialize.await_count, 2)
                self.assertEqual(terminate.await_count, 1)
            finally:
                await manager.terminate()
            await manager.terminate()
            self.assertEqual(terminate.await_count, 2)
            self.assertEqual(manager.star_handlers, [])
            self.assertEqual(shared_commands, [])

    async def test_duplicate_command_cleans_up_partially_loaded_plugin(self) -> None:
        """Reject an ambiguous command and close its resources before propagating."""
        closed = []

        class DuplicatePlugin(Star):
            """Declare two competing command handlers."""

            @filter.command("duplicate")
            async def first(self, event: AstrMessageEvent) -> None:
                """Declare the first command.

                Args:
                    event: Unused message; discovery must not execute handlers.
                """

            @filter.command("duplicate")
            async def second(self, event: AstrMessageEvent) -> None:
                """Declare a conflicting command.

                Args:
                    event: Unused message; discovery must not execute handlers.
                """

            async def terminate(self) -> None:
                """Record cleanup after registration fails."""
                closed.append(self)

        module = ModuleType("astrbot_mini.builtin_stars.builtin_commands.main")
        DuplicatePlugin.__module__ = module.__name__
        module.DuplicatePlugin = DuplicatePlugin
        manager = PluginManager(Context(ConversationManager()))
        with patch(
            "astrbot_mini.core.star.star_manager.import_module", return_value=module
        ):
            with self.assertRaisesRegex(RuntimeError, "Duplicate command"):
                await manager.reload()
        self.assertEqual(len(closed), 1)
        self.assertEqual(manager.plugins, [])
        self.assertEqual(manager.handlers, {})
        self.assertEqual(manager.star_handlers, [])
        self.assertEqual(manager.context.commands, [])

    async def test_generator_response_hook_is_rejected_during_loading(self) -> None:
        """Require response hooks to be coroutines instead of reply generators."""
        class InvalidHookPlugin(Star):
            """Declare an invalid model response hook."""

            @filter.on_llm_response()
            async def response(self, event, response):
                """Incorrectly yield a reply from a response hook.

                Args:
                    event: Current message event.
                    response: Final model response.

                Yields:
                    A reply that response hooks are not allowed to yield.
                """
                yield event.plain_result("invalid")

        module = ModuleType("astrbot_mini.builtin_stars.builtin_commands.main")
        InvalidHookPlugin.__module__ = module.__name__
        module.InvalidHookPlugin = InvalidHookPlugin
        manager = PluginManager(Context(ConversationManager()))
        with patch(
            "astrbot_mini.core.star.star_manager.import_module", return_value=module
        ):
            with self.assertRaisesRegex(TypeError, "must be coroutines"):
                await manager.reload()
        self.assertEqual(manager.plugins, [])
        self.assertEqual(manager.star_handlers, [])


if __name__ == "__main__":
    unittest.main()
