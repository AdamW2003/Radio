"""The :class:`Sink` interface: anything that consumes blocks (IQ or audio)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from types import TracebackType
from typing import Generic, Self, TypeVar

__all__ = ["Sink"]

T = TypeVar("T")


class Sink(ABC, Generic[T]):
    """Consumes a stream of blocks of type ``T``.

    IQ sinks are ``Sink[ComplexArray]``; audio sinks are ``Sink[FloatArray]``. Sinks are
    context managers; ``close()`` flushes and finalizes (e.g. writes SigMF metadata).
    """

    def __init__(self) -> None:
        self._is_open = False

    def open(self) -> None:
        """Acquire resources. Idempotent; called automatically on the first write."""
        self._is_open = True

    @abstractmethod
    def write(self, block: T) -> None:
        """Consume one block."""

    def close(self) -> None:
        """Flush and release resources. Idempotent."""
        self._is_open = False

    def on_dropped(self, sample_index: int, dropped_samples: int) -> None:
        """Notification that ``dropped_samples`` were lost before ``sample_index``.

        The default does nothing; recorders override it to annotate the gap.
        """

    def __enter__(self) -> Self:
        self.open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
