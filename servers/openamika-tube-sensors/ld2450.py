"""HLK-LD2450 24 GHz mmWave Radar binary frame parser & gaze normalizer.

Frame format (30 bytes total, 256000 baud 8N1):
  Bytes 0..3   : Header  AA FF 03 00
  Bytes 4..11  : Target 1 (x: u16 LE, y: u16 LE, speed: u16 LE, dist_res: u16 LE)
  Bytes 12..19 : Target 2
  Bytes 20..27 : Target 3
  Bytes 28..29 : Tail    55 CC

Signed encoding per HLK-LD2450 protocol:
  If bit 15 (0x8000) is set -> positive value = (raw & 0x7FFF)
  If bit 15 is 0            -> negative value = -(raw & 0x7FFF)
  (All-zero target slot means no target.)
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import List, Optional, Tuple

FRAME_HEADER = b"\xAA\xFF\x03\x00"
FRAME_TAIL = b"\x55\xCC"
FRAME_LEN = 30


@dataclass(frozen=True)
class RadarTarget:
    x_mm: int
    y_mm: int
    speed_cms: int
    dist_res_mm: int

    @property
    def distance_m(self) -> float:
        return round(math.hypot(self.x_mm, self.y_mm) / 1000.0, 3)


def _decode_ld2450_signed(raw: int) -> int:
    mag = raw & 0x7FFF
    return mag if (raw & 0x8000) else -mag


def encode_ld2450_signed(val: int) -> int:
    """Helper for tests and simulators."""
    mag = min(0x7FFF, abs(int(val)))
    return (0x8000 | mag) if val >= 0 else mag


def build_ld2450_frame(targets: List[Tuple[int, int, int, int]]) -> bytes:
    """Build a valid 30-byte HLK-LD2450 frame from up to 3 (x_mm, y_mm, speed_cms, dist_res_mm) tuples."""
    buf = bytearray(FRAME_HEADER)
    for idx in range(3):
        if idx < len(targets):
            x, y, spd, res = targets[idx]
            buf.extend(
                struct.pack(
                    "<HHHH",
                    encode_ld2450_signed(x),
                    encode_ld2450_signed(y),
                    encode_ld2450_signed(spd),
                    int(res) & 0xFFFF,
                )
            )
        else:
            buf.extend(b"\x00" * 8)
    buf.extend(FRAME_TAIL)
    return bytes(buf)


def parse_ld2450_frame(frame: bytes) -> Optional[List[RadarTarget]]:
    """Parse one 30-byte HLK-LD2450 frame. Returns None if framing is invalid."""
    if len(frame) != FRAME_LEN or not frame.startswith(FRAME_HEADER) or not frame.endswith(FRAME_TAIL):
        return None
    targets: List[RadarTarget] = []
    for i in range(3):
        off = 4 + i * 8
        x_raw, y_raw, spd_raw, res_raw = struct.unpack_from("<HHHH", frame, off)
        if x_raw == 0 and y_raw == 0 and spd_raw == 0 and res_raw == 0:
            continue
        x_mm = _decode_ld2450_signed(x_raw)
        y_mm = _decode_ld2450_signed(y_raw)
        spd_cms = _decode_ld2450_signed(spd_raw)
        if y_mm <= 0:
            continue
        targets.append(RadarTarget(x_mm=x_mm, y_mm=y_mm, speed_cms=spd_cms, dist_res_mm=res_raw))
    return targets


def extract_frames(buffer: bytearray) -> List[List[RadarTarget]]:
    """Consume complete LD2450 frames from a rolling byte buffer in place."""
    parsed: List[List[RadarTarget]] = []
    while True:
        idx = buffer.find(FRAME_HEADER)
        if idx < 0:
            if len(buffer) > 3:
                del buffer[:-3]
            break
        if idx > 0:
            del buffer[:idx]
        if len(buffer) < FRAME_LEN:
            break
        candidate = bytes(buffer[:FRAME_LEN])
        result = parse_ld2450_frame(candidate)
        if result is not None:
            parsed.append(result)
            del buffer[:FRAME_LEN]
        else:
            del buffer[:1]
    return parsed


def target_to_gaze(
    target: RadarTarget,
    fov_deg: float = 60.0,
    invert_x: bool = False,
) -> Tuple[float, float]:
    """Convert radar (x_mm, y_mm) to normalized Live2D gaze coordinates in [-1.0, 1.0].

    - gaze_x: horizontal azimuth normalized by half-FOV (default +-60 deg -> +-1.0)
    - gaze_y: subtle elevation cue (looks slightly up when user stands very close to the desk tube)
    """
    angle_deg = math.degrees(math.atan2(target.x_mm, max(1, target.y_mm)))
    nx = max(-1.0, min(1.0, angle_deg / max(15.0, fov_deg)))
    if invert_x:
        nx = -nx
    # Closer user (~0.5 m) -> slight upward glance (+0.25); farther (>2.0 m) -> level (0.0)
    dist_m = max(0.3, target.distance_m)
    ny = max(-0.2, min(0.35, (1.6 - dist_m) * 0.22))
    return round(nx, 4), round(ny, 4)


def lux_to_brightness(lux: float, min_brightness: float = 0.22) -> float:
    """Map ambient room lux (0..300+) to Pepper's Ghost tube display brightness."""
    lx = max(0.0, float(lux))
    # Smooth logarithmic curve: 0 lux -> min_brightness, 150+ lux -> 1.0
    norm = math.log1p(lx) / math.log1p(150.0)
    val = min_brightness + (1.0 - min_brightness) * min(1.0, norm)
    return round(max(min_brightness, min(1.0, val)), 3)
