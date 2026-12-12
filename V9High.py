#!/usr/bin/env python3
"""Standalone V9 High GIF encoder. Install dependencies: pip install qrcode Pillow.

Usage: python3 V9High.py path/to/file [--output path/to/output.gif]
The receiver must be set to V9 High. Source files are not compressed or encrypted.
"""

# Settings: GIF timings must be multiples of 10 ms.
FRAME_DURATION_MS = 50
QR_BOX_SIZE = 4
FOUNTAIN_REPAIR_PERCENT = 30
INTERLEAVING = True

import argparse
import hashlib
import heapq
import math
import os
from pathlib import Path
import secrets
import struct
import sys
import tempfile
import unicodedata
import zlib

try:
    import qrcode
    import qrcode.base
    from qrcode.util import MODE_8BIT_BYTE, QRData
    from PIL import GifImagePlugin, Image, ImageDraw
except ImportError as exc:
    raise SystemExit("Missing dependency. Install with: python3 -m pip install qrcode Pillow") from exc

BLOCK_SIZE = 2917
QR_SIDE = 177
MATRIX_SIDE = 365
MAX_PAYLOAD_BYTES = 200 * 1024 * 1024
MASK32 = (1 << 32) - 1
MASK64 = (1 << 64) - 1


def polynomial_remainder(self, divisor):
    # qrcode's polynomial implementation fails on all-zero RS data blocks.
    values = list(self)
    divisor_values = list(divisor)
    while len(values) >= len(divisor_values):
        if values[0]:
            ratio = qrcode.base.glog(values[0]) - qrcode.base.glog(divisor_values[0])
            for index, value in enumerate(divisor_values):
                if value:
                    values[index] ^= qrcode.base.gexp(qrcode.base.glog(value) + ratio)
        while values and values[0] == 0:
            values.pop(0)
    return qrcode.base.Polynomial(values or [0], 0)


qrcode.base.Polynomial.__mod__ = polynomial_remainder


def splitmix64(value):
    value = (value + 0x9E3779B97F4A7C15) & MASK64
    value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
    value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & MASK64
    return value ^ (value >> 31)


class Pcg32:
    def __init__(self, session, sequence):
        initial = splitmix64((session * 0x9E3779B97F4A7C15 + sequence) & MASK64)
        stream = splitmix64((sequence * 0xD1B54A32D192ED03 + 0x9E3779B97F4A7C15) & MASK64)
        self.state = 0
        self.increment = ((stream << 1) | 1) & MASK64
        self.next()
        self.state = (self.state + initial) & MASK64
        self.next()

    def next(self):
        old = self.state
        self.state = (old * 6364136223846793005 + self.increment) & MASK64
        shifted = (((old >> 18) ^ old) >> 27) & MASK32
        rotation = old >> 59
        return ((shifted >> rotation) | (shifted << ((32 - rotation) & 31))) & MASK32

    def bounded(self, bound):
        threshold = ((-bound) & MASK32) % bound
        while True:
            value = self.next()
            if value >= threshold:
                return value % bound


def symbol_indices(source_count, session, sequence):
    if sequence < source_count:
        return [sequence]
    rng = Pcg32(session, sequence)
    degree = 1 + rng.next() % 3 if rng.next() % 5 == 0 else 6 + rng.next() % 15
    degree = min(degree, source_count)
    selected = set()
    indices = []
    for j in range(source_count - degree, source_count):
        candidate = rng.bounded(j + 1)
        if candidate in selected:
            candidate = j
        selected.add(candidate)
        indices.append(candidate)
    return indices


def select_repair_sequences(source_count, repair_count, session):
    if source_count <= 32:
        count = min(65535 - source_count, max(64, repair_count * 16))
        candidates = []
        for sequence in range(source_count, source_count + count):
            indices = symbol_indices(source_count, session, sequence)
            candidates.append((sequence, indices, sum(1 << i for i in indices)))
        pivots = [0] * source_count
        coverage = [0] * source_count
        chosen = set()
        result = []
        for _ in range(repair_count):
            best_key = None
            best = None
            for sequence, indices, mask in candidates:
                if sequence in chosen:
                    continue
                row = mask
                while row:
                    column = (row & -row).bit_length() - 1
                    if not pivots[column]:
                        break
                    row ^= pivots[column]
                key = (bool(row), sum(coverage[i] == 0 for i in indices),
                       sum(coverage[i] <= 1 for i in indices), -len(indices), -sequence)
                if best_key is None or key > best_key:
                    best_key, best = key, (sequence, indices, mask)
            sequence, indices, row = best
            chosen.add(sequence)
            result.append(sequence)
            for i in indices:
                coverage[i] += 1
            while row:
                column = (row & -row).bit_length() - 1
                if not pivots[column]:
                    pivots[column] = row
                    break
                row ^= pivots[column]
        return result

    preferred = min(20, max(6, (5 * source_count + repair_count - 1) // repair_count))
    subsets, heap, fallback = [], [], []
    for i in range(repair_count * 8):
        indices = symbol_indices(source_count, session, source_count + i)
        subsets.append(indices)
        heapq.heappush(heap if len(indices) <= preferred else fallback, (-len(indices), i))
    coverage = [0] * source_count
    result = []
    while len(result) < repair_count:
        available = heap if heap else fallback
        _, index = heapq.heappop(available)
        score = sum(math.ldexp(1.0, -4 * coverage[i]) for i in subsets[index])
        updated = (-score, index)
        if available and updated > available[0]:
            heapq.heappush(available, updated)
            continue
        result.append(source_count + index)
        for i in subsets[index]:
            coverage[i] += 1
    return result


def make_container(filename, payload):
    name = unicodedata.normalize("NFC", filename)
    name = "".join(c for c in name if ord(c) >= 32 and ord(c) != 127 and c not in "/\\")
    encoded_name = name.encode("utf-8")
    if not name or name in (".", "..") or len(encoded_name) > 1024:
        raise ValueError("Filename is empty, invalid, or exceeds 1024 UTF-8 bytes.")
    if not 0 < len(payload) <= MAX_PAYLOAD_BYTES:
        raise ValueError("Input must contain between 1 byte and 200 MiB.")
    return (b"Q7C1\x00" + struct.pack("<HI", len(encoded_name), len(payload))
            + hashlib.sha256(payload).digest() + encoded_name + payload)


def build_frames(filename, payload, session):
    container = make_container(filename, payload)
    transfer_id = hashlib.sha256(container).digest()[:8]
    source_count = (len(container) + BLOCK_SIZE - 1) // BLOCK_SIZE
    repair_count = max(8, (source_count * FOUNTAIN_REPAIR_PERCENT + 99) // 100)
    cycle_count = source_count + repair_count
    if cycle_count > 65535:
        raise ValueError("Input is too large for the V9 frame-count limit with this repair overhead.")
    repairs = select_repair_sequences(source_count, repair_count, session)
    blocks = [int.from_bytes(container[i:i + BLOCK_SIZE], "little")
              for i in range(0, len(container), BLOCK_SIZE)]
    stride = max(2, cycle_count // 2 + 1)
    while math.gcd(stride, cycle_count) != 1:
        stride += 1
    for index in range(cycle_count):
        natural = (index * stride) % cycle_count if INTERLEAVING else index
        sequence = natural if natural < source_count else repairs[natural - source_count]
        symbol = 0
        for block_index in symbol_indices(source_count, session, sequence):
            symbol ^= blocks[block_index]
        data = symbol.to_bytes(BLOCK_SIZE, "little")
        flags = 0x04 | (0x01 if sequence < source_count else 0)
        header = struct.pack("<2sBB8sIIHHIHH", b"Q7", 9, flags, transfer_id, session,
                             sequence, source_count, BLOCK_SIZE, len(container),
                             cycle_count, FRAME_DURATION_MS)
        yield header + struct.pack("<I", zlib.crc32(header + data)) + data


def qr_matrix(frame):
    qr = qrcode.QRCode(version=40, error_correction=qrcode.constants.ERROR_CORRECT_L,
                       box_size=1, border=0, mask_pattern=4)
    qr.add_data(QRData(frame, mode=MODE_8BIT_BYTE), optimize=0)
    qr.make(fit=False)
    return qr.get_matrix()


def compose_frame(wires):
    # One black locator module, four white outer modules, and one white separator.
    image = Image.new("P", (MATRIX_SIDE, MATRIX_SIDE), 0)
    image.putpalette([255, 255, 255, 0, 0, 0] + [0, 0, 0] * 254)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, MATRIX_SIDE - 1, MATRIX_SIDE - 1), outline=1)
    for index, wire in enumerate(wires):
        x0 = 5 + (index % 2) * (QR_SIDE + 1)
        y0 = 5 + (index // 2) * (QR_SIDE + 1)
        for y, row in enumerate(qr_matrix(wire)):
            for x, black in enumerate(row):
                if black:
                    draw.point((x0 + x, y0 + y), fill=1)
    return image.resize((MATRIX_SIDE * QR_BOX_SIZE,) * 2, Image.Resampling.NEAREST)


def write_gif(filename, payload, output):
    frames = build_frames(filename, payload, secrets.randbits(32))
    output = Path(output)
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".gif", delete=False) as target:
            temp_name = target.name
            group = []
            count = 0
            for wire in frames:
                group.append(wire)
                if len(group) < 4:
                    continue
                image = compose_frame(group)
                if count == 0:
                    for part in GifImagePlugin.getheader(image, info={"loop": 0})[0]:
                        target.write(part)
                for part in GifImagePlugin.getdata(image, duration=FRAME_DURATION_MS, disposal=2):
                    target.write(part)
                count += 1
                print(f"\rRendered {count} GIF frames", end="", flush=True)
                group.clear()
            if group:
                image = compose_frame(group)
                if count == 0:
                    for part in GifImagePlugin.getheader(image, info={"loop": 0})[0]:
                        target.write(part)
                for part in GifImagePlugin.getdata(image, duration=FRAME_DURATION_MS, disposal=2):
                    target.write(part)
                count += 1
            target.write(b";")
        os.link(temp_name, output)
        print(f"\nSaved {count} frames to {output}")
    finally:
        if temp_name is not None:
            os.unlink(temp_name)


def main():
    parser = argparse.ArgumentParser(description="Encode a file as an animated V9 High 2x2 GIF.")
    parser.add_argument("input", type=Path, help="File to encode")
    parser.add_argument("--output", "-o", type=Path, help="Output GIF (default: INPUT_v9high.gif)")
    args = parser.parse_args()
    if not isinstance(FRAME_DURATION_MS, int) or not 10 <= FRAME_DURATION_MS <= 800 or FRAME_DURATION_MS % 10:
        parser.error("FRAME_DURATION_MS must be 10-800 and a multiple of 10 ms for GIF.")
    if not isinstance(QR_BOX_SIZE, int) or not 1 <= QR_BOX_SIZE <= 16:
        parser.error("QR_BOX_SIZE must be an integer from 1 to 16.")
    if not isinstance(FOUNTAIN_REPAIR_PERCENT, int) or not 10 <= FOUNTAIN_REPAIR_PERCENT <= 50:
        parser.error("FOUNTAIN_REPAIR_PERCENT must be an integer from 10 to 50.")
    if not isinstance(INTERLEAVING, bool):
        parser.error("INTERLEAVING must be True or False.")
    output = args.output or args.input.with_name(args.input.stem + "_v9high.gif")
    try:
        size = args.input.stat().st_size
        if not 0 < size <= MAX_PAYLOAD_BYTES:
            raise ValueError("Input must contain between 1 byte and 200 MiB.")
        if output.resolve() == args.input.resolve():
            raise ValueError("Input and output must be different files.")
        payload = args.input.read_bytes()
        write_gif(args.input.name, payload, output)
    except (OSError, ValueError, OverflowError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
