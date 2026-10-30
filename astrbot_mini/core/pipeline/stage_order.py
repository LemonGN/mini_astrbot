"""显式声明消息经过的阶段顺序，供 PipelineScheduler 按顺序实例化。

教学版没有阶段注册装饰器或动态排序：阅读这个元组即可确定完整的执行主线。
命令回复和模型回复会汇合到相同的装饰、发送阶段，因此回复样式保持一致。
"""

from .process_stage.stage import ProcessStage
from .respond.stage import RespondStage
from .result_decorate.stage import ResultDecorateStage
from .waking_check.stage import WakingCheckStage

STAGES_ORDER = (
    WakingCheckStage,  # 清理文本、停止空消息，并查找命令对应的插件处理器。
    ProcessStage,  # 执行命令，或加载会话历史后交给 Agent，准备待发送结果。
    ResultDecorateStage,  # 在待发送结果上统一添加机器人名称。
    RespondStage,  # 调用事件的平台实现，真正把结果发送出去。
)
