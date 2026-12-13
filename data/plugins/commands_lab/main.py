"""学习命令参数注入，以及字典形式的插件配置。"""
# 【第三次调整】新增示例：参数、别名、指令组、权限和配置；同目录的元数据与 JSON 配置结构一并新增。

from astrbot_mini.api import AstrBotConfig
from astrbot_mini.api.event import AstrMessageEvent, filter
from astrbot_mini.api.star import Context, Star
from astrbot_mini.core.star.filter import GreedyStr


class CommandsLab(Star):
    """通过 metadata.yaml 声明插件信息，替代旧式 register 类装饰器。"""

    def __init__(self, context: Context, config: AstrBotConfig):
        """接收根据 _conf_schema.json 构建的插件配置。

        Args:
            context: 所有插件共享的框架服务。
            config: 默认值与 data/config 中已保存值合并后的配置。
        """
        super().__init__(context, config)

    @filter.command_group("lab", alias={"实验"})
    def lab(self):
        """声明指令组；收到消息时不会执行该函数体。"""

    @lab.command("greet", alias={"问候"})
    async def greet(self, event: AstrMessageEvent, name: str, count: int = 1):
        """按指定次数问候用户；框架会在调用前转换 count 的类型。

        Args:
            event: 当前消息事件。
            name: 通过空白字符分隔的单个名字。
            count: 单独回复的次数，取值范围为 1 到 3。

        Yields:
            每次问候对应一条独立回复。
        """
        if not 1 <= count <= 3:
            yield event.plain_result("count 必须在 1 到 3 之间。")
            return
        for _ in range(count):
            yield event.plain_result(f"{self.config['greeting']}，{name}！")

    @lab.command("echo")
    async def echo(self, event: AstrMessageEvent, text: GreedyStr):
        """接收剩余全部词语，无需手动拆分命令正文。

        Args:
            event: 当前消息事件。
            text: 用空格连接的剩余全部词语。

        Yields:
            收集到的剩余文本。
        """
        yield event.make_result().message(text or "请在 echo 后输入文字。")

    @lab.group("settings")
    def settings(self):
        """声明嵌套的子指令组。"""

    @filter.permission_type(filter.PermissionType.ADMIN)
    @settings.command("greeting")
    async def set_greeting(self, event: AstrMessageEvent, text: GreedyStr):
        """通过仅限管理员使用的命令保存新问候语。

        Args:
            event: 当前消息事件。
            text: 用于替换原值的新问候语。

        Yields:
            保存成功的提示，或缺少文本时的用法说明。
        """
        if not text:
            yield event.plain_result("请输入新的问候语。")
            return
        self.config["greeting"] = text  # config是在reload阶段给插件添加上的
        self.config.save_config()
        yield event.plain_result("问候语已保存，重启后仍然生效。")
