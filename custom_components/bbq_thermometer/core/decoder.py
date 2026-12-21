"""Decode the IBT-4XS ("iBBQ-4") BLE advertisement.

Frame layout, cross-checked against the inkbird-ble parser used by Home
Assistant and the Theengs decoder definition for IBT-4X(S/C). Offsets are into
the 18 bytes formed by the 2-byte little-endian company id followed by the
manufacturer-data payload:

    0-1    company id, always 0x0000
    2-3    always 0x0000
    4-9    the device's MAC address
    10-17  four little-endian signed int16 probe readings in 0.1 degC.
           An empty socket reads 0xFFF6 (-1.0 degC) on a real IBT-4XS, as in
           the Theengs captures; inkbird-ble also treats 0xFFFF as empty.

The local name ("iBBQ") is only sent in the scan response, so the frame itself
is what identifies the device. Requiring company id 0 and two zero bytes keeps
other 18-byte Inkbird sensors (company id 9289) out.
"""

from __future__ import annotations

import struct
from collections.abc import Mapping
from dataclasses import dataclass

from . import PROBE_COUNT

FRAME_LENGTH = 18
NO_PROBE = -1  # what encode() writes for an empty socket
# Raw values meaning "no probe in this socket". 0xFFF6 was confirmed on a real
# IBT-4XS (empty sockets showed -1.0 degC). Other negative readings are kept:
# a probe in a cold smoker or ice water can genuinely read below zero.
UNPLUGGED = frozenset({-1, -10})  # 0xFFFF, 0xFFF6
# The IBT-4XS probes are specified for well under these limits; anything
# outside is a corrupt frame, not a temperature.
MIN_PLAUSIBLE_C = -50.0
MAX_PLAUSIBLE_C = 500.0

_PROBES = struct.Struct("<4h")


@dataclass(frozen=True)
class Frame:
    probes: tuple[float | None, ...]
    payload_mac: str

    def matches_address(self, address: str) -> bool:
        """True if the MAC embedded in the frame is this BLE address.

        The byte order of the embedded MAC is not documented, so both orders
        are accepted. On macOS bleak reports a UUID, which never matches.
        """
        wanted = address.upper()
        reversed_mac = ":".join(reversed(self.payload_mac.split(":")))
        return wanted in (self.payload_mac, reversed_mac)

    @property
    def has_probe(self) -> bool:
        return any(p is not None for p in self.probes)


def frame_bytes(company_id: int, payload: bytes) -> bytes:
    return int(company_id).to_bytes(2, "little") + bytes(payload)


def decode_bytes(data: bytes) -> Frame | None:
    if len(data) != FRAME_LENGTH or data[0:4] != b"\x00\x00\x00\x00":
        return None
    probes: list[float | None] = []
    for raw in _PROBES.unpack(data[10:18]):
        if raw in UNPLUGGED:
            probes.append(None)
            continue
        value = raw / 10.0
        probes.append(value if MIN_PLAUSIBLE_C <= value <= MAX_PLAUSIBLE_C else None)
    mac = ":".join(f"{b:02X}" for b in data[4:10])
    assert len(probes) == PROBE_COUNT
    return Frame(probes=tuple(probes), payload_mac=mac)


def decode(manufacturer_data: Mapping[int, bytes] | None) -> Frame | None:
    """Return the decoded frame, or None if this is not an IBT-4XS advert."""
    if not manufacturer_data:
        return None
    # inkbird-ble reads the last entry; checking every entry costs nothing and
    # survives a stack that orders them differently.
    for company_id in reversed(list(manufacturer_data)):
        frame = decode_bytes(frame_bytes(company_id, manufacturer_data[company_id]))
        if frame is not None:
            return frame
    return None


def encode(probes: tuple[float | None, ...], mac: str = "AA:BB:CC:DD:EE:FF") -> dict[int, bytes]:
    """Build manufacturer data in the IBT-4XS format. Used by tests and --simulate."""
    raw = [NO_PROBE if p is None else round(p * 10) for p in probes]
    body = b"\x00\x00" + bytes.fromhex(mac.replace(":", "")) + _PROBES.pack(*raw)
    return {0: body}
