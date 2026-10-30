"""向插件作者集中导出插件基类、共享上下文和类注册装饰器。

Star 约定生命周期，Context 提供共享服务，register 记录插件描述信息。
这里只重新导出核心实现，供 data/plugins 中的独立插件使用。
"""

from ..core.star.base import Star, register
from ..core.star.context import Context

__all__ = ["Context", "Star", "register"]
