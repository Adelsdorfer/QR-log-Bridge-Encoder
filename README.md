# V9 High Python Encoder

[`V9High.py`](V9High.py) turns one local file into a looping animated V9 High `2x2` QR stream. It runs without the C++ encoder, GUI, server, or network connection after its Python dependencies are installed. Select **V9 High QR** in a compatible receiver, such as QR-log Bridge for iPhone or iPad.

## Requirements

- Python 3.9 or later
- [`qrcode`](https://pypi.org/project/qrcode/) and [`Pillow`](https://pypi.org/project/Pillow/)

Install the dependencies with:

```sh
python3 -m pip install qrcode Pillow
```

On Windows, use `py -m pip install qrcode Pillow` and `py` in place of `python3` if appropriate for your Python installation.

## Usage

From the repository root:

```sh
python3 sender/V9High.py /path/to/input.zip
```

The default output is `input_v9high.gif` next to the input file. Specify another output path with `-o` or `--output`:

```sh
python3 sender/V9High.py /path/to/input.zip -o /path/to/stream.gif
```

Existing output files are not overwritten. The output directory must already exist. The script processes one non-empty input file; it does not modify that file.

## Settings

Edit the constants near the top of `V9High.py` before running it:

| Setting | Default | Description |
| --- | --- | --- |
| `FRAME_DURATION_MS` | `50` | Display duration per GIF frame, from 10 to 800 ms in multiples of 10 ms. |
| `QR_BOX_SIZE` | `4` | Pixels per QR module, from 1 to 16. The default image is `1460 x 1460` pixels. |
| `FOUNTAIN_REPAIR_PERCENT` | `30` | Repair-symbol overhead, from 10 to 50 percent. |
| `INTERLEAVING` | `True` | Distribute source and repair symbols across the cycle; set to `False` to disable. |

There is no video-capture hint option. The receiver can scan the stream live or process a compatible recording selected by the user. GIF playback timing and transfer speed depend on the display, player, camera, and device.

## Data And Limits

Each visible V9 High frame contains up to four QR codes in a fixed `365 x 365` module grid. The stream includes the original filename and integrity metadata; fountain repair symbols can help recover missing data. Input is limited to 200 MiB, and the 16-bit V9 cycle-frame limit can impose a lower effective limit depending on repair overhead. The complete input and transport container are held in memory; generating large GIFs can take considerable time and disk space.

Files are **not compressed or encrypted**. Do not treat checksums as encryption or authentication. Protect confidential content before encoding, and use the encoder only in an environment appropriate for the data.

## License

Copyright (c) 2026 Roland Emrich. The project is source-available under the [QR-Log Personal Use License](../LICENSE), not open source. Commercial use, modification, and redistribution require separate written permission. The separately installed third-party packages are subject to their own license terms.
