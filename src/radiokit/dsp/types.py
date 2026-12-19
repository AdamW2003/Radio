"""Common array type aliases used across radiokit.

Every source yields ``ComplexArray`` blocks (``np.complex64``). Audio is ``FloatArray``
(``np.float32``, nominally in ``[-1, 1]``).
"""

from __future__ import annotations

from typing import Any, TypeAlias

import numpy as np
from numpy.typing import NDArray

ComplexArray: TypeAlias = NDArray[np.complex64]
FloatArray: TypeAlias = NDArray[np.float32]
Float64Array: TypeAlias = NDArray[np.float64]
AnyArray: TypeAlias = NDArray[Any]
