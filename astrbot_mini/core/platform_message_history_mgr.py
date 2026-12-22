"""独立保存群聊消息，与 Agent 的对话历史分开管理。"""

import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .message.components import At, Plain, Reply
from .message.message_event_result import MessageChain
from .utils.path_utils import get_astrbot_data_path


@dataclass
class PlatformMessageHistory:
    """一条平台消息记录，包含发送者信息和可安全存档的消息段。"""

    id: int
    platform_id: str
    user_id: str    # 群聊 UMO
    sender_id: str  # 发送者id
    sender_name: str
    content: dict
    created_at: datetime


class PlatformMessageHistoryManager:
    """按平台实例和统一消息来源（UMO）持久化历史，并限制每个会话的记录条数。"""

    def __init__(self, path: Path | None = None) -> None:
        """设置数据库路径，等到实际读写时再打开数据库。

        Args:
            path: 可选的数据库路径，供独立实例或测试使用。
        """
        self.path = path or get_astrbot_data_path() / "platform_message_history.sqlite3"

    async def insert_message_chain(
        self,
        platform_id: str,
        user_id: str,
        message_chain: MessageChain,
        role: str,
        sender_id: str = "",
        sender_name: str = "",
        max_messages: int = 700,
    ) -> PlatformMessageHistory | None:
        """在同一个事务中保存一条消息，并清理该群聊中超出上限的最旧记录。

        Args:
            platform_id: 平台实例的标识。
            user_id: 该群聊的统一消息来源（UMO）。
            message_chain: 收到的消息链，或模型最终回复的消息链。
            role: 发送者的角色，取值为 `user` 或 `bot`。
            sender_id: 发送者在该平台上的 ID。
            sender_name: 发送者的显示名称。
            max_messages: 保留记录的条数上限，包含本次写入的记录。

        Returns:
            新写入的记录。消息链没有可存档的消息段时，返回 None。
        """
        parts = []
        for component in message_chain.chain:
            if isinstance(component, Plain):
                if component.text:
                    parts.append({"type": "plain", "text": component.text})
            elif isinstance(component, At):
                parts.append(
                    {
                        "type": "at",
                        "user_id": str(component.qq),
                        "name": component.name or "",
                    }
                )
            elif isinstance(component, Reply):
                parts.append(
                    {
                        "type": "reply",
                        "message_id": str(component.id),
                        "sender_name": component.sender_nickname,
                        "text": component.message_str,
                    }
                )
            else:
                # 媒体消息段可能包含文件路径或数据 URI，存档时只保留类型占位符。
                parts.append({"type": "plain", "text": f"[{component.type.value}]"})
        if not parts:   # 如果全是空消息或者无法解析的消息
            return None
        
        content = {"type": role, "message": parts} 
        created_at = datetime.now()

        def write() -> PlatformMessageHistory:
            """在同一个工作线程上完成整个 SQLite 事务。
            write() 负责把一条群聊消息写进 SQLite，并清理这个群聊超出条数上限的旧记录

            Returns:
                带有固定消息 ID 的PlatformMessageHistory实例。新记录的 ID 随写入递增。
            """
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS platform_message_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, platform_id TEXT NOT NULL,
                    user_id TEXT NOT NULL, sender_id TEXT, sender_name TEXT,
                    content TEXT NOT NULL, created_at TEXT NOT NULL
                )""")
                db.execute("""CREATE INDEX IF NOT EXISTS history_scope
                    ON platform_message_history(platform_id, user_id, id)""")
                cursor = db.execute(
                    """INSERT INTO platform_message_history
                    (platform_id, user_id, sender_id, sender_name, content, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)""",
                    (
                        platform_id,
                        user_id,
                        sender_id,
                        sender_name,
                        json.dumps(content, ensure_ascii=False),
                        created_at.isoformat(),
                    ),
                )
                db.execute(
                    """DELETE FROM platform_message_history WHERE id IN (
                        SELECT id FROM platform_message_history
                        WHERE platform_id = ? AND user_id = ?
                        ORDER BY id DESC LIMIT -1 OFFSET ?
                    )""",
                    (platform_id, user_id, max(1, max_messages)),
                )
                return PlatformMessageHistory(
                    cursor.lastrowid,
                    platform_id,
                    user_id,
                    sender_id,
                    sender_name,
                    content,
                    created_at,
                )

        return await asyncio.to_thread(write) # 参数写函数名。 把函数交给工作线程执行，当前任务等待结果，事件循环可以继续运行其他任务。
    """
    Mini AstrBot 的这个事件循环在一个线程上运行，但同一个 Python 进程可以有多个线程。
    SQlite是对数据库的同步操作， to_thread 让同步的 write() 在另一个线程执行，事件循环线程还可以继续处理其他任务。
    write 因为是在操作数据库，所以是普通的 def 函数，而不是异步函数。它一旦开始执行，就会在调用它的线程里一路运行，直到返回或抛出异常。



    """

    async def get(
        self, platform_id: str, user_id: str, page: int = 1, page_size: int = 200
    ) -> list[PlatformMessageHistory]:
        """从最新的消息开始分页，页内按从旧到新的顺序返回。

        Args:
            platform_id: 平台实例的标识。
            user_id: 该群聊的统一消息来源（UMO）。
            page: 从 1 开始的页码。
            page_size: 每页的消息条数。

        Returns:
            当前页的群聊消息记录，按从旧到新排列。
        """

        def read() -> list[PlatformMessageHistory]:
            """读取已有数据库。数据库文件不存在时直接返回空列表。

            Returns:
                当前页解码后的消息记录，按从旧到新排列。
            """
            if not self.path.is_file():
                return []
            with closing(sqlite3.connect(self.path)) as db:
                rows = db.execute(
                    """SELECT id, sender_id, sender_name, content, created_at
                    FROM platform_message_history WHERE platform_id = ? AND user_id = ?
                    ORDER BY id DESC LIMIT ? OFFSET ?""",
                    (platform_id, user_id, page_size, (page - 1) * page_size),
                ).fetchall()
            return [
                PlatformMessageHistory(
                    row_id,
                    platform_id,
                    user_id,
                    sender_id,
                    sender_name,
                    json.loads(content),
                    datetime.fromisoformat(created_at),
                )
                for row_id, sender_id, sender_name, content, created_at in reversed(
                    rows
                )
            ]

        return await asyncio.to_thread(read)
