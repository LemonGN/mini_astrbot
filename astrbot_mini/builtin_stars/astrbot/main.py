"""AstrBot's built-in group message handlers and agent hooks."""

from collections.abc import AsyncGenerator
from sys import maxsize

from ...api.event import AstrMessageEvent, MessageChain, MessageEventResult, filter
from ...api.message_components import At, AtAll, Image, Plain
from ...api.provider import LLMResponse, ProviderRequest
from ...api.star import Context, Star
from ...core.platform.message_type import MessageType
from .group_chat_context import GroupChatContext


class Main(Star):
    """Observe incoming messages and participate in the normal agent lifecycle."""

    plugin_metadata = {"name": "astrbot", "desc": "空提及、群聊上下文与群消息记录"}

    def __init__(self, context: Context) -> None:
        """Keep pending group speech separate from durable platform history.

        Args:
            context: Services shared with the command plugin and the agent.
        """
        super().__init__(context)
        self.settings = context.provider_ltm_settings
        self.group_chat_context = GroupChatContext(
            self.settings["group_message_max_cnt"]
        )

    @filter.event_message_type(filter.EventMessageType.ALL, priority=maxsize - 1)
    async def handle_empty_mention(
        self, event: AstrMessageEvent
    ) -> AsyncGenerator[MessageEventResult, None]:
        """Handle a single mention addressed to the bot.

        Args:
            event: Original incoming message.

        Yields:
            A short prompt when the sender supplied no question.
        """
        event.record_stage("Main.handle_empty_mention")
        parts = event.get_messages()
        bot_id = event.get_self_id()
        if (
            len(parts) == 1
            and isinstance(parts[0], At)
            and not isinstance(parts[0], AtAll)
            and bot_id
            and str(parts[0].qq) == bot_id
        ):
            yield event.plain_result("想要问什么呢？")

    @filter.event_message_type(
        filter.EventMessageType.GROUP_MESSAGE, priority=maxsize - 2
    )
    async def persist_group_message(self, event: AstrMessageEvent) -> None:
        """Record incoming group messages, including messages that do not wake the bot.

        Args:
            event: Message admitted by the pipeline's policy checks.
        """
        event.record_stage("Main.persist_group_message")
        if (
            not self.settings["group_message_history_enable"]
            or event.get_message_type() is not MessageType.GROUP_MESSAGE
            or event.get_platform_name() == "webchat"
        ):
            return
        try:
            history = await self.context.message_history_manager.insert_message_chain(
                platform_id=event.get_platform_id(),
                user_id=event.unified_msg_origin,
                message_chain=MessageChain(list(event.get_messages())),
                role="user",
                sender_id=event.get_sender_id(),
                sender_name=event.get_sender_name(),
                max_messages=self.settings["group_message_history_max_cnt"],
            )
            if history:
                event.set_extra("_current_platform_message_history_id", history.id)
        except Exception:
            # Losing an optional archive write must not suppress the normal reply.
            self.logger.exception("Failed to store an incoming group message.")

    @filter.event_message_type(
        filter.EventMessageType.GROUP_MESSAGE, priority=maxsize - 2
    )
    async def on_message(self, event: AstrMessageEvent) -> None:
        """Collect group speech without treating command invocations as conversation.

        Args:
            event: Group event with parsed commands from WakingCheckStage.
        """
        event.record_stage("Main.on_message")
        if (
            self.settings["group_icl_enable"]
            and not event.get_extra("handlers_parsed_params")
            and any(isinstance(part, (Plain, Image)) for part in event.get_messages())
        ):
            await self.group_chat_context.handle_message(event)

    @filter.on_llm_response()
    async def persist_llm_response(
        self, event: AstrMessageEvent, response: LLMResponse
    ) -> None:
        """Store the final model answer before display decoration and platform delivery.

        Args:
            event: Group event that initiated the turn.
            response: Final model response from the runner.
        """
        if (
            not self.settings["group_message_history_enable"]
            or event.get_message_type() is not MessageType.GROUP_MESSAGE
            or event.get_platform_name() == "webchat"
            or not response.completion_text
        ):
            return
        await self.context.message_history_manager.insert_message_chain(
            platform_id=event.get_platform_id(),
            user_id=event.unified_msg_origin,
            message_chain=MessageChain().message(response.completion_text),
            role="bot",
            sender_id=event.get_self_id() or "bot",
            sender_name="bot",
            max_messages=self.settings["group_message_history_max_cnt"],
        )

    @filter.on_llm_request()
    async def decorate_llm_req(
        self, event: AstrMessageEvent, req: ProviderRequest
    ) -> None:
        """Attach pending group context before the agent builds its model messages.

        Args:
            event: Event that triggered this model request.
            req: Request shared by all request hooks.
        """
        if self.settings["group_icl_enable"]:
            await self.group_chat_context.on_req_llm(event, req)

    @filter.after_message_sent()
    async def after_message_sent(self, event: AstrMessageEvent) -> None:
        """Consume the reset flag only after the platform has sent its confirmation.

        Args:
            event: Event whose reply was just delivered.
        """
        if self.settings["group_icl_enable"] and event.get_extra(
            "_clean_group_context_session"
        ):
            await self.group_chat_context.remove_session(event)
