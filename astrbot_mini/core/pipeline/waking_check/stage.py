"""匹配处理器声明，并为每个处理器分别保存解析参数。"""

import logging

from ...platform.astr_message_event import AstrMessageEvent
from ...star.filter import CommandFilter, PermissionTypeFilter
from ...star.star_handler import EventType
from ..stage import Stage, register_stage

logger = logging.getLogger(__name__)


@register_stage
class WakingCheckStage(Stage[None]):
    """规范输入、分配权限角色，并选择消息处理器。"""

    async def process(self, event: AstrMessageEvent) -> None:
        """检查过滤条件，此阶段不执行插件方法。

        伪代码：
            修剪输入 → 空消息停止 → 标记管理员
            逐个筛选入站处理器 → 先匹配命令路径，再检查其他过滤条件与权限
                过滤或参数解析出错 → 保存错误给 ProcessStage → 返回
                命中 → 记录处理器和这一个处理器解析出的参数
            将命中列表和参数表交给后续阶段
            若输入恰好是指令组名 → 检查父组权限 → 保存子命令帮助

        Args:
            event: 输入事件，也用于向后续阶段交接各处理器的参数。
        """
        event.message_obj.message_str = event.message_str.strip()
        event.set_extra("activated_handlers", [])
        # 【第三次调整】按处理器分别保存解析参数，避免命令参数被传给无关监听器。
        event.set_extra("handlers_parsed_params", {})
        if not event.message_str:
            event.stop_event()
            return
        # 【第三次调整】根据服务端管理员配置分配角色，不接受消息正文自行声明权限。
        if event.get_sender_id() in self.ctx.config.admins_id:
            event.role = "admin"
        activated = []  # 记录通过的StarHandlerMetaData
        parsed = {}
        for metadata in (
            self.ctx.plugin_manager.star_handlers
        ):  # handlers是根据优先级排好序的， 对每一个handler
            if metadata.event_type is not EventType.AdapterMessageEvent:
                continue
            event.extras.pop("parsed_params", None)
            # 先匹配命令路径，再检查权限，不受装饰器书写
            # 顺序影响，避免无关的管理员命令拒绝所有普通消息。
            # 【第三次调整】先匹配命令及其他条件，再检查权限，不依赖装饰器书写顺序。
            conditions = sorted(  # 对HandlerFilter 们排序
                metadata.event_filters,
                key=lambda item: (
                    0
                    if isinstance(item, CommandFilter)
                    else 2
                    if isinstance(item, PermissionTypeFilter)
                    else 1
                ),
            )
            try:
                passed = bool(conditions)  # True
                for condition in conditions:
                    if not condition.filter(
                        event, self.ctx.config
                    ):  # 这是解析参数的时机
                        # 有一个没通过就不通过了
                        passed = False
                        if (
                            isinstance(condition, PermissionTypeFilter)
                            and condition.raise_error
                        ):
                            raise ValueError(  # 权限原因导致未通过要提示
                                "Permission denied: administrator required."
                            )
                        break
            except Exception as exc:
                # 由 ProcessStage 将错误交给常规的装饰和
                # 发送阶段，同时跳过插件调用和默认模型请求。
                logger.warning(
                    "[plugin] Filter %s failed: %s", metadata.handler_full_name, exc
                )
                # 【第三次调整】过滤或参数错误交给后续阶段统一回复，并阻止处理器和默认模型请求。
                event.set_extra("filter_error", str(exc))
                event.extras.pop("parsed_params", None)
                return
            if passed:  # 通过了
                activated.append(metadata)
                parsed[metadata.handler_full_name] = event.get_extra(
                    "parsed_params",
                    {},  # CommandFilter 的 filter会填写这个字段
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
                        event.set_extra(
                            "filter_error", "Subcommands: " + ", ".join(names)
                        )
                except Exception as exc:
                    event.set_extra("filter_error", str(exc))
                break
