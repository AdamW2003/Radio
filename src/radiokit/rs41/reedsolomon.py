"""The Reed-Solomon code that repairs RS41 frames: RS(255,231) over GF(256).

A codeword has 231 bytes of data and 24 of parity, so up to 12 wrong bytes are found and corrected,
wherever they are. The field is built on the polynomial 0x11D, and the generator has the roots
a^0 to a^23. Byte ``i`` of a codeword is the coefficient of ``x^i``, with the parity first.

:func:`correct` calculates the syndromes, finds the error locator with the algorithm of Berlekamp
and Massey, its roots by trying all positions (Chien), and the errors with Forney's formula.
See for example Lin and Costello, "Error Control Coding", chapter 7.
"""

from __future__ import annotations

from typing import Any

import numpy as np

__all__ = ["DATA_BYTES", "MAX_ERRORS", "PARITY_BYTES", "correct", "parity"]

PARITY_BYTES = 24
DATA_BYTES = 255 - PARITY_BYTES
MAX_ERRORS = PARITY_BYTES // 2


def _tables() -> tuple[list[int], list[int]]:
    powers, logs = [0] * 510, [0] * 256
    x = 1
    for i in range(255):
        powers[i] = powers[i + 255] = x
        logs[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    return powers, logs


_POWER, _LOG = _tables()
_POWERS = np.array(_POWER, np.uint8)
_LOGS = np.array(_LOG, np.int64)
#: Exponent of a^(i*j) for byte i and syndrome j.
_ANGLES = np.outer(np.arange(PARITY_BYTES), np.arange(255)) % 255


def _multiply(a: int, b: int) -> int:
    return _POWER[_LOG[a] + _LOG[b]] if a and b else 0


def _divide(a: int, b: int) -> int:
    return _POWER[_LOG[a] - _LOG[b] + 255] if a else 0


def _value(polynomial: list[int], x: int) -> int:
    """Of a polynomial, given from the lowest coefficient, at ``x``."""
    out = 0
    for c in reversed(polynomial):
        out = _multiply(out, x) ^ c
    return out


def _generator() -> list[int]:
    g = [1]
    for i in range(PARITY_BYTES):
        shifted, scaled = [0, *g], [*(_multiply(c, _POWER[i]) for c in g), 0]
        g = [a ^ b for a, b in zip(shifted, scaled, strict=True)]
    return g


_GENERATOR = _generator()


def parity(data: bytes) -> bytes:
    """The parity bytes for up to 231 bytes of data. What is missing counts as zeros."""
    if len(data) > DATA_BYTES:
        raise ValueError("too much data for one codeword")
    rest = [0] * PARITY_BYTES  # of the division by the generator, the lowest coefficient first
    for byte in reversed(data):
        factor = byte ^ rest[-1]
        rest = [
            a ^ _multiply(factor, g) for a, g in zip([0, *rest[:-1]], _GENERATOR[:-1], strict=True)
        ]
    return bytes(rest)


def _syndromes(word: bytes) -> list[int]:
    values = np.frombuffer(word, np.uint8)
    used = np.flatnonzero(values)
    terms = _POWERS[_LOGS[values[used]] + _ANGLES[:, used]]
    add: Any = np.bitwise_xor  # numpy's type hints don't know that it can do this
    return [int(s) for s in add.reduce(terms, axis=1)]


def _locator(syndromes: list[int]) -> list[int]:
    """The polynomial whose roots tell where the errors are (Berlekamp and Massey)."""
    current, previous = [1], [1]
    errors, gap, last = 0, 1, 1
    for n, s in enumerate(syndromes):
        difference = s
        for i in range(1, min(errors, len(current) - 1) + 1):
            difference ^= _multiply(current[i], syndromes[n - i])
        if difference == 0:
            gap += 1
            continue
        factor = _divide(difference, last)
        step = [0] * gap + [_multiply(factor, c) for c in previous]
        size = max(len(current), len(step))
        updated = [
            a ^ b
            for a, b in zip(
                current + [0] * (size - len(current)), step + [0] * (size - len(step)), strict=True
            )
        ]
        if 2 * errors <= n:
            previous, last, errors, gap = current, difference, n + 1 - errors, 1
        else:
            gap += 1
        current = updated
    while current and current[-1] == 0:
        current.pop()
    return current


def correct(data: bytes, check: bytes) -> tuple[bytes, bytes, int] | None:
    """Repair a codeword. Returns data, parity and the number of bytes that were wrong.

    ``None`` if there are too many errors. ``data`` can be shorter than 231 bytes. The rest are
    zeros that aren't sent, so an "error" there also means that there are too many.
    """
    size = PARITY_BYTES + len(data)
    word = bytearray(check + data)
    syndromes = _syndromes(bytes(word))
    if not any(syndromes):
        return data, check, 0
    locator = _locator(syndromes)
    count = len(locator) - 1
    if not 0 < count <= MAX_ERRORS:
        return None
    places = [i for i in range(255) if _value(locator, _POWER[(255 - i) % 255]) == 0]
    if len(places) != count or places[-1] >= size:
        return None
    evaluator = [0] * PARITY_BYTES
    for i, c in enumerate(locator):
        for j in range(PARITY_BYTES - i):
            evaluator[i + j] ^= _multiply(c, syndromes[j])
    # In this field, the derivative keeps only the odd powers.
    derivative = [c if i % 2 == 0 else 0 for i, c in enumerate(locator[1:])]
    for i in places:
        inverse = _POWER[(255 - i) % 255]
        slope = _value(derivative, inverse)
        if slope == 0:
            return None
        error = _divide(_value(evaluator, inverse), slope)
        word[i] ^= _multiply(error, _POWER[i])
    if any(_syndromes(bytes(word))):
        return None
    return bytes(word[PARITY_BYTES:]), bytes(word[:PARITY_BYTES]), count
