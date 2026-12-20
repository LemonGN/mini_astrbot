"""Platform-independent segments that can be combined into a chat message."""

from dataclasses import dataclass
from enum import Enum
from typing import ClassVar


class ComponentType(str, Enum):
    """Identify a segment independently of its platform representation."""

    Plain = "Plain"
    At = "At"
    Image = "Image"
    Reply = "Reply"
    Record = "Record"
    Unknown = "Unknown"


@dataclass
class BaseMessageComponent:
    """Base type for a single inbound or outbound message segment."""

    type: ClassVar[ComponentType] = ComponentType.Unknown


@dataclass
class Plain(BaseMessageComponent):
    """A plain-text segment."""

    type = ComponentType.Plain
    text: str


@dataclass
class At(BaseMessageComponent):
    """A mention addressed to the platform user identified by qq."""

    type = ComponentType.At
    qq: str | int
    name: str | None = None


@dataclass
class AtAll(At):
    """A mention addressed to everyone in a conversation."""

    qq: str = "all"


@dataclass
class Image(BaseMessageComponent):
    """An image identified by a file reference or a URL."""

    type = ComponentType.Image
    file: str | None = None
    url: str | None = None


@dataclass
class Reply(BaseMessageComponent):
    """A reference to another message in the conversation."""

    type = ComponentType.Reply
    id: str | int
    chain: list[BaseMessageComponent] | None = None


@dataclass
class Record(BaseMessageComponent):
    """A voice recording identified by a file reference or a URL."""

    type = ComponentType.Record
    file: str | None = None
    url: str | None = None
