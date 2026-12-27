"""Decoder plugin interface and registry.

A decoder consumes complex IQ blocks and emits :class:`Detection` objects. It is stateful (a
packet may straddle blocks) and must give the same detections however the input is chunked.

Registering a decoder:

* **Inside radiokit / your own script:** decorate the class with :func:`register_decoder`
  and make sure its module is imported.
* **From a separate package:** declare an entry point, and radiokit discovers it
  automatically::

      # pyproject.toml of your package
      [project.entry-points."radiokit.decoders"]
      mydecoder = "mypkg.decoders:MyDecoder"

See ``docs/extending.md`` for a walkthrough.
"""

from __future__ import annotations

import inspect
import logging
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from importlib import metadata
from typing import Any, ClassVar, TypeVar

from radiokit.dsp.types import ComplexArray, FloatArray

__all__ = [
    "ENTRY_POINT_GROUP",
    "Decoder",
    "Detection",
    "available_decoders",
    "create_decoder",
    "get_decoder",
    "register_decoder",
]

log = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "radiokit.decoders"


@dataclass
class Detection:
    """Something a decoder found.

    Attributes:
        decoder: Name of the decoder that produced it.
        sample_index: Index of the first sample of the event in the input stream.
        time_s: ``sample_index / sample_rate``.
        summary: One-line human-readable description.
        fields: Structured, JSON-serializable details (decoder-specific).
    """

    decoder: str
    sample_index: int
    time_s: float
    summary: str
    fields: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """JSON-serializable representation."""
        return asdict(self)


class Decoder(ABC):
    """Base class for decoders.

    Subclasses set :attr:`name` (registry key) and :attr:`description`, accept their
    options as keyword arguments in ``__init__``, and implement :meth:`process`.

    Args:
        sample_rate: IQ sample rate of the blocks passed to :meth:`process`.
    """

    #: Registry key (used on the command line: ``radio decode <name>``).
    name: ClassVar[str] = ""
    #: One-line description shown by ``radio decoders``.
    description: ClassVar[str] = ""
    #: Preset providing sensible tuning for live use (``radio decode <name>`` without --freq).
    default_preset: ClassVar[str | None] = None
    #: Lowest sample rate the decoder works at.
    min_sample_rate: ClassVar[float] = 0.0
    #: Whether detections have a field ``nmea``: a list of sentences for ``--nmea``.
    nmea: ClassVar[bool] = False

    def __init__(self, sample_rate: float) -> None:
        if sample_rate < self.min_sample_rate:
            raise ValueError(
                f"decoder {self.name!r} needs ≥ {self.min_sample_rate / 1e3:g} kS/s, "
                f"got {sample_rate / 1e3:g} kS/s"
            )
        self.sample_rate = float(sample_rate)

    @abstractmethod
    def process(self, iq: ComplexArray) -> list[Detection]:
        """Consume one block; return detections completed within it (often empty)."""

    @classmethod
    def for_audio(cls, sample_rate: float, **options: Any) -> Decoder:
        """A decoder for demodulated audio (e.g. a WAV file), fed with :meth:`process_audio`.

        Only decoders whose signals survive as audio offer this.
        """
        raise ValueError(f"decoder {cls.name!r} needs IQ, not audio")

    def process_audio(self, audio: FloatArray) -> list[Detection]:
        """Like :meth:`process`, for a decoder made by :meth:`for_audio`."""
        raise NotImplementedError

    def flush(self) -> list[Detection]:
        """End of stream: return any detection still being assembled."""
        return []

    def skip(self, samples: int) -> None:  # noqa: B027 - optional hook
        """This many samples were lost before the next block.

        Decoders that override this forget what they had received of a message, and keep time.
        """

    def reset(self) -> None:  # noqa: B027 - optional hook
        """Forget all state (start of a new, unrelated stream)."""

    @classmethod
    def option_help(cls) -> dict[str, str]:
        """Keyword options accepted by ``__init__`` with their defaults (for ``radio decoders``)."""
        sig = inspect.signature(cls.__init__)
        out: dict[str, str] = {}
        for p in list(sig.parameters.values())[2:]:  # skip self, sample_rate
            if p.kind in (p.VAR_KEYWORD, p.VAR_POSITIONAL):
                continue
            out[p.name] = "" if p.default is inspect.Parameter.empty else repr(p.default)
        return out


_REGISTRY: dict[str, type[Decoder]] = {}
_entry_points_loaded = False

D = TypeVar("D", bound=type[Decoder])


def register_decoder(cls: D) -> D:
    """Class decorator registering a decoder under ``cls.name``."""
    if not cls.name:
        raise ValueError(f"{cls.__name__} must set a 'name'")
    existing = _REGISTRY.get(cls.name)
    if existing is not None and existing is not cls:
        raise ValueError(f"decoder name {cls.name!r} already used by {existing.__qualname__}")
    _REGISTRY[cls.name] = cls
    return cls


def _load_entry_points() -> None:
    global _entry_points_loaded
    if _entry_points_loaded:
        return
    _entry_points_loaded = True
    for ep in metadata.entry_points(group=ENTRY_POINT_GROUP):
        try:
            cls = ep.load()
        except Exception as exc:  # a broken plugin must not break the CLI
            log.warning("could not load decoder plugin %r: %s", ep.name, exc)
            continue
        if isinstance(cls, type) and issubclass(cls, Decoder):
            if not cls.name:
                cls.name = ep.name
            _REGISTRY.setdefault(cls.name, cls)
        else:
            log.warning("entry point %r does not refer to a Decoder subclass", ep.name)


def available_decoders() -> dict[str, type[Decoder]]:
    """All registered decoders: built-ins plus entry-point plugins."""
    import radiokit.decoders.adsb
    import radiokit.decoders.ais
    import radiokit.decoders.ook
    import radiokit.decoders.packet
    import radiokit.decoders.rds
    import radiokit.decoders.rs41
    import radiokit.decoders.sstv  # noqa: F401 - registers the built-in decoders

    _load_entry_points()
    return dict(sorted(_REGISTRY.items()))


def get_decoder(name: str) -> type[Decoder]:
    """Look up a decoder class by name.

    Raises:
        KeyError: With the list of available decoders.
    """
    decoders = available_decoders()
    try:
        return decoders[name]
    except KeyError:
        raise KeyError(f"unknown decoder {name!r}; available: {', '.join(decoders)}") from None


def create_decoder(name: str, sample_rate: float, **options: Any) -> Decoder:
    """Instantiate a decoder by name with keyword options."""
    return get_decoder(name)(sample_rate, **options)
