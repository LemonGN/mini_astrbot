"""Ordered message chains and results waiting to be sent."""

from dataclasses import dataclass, field
from typing import TypeVar

from .components import At, BaseMessageComponent, Plain

_Chain = TypeVar("_Chain", bound="MessageChain")


@dataclass
class MessageChain:
    """Store the segments of a reply in display order."""

    chain: list[BaseMessageComponent] = field(default_factory=list)

    def message(self: _Chain, text: str) -> _Chain:
        """Append a text segment.

        Args:
            text: Plain text to append.

        Returns:
            This message chain for further chaining.
        """
        if text or self.get_plain_text():
            self.chain.append(Plain(text))
        return self

    def get_plain_text(self, with_other_comps_mark: bool = False) -> str:
        """Project the message chain to text for text-only consumers.

        Args:
            with_other_comps_mark: Include a label for each non-text segment.

        Returns:
            The space-separated text and optional segment labels in order.
        """
        parts = []
        for segment in self.chain:
            if isinstance(segment, Plain):
                parts.append(segment.text)
            elif with_other_comps_mark:
                if isinstance(segment, At):
                    parts.append(f"@{segment.name or segment.qq}")
                else:
                    parts.append(f"[{segment.type.value}]")
        return " ".join(parts)


class MessageEventResult(MessageChain):
    """Carry the reply that the pipeline will decorate and send."""

    def __init__(
        self, text: str = "", *, chain: list[BaseMessageComponent] | None = None
    ) -> None:
        """Create a result from text, message segments, or both.

        Args:
            text: Optional text to append to the reply.
            chain: Optional segments to copy into the result.
        """
        super().__init__(list(chain) if chain is not None else [])
        if text:
            self.message(text)

    @property
    def text(self) -> str:
        """Expose the plain text expected by existing plugins."""
        return self.get_plain_text()

    @text.setter
    def text(self, value: str) -> None:
        """Replace the plain text while keeping the other segments in order.

        Args:
            value: Replacement text, inserted at the first text segment's position.
        """
        first_plain = next(
            (index for index, part in enumerate(self.chain) if isinstance(part, Plain)),
            0,
        )
        self.chain[:] = [part for part in self.chain if not isinstance(part, Plain)]
        if value:
            self.chain.insert(first_plain, Plain(value))
