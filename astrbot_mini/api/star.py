"""插件公共入口：统一导出 Star、Context 和 @register，第一阶段已有。

插件依赖这层接口，就不必知道核心实现具体放在哪个子目录。
这里的导出是对象别名，不会复制类，也不会创建插件实例。
"""

from ..core.star.base import Star, register
from ..core.star.context import Context

__all__ = ["Context", "Star", "register"]
