"""【第四次调整】用有序消息链表示待发送的回复。

原有纯文本接口继续通过 Plain 读取和写入。插件也可以直接提供包含提及、图片等消息段的回复 
"""

from dataclasses import dataclass, field
from typing import TypeVar

from .components import At, BaseMessageComponent, Plain

_Chain = TypeVar("_Chain", bound="MessageChain")    # 为了能够实现精确到MessageChain子类的类型推断


@dataclass
class MessageChain:
    """按发送顺序保存回复的各个消息段。"""

    chain: list[BaseMessageComponent] = field(default_factory=list)

    def message(self: _Chain, text: str) -> _Chain: # 可以链式调用
        """在链尾追加一个文本段。

        Args:
            text: 要追加的正文。

        Returns:
            当前消息链，供调用方继续追加内容。
        """
        if text or self.get_plain_text():
            self.chain.append(Plain(text))
        return self

    def get_plain_text(self, with_other_comps_mark: bool = False) -> str:
        """把消息链转换成终端或网页可展示的文字。

        Args:
            with_other_comps_mark: 为提及和其他非文本段保留文字表示。

        Returns:
            按消息链顺序拼接的文字。开启标记时，提及显示为 @名称，图片显示为 [Image]。
        """
        parts = []
        for segment in self.chain:
            if isinstance(segment, Plain):
                parts.append(segment.text)
            elif with_other_comps_mark:
                if isinstance(segment, At):
                    parts.append(f"@{segment.name or segment.qq}")
                else:
                    parts.append(f"[{segment.type.value}]") # 对于不是Palin和At的，那就展示个类型得了
        return " ".join(parts)


class MessageEventResult(MessageChain): 
    """保存这一次交给装饰和发送阶段的回复。是 MessageChain 的子类""" 

    def __init__(
        self, text: str = "", *, chain: list[BaseMessageComponent] | None = None
    ) -> None:
        """构造一个新的chain = [chain] + text。  

        Args:
            text: 可选正文。与 chain 同时提供时追加到链尾。
            chain: 已按展示顺序组织的消息段。
        """
        # 复制列表容器，使装饰器插入前缀时只改变结果自己的排列顺序。消息段对象仍共用。
        super().__init__(list(chain) if chain is not None else [])
        if text:
            self.message(text)

    @property 
    def text(self) -> str: 
        """供原有文本插件读取消息链中的可文字展示正文。调用get_plain_text()获得""" 
        return self.get_plain_text()

    @text.setter  
    def text(self, value: str) -> None:
        """替换正文，保留其他种类消息段的相对顺序。
        这个操作适合整体改写待发送回复的文字，同时保留图片、@ 和引用。比如插件想把一条图文回复的说明统一改成「请看附件」 

        Args:
            value: 新正文，放在第一个原有文本段的位置。原链没有文本时放在开头。
        """
        # 先记下第一个 Plain 的位置，再移除所有旧 Plain，最后插入新正文。
        first_plain = next(
            (index for index, part in enumerate(self.chain) if isinstance(part, Plain)),
            0,
        )
        self.chain[:] = [part for part in self.chain if not isinstance(part, Plain)]
        if value:
            self.chain.insert(first_plain, Plain(value))
