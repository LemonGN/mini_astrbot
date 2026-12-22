"""匹配处理器声明，并为每个处理器分别保存解析参数。"""

import logging

from ...message.components import At, AtAll, Plain, Reply
from ...platform.astr_message_event import AstrMessageEvent
from ...platform.message_type import MessageType
from ...star.filter import CommandFilter, PermissionTypeFilter
from ...star.star_handler import EventType
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class WakingCheckStage(Stage[None]):
    """规范输入、分配权限角色，并选择消息处理器。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """检查过滤条件，此阶段不执行插件方法。

        【第四次调整】补充唤醒和处理器匹配伪代码：
            修剪输入 → 空消息停止 → 标记管理员
            逐个筛选入站处理器 → 先匹配命令路径，再检查其他过滤条件与权限
                过滤或参数解析出错 → 直接发送错误并停止事件 → 返回
                命中 → 记录处理器和这一个处理器解析出的参数
            将命中列表和参数表交给后续阶段
            若输入恰好是指令组名 → 检查父组权限 → 发送子命令帮助

        Args:
            event: 输入事件，也用于向后续阶段交接各处理器的参数。
        """
        event.message_obj.message_str = event.message_str.strip()  # 裁剪
        event.set_extra("activated_handlers", [])
        # 【第三次调整】按处理器分别保存解析参数，避免命令参数被传给无关监听器。
        event.set_extra("handlers_parsed_params", {})
        # 【第四次调整】没有正文时仍查看消息段。图片和提及等结构化消息应交给插件判断。
        if not event.message_str and all(
            isinstance(part, Plain) for part in event.get_messages()
        ):
            event.stop_event()
            return
        # 【第三次调整】根据服务端管理员配置分配角色，不接受消息正文自行声明权限。
        if (
            event.get_sender_id() in self.ctx.config.admins_id
        ):  # 根据管理员配置，给AstrbotMessageEvent实例分配角色
            event.role = "admin"
        # 群聊监听器可以匹配尚未唤醒机器人的消息。
        bot_id = event.get_self_id()
        event.is_at_or_wake_command = (
            event.get_message_type() is not MessageType.GROUP_MESSAGE
            or event.message_str.startswith("/")
            or any(
                isinstance(part, AtAll)
                or (isinstance(part, At) and bot_id and str(part.qq) == bot_id)
                or (
                    isinstance(part, Reply) and bot_id and str(part.sender_id) == bot_id
                )
                for part in event.get_messages()
            )
        )
        activated = []  # 记录通过的StarHandlerMetaData
        parsed = {}

        for metadata in (  # 接下来会库库操作 extras 字段
            self.ctx.plugin_manager.star_handlers
        ):  # handlers是根据优先级排好序的， 对每一个handler
            # 只对 @AdapterMessageEvent 的handler才进行参数匹配
            if metadata.event_type is not EventType.AdapterMessageEvent:
                continue
            event.extras.pop("parsed_params", None)
            # 先匹配命令路径，再检查权限，不受装饰器书写
            # 顺序影响，避免无关的管理员命令拒绝所有普通消息。
            # 【第三次调整】先匹配命令及其他条件，再检查权限，不依赖装饰器书写顺序。
            conditions = sorted(  # 对HandlerFilter 们排序
                metadata.event_filters,
                # 如果先查权限，就可能为一个你根本没请求的命令报「需要管理员权限」
                key=lambda item: (
                    0
                    if isinstance(item, CommandFilter)
                    else 2
                    if isinstance(item, PermissionTypeFilter)
                    else 1
                ),
            )
            try:
                passed = bool(conditions)  # 初始化为 True
                for condition in conditions:  # 对当前handler的每个Filter实例都调用filter方法， 传入event进行匹配判断
                    if not condition.filter(  # Command Filter会解析参数，放到event上， 使用 event.get_extra("parsed_params") 可以拿到
                        event, self.ctx.config
                    ):
                        # 有一个没通过就不通过了
                        passed = False
                        # 如果是权限原因导致未通过，那么要提示
                        if (
                            isinstance(condition, PermissionTypeFilter)
                            and condition.raise_error
                        ):
                            raise ValueError(
                                "Permission denied: administrator required."
                            )
                        break
            except Exception as exc:
                logger.warning(
                    "[plugin] Filter %s failed: %s", metadata.handler_full_name, exc
                )
                event.extras.pop("parsed_params", None)
                await event.send(event.plain_result(str(exc)))
                event.stop_event()
                return
            if passed:  # 通过了
                activated.append(metadata)
                # 无参命令会写入空字典，普通监听器不会写入参数。
                if "parsed_params" in event.extras:
                    parsed[metadata.handler_full_name] = event.get_extra(
                        "parsed_params"
                    )
            event.extras.pop(
                "parsed_params", None
            )  # 解析的参数已经存好了， 清空这个字段， 解析下一个handler的
        event.set_extra(
            "activated_handlers", activated
        )  # 存储激活的StarHandlerMetaData
        event.set_extra(
            "handlers_parsed_params", parsed
        )  # 存储每个handler对应的解析好的参数
        # 指令组只声明结构，不执行用于说明结构的函数体。
        # 单独输入指令组名称时，列出已登记的子命令。
        text = " ".join(event.message_str.split())
        # 【第三次调整】新增直接输入组名时的子命令帮助，同时检查组及父组的过滤条件。
        for group in self.ctx.plugin_manager.command_groups:
            if any(text == "/" + path for path in group.get_complete_command_names()):
                conditions = []
                parent = group
                while parent is not None:
                    conditions.extend(parent.event_filters)
                    parent = parent.parent
                try:
                    for condition in conditions:
                        if not condition.filter(event, self.ctx.config):
                            if (
                                isinstance(condition, PermissionTypeFilter)
                                and condition.raise_error
                            ):
                                raise ValueError(
                                    "Permission denied: administrator required."
                                )
                            break
                    else:
                        names = [
                            "/" + name
                            for child in group.children
                            for name in child.get_complete_command_names()
                        ]
                        await event.send(
                            event.plain_result("Subcommands: " + ", ".join(names))
                        )
                        event.stop_event()
                except ValueError as exc:
                    await event.send(event.plain_result(str(exc)))
                    event.stop_event()
                break
