"""【第二阶段新增】统一定位 Mini 自己的数据目录。

原来 PluginManager 内部直接根据 __file__ 拼接；现在把这项路径职责集中在这里。
使用当前文件的位置而不是 Path.cwd()，因此从父仓库或 Mini 目录启动都能找到同一批插件。
"""

from pathlib import Path


def get_astrbot_data_path() -> Path:
    """返回与启动工作目录无关的 Mini 数据路径。

    Returns:
        mini_astrbot/data 的绝对 Path，不导入父项目的运行环境。
    """
    # 从 path_utils.py 逐层向上：utils → core → astrbot_mini 包 → Mini 项目根目录，再定位 data。
    return Path(__file__).resolve().parents[3] / "data"
