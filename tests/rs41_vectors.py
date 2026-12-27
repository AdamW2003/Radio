"""Data of real RS41 sondes, from the tests of ra-firmware.

https://github.com/einergehtnochrein/ra-firmware, ``tests/src/test_rs41.cpp``: a frame as it was
received, and what the sensors of a sonde measured, with its calibration and the results that the
authors expect. Its license:

Copyright (c) 2017, einergehtnochrein
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

* Redistributions of source code must retain the above copyright notice, this
  list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright notice,
  this list of conditions and the following disclaimer in the documentation
  and/or other materials provided with the distribution.

* Neither the name of the copyright holder nor the names of its
  contributors may be used to endorse or promote products derived from
  this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
"""

from __future__ import annotations

import struct

from radiokit.rs41.calibration import TABLE_BYTES, Counts

#: A frame without its header, with the first bit received as the highest of each byte.
RECEIVED = bytes.fromhex(
    "680bb08550999c71aecc434fc699260a39bb9d0a7cfb6f28cd593c0fa13ba0842ad08aa4bd0020ce"
    "3b1c1ce4397e9a67eee8c86ab5f4becfc5cd50a691ca1019cca09a589f22d964644a139591560b46"
    "3f35aab2f2ab030d38ec299332c7116356be9446ef04e3c6101b3d7b36b58b8a0e683435a55e720f"
    "fe81d67c2d80e639c0aefa709f04dc6484dca769e664a692ce4ab260f4dfd5bf4086ca768f29aa30"
    "02ce63de309007067a05620ae1ebb5c4b83a5c8a132bd96b4e177cb88468009d9ca03fd062b27d1e"
    "7b43867b068421854895f638d2323a055604e93a9c19e3c9e846852250ab96f7bb2435edc0552fc4"
    "bcb6dc079d59aa196d3e1a41232a6f3f4c333832b770dc64ddf59dff92f7a59d990e7c90a21e20b7"
    "4e917f5e1fd99574b9b68ea8270874860b3d2d6d60552fc41e76dc75fdde0560"
)

COUNTS = Counts(
    temperature=(170206, 132352, 191917),
    humidity=(556984, 489593, 557883),
    humidity_temperature=(166311, 132351, 191918),
    pressure=(329520, 287401, 414470),
    pressure_temperature=34.79,
)
#: Expected: temperature, temperature of the humidity sensor, pressure and humidity.
TEMPERATURE, SENSOR_TEMPERATURE, PRESSURE, HUMIDITY = -3.897, 1.620, 584.11, 27.55


def table() -> bytes:
    """The calibration."""
    out = bytearray(TABLE_BYTES)

    def put(at: int, form: str, *values: float | bytes) -> None:
        struct.pack_into("<" + form, out, at, *values)

    put(0x002, "H", 32640)
    put(0x00D, "8s", b"S0100123")
    put(0x03D, "4f", 750.0, 1100.0, 0.0, 47.0)
    put(0x04D, "4f", -243.9108, 0.187654, 8.2e-6, 1.2502499)
    put(0x05D, "6f", -0.21249175, 0.010971329, 0, 0, 0, 0)
    put(0x075, "2f", 44.2928, 5.02358)
    matrix = (
        (-0.002586, -2.2437, 9.9229, -3.6191, 54.355, -93.301),
        (51.706, 38.871, 209.44, -378.44, 9.1733, 19.53),
        (150.26, -150.91, -280.31, 182.29, 3247.4, 4083.7),
        (-233.57, 345.37, 200.22, -388.25, -3617.7, 0),
        (225.84, -233.05, 0, 0, 0, 0),
        (-93.064, 0, 0, 0, 0, 0),
        (0, 0, 0, 0, 0, 0),
    )
    put(0x07D, "42f", *(value for row in matrix for value in row))
    put(0x125, "4f", -243.9108, 0.187654, 8.2e-6, 1.3070685)
    put(0x135, "6f", -0.0613, 0.0074332, 0, 0, 0, 0)
    put(0x218, "10s", b"RS41-SGP")
    put(
        0x25E, "18f", -388.45581, -79.18203, 243.82368, -58.065853, 8.5971889, -0.50057161, 1.0,
        0.058872867, -8.3246361e-4, -9.1532292e-3, 1.207599e-3, 3.7496924e-4, -3.0500942e-4, 0, 0,
        -3.7212999e-6, 1.3885001e-6, 0,
    )  # fmt: skip
    put(0x2A6, "3f", 0.080465, 0.000219, 0.000155)
    put(
        0x2BA, "12f", -0.02246, 0.44842, -0.6039, 0.42744, -14.532, 53.833, -21.347, -24.952,
        11.921, -51.022, 17.465, 30.525,
    )  # fmt: skip
    put(0x316, "h", 10000)
    put(0x320, "h", -1)
    return bytes(out)
