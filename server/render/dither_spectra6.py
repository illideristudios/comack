"""
Spectra 6 Color E-Paper Dithering and Halftoning Engine.
Calibrated for the reTerminal E1002 (Good Display GDEP073E01 / ED2208 7.3" E-Paper).

Lifts key optimization techniques from paperlesspaper/epdoptimize:
1. Measured physical color calibration for the 6-color Spectra 6 pigment gamut.
2. Perceptual color matching using CIELAB Delta-E distance via precomputed 3D LUT.
3. Tone mapping with saturation boost and contrast S-curve for vibrant e-ink rendering.
4. White and Black point preservation: protects dialogue balloons and ink outlines from speckling.
5. Serpentine scanning error diffusion (Floyd-Steinberg kernel) with error decay to prevent worm artifacts.
6. Hardware-accurate 4-bit nibble encoding:
   0x0: Black, 0x1: White, 0x2: Yellow, 0x3: Red, 0x5: Blue, 0x6: Green.
"""
import struct
from array import array

import numpy as np
from PIL import Image, ImageEnhance
from typing import Tuple

# Hardware 4-bit nibbles recognized by GDEP073E01 controller:
# Note: 0x4 was Orange on 7-color ACeP, omitted on 6-color Spectra 6.
PALETTE_NIBBLES = np.array([0x0, 0x1, 0x2, 0x3, 0x5, 0x6], dtype=np.uint8)

# Measured physical RGB values of Spectra 6 pigments under standard light
# (calibrated measurements from epdoptimize 'spectra6' preset)
PALETTE_MEASURED_RGB = np.array([
    [25, 28, 32],      # 0x0 Black  (#191C20)
    [235, 238, 238],   # 0x1 White  (#EBEEEE)
    [210, 205, 10],    # 0x2 Yellow (#D2CD0A)
    [165, 30, 25],     # 0x3 Red    (#A51E19)
    [25, 65, 165],     # 0x5 Blue   (#1941A5)
    [35, 120, 55],     # 0x6 Green  (#237837)
], dtype=np.float32)

# High-fidelity RGB values for the digital preview
PALETTE_PREVIEW_RGB = np.array([
    [0, 0, 0],         # Black
    [255, 255, 255],   # White
    [255, 235, 0],     # Yellow
    [230, 25, 25],     # Red
    [25, 80, 230],     # Blue
    [30, 180, 50],     # Green
], dtype=np.uint8)


def _rgb_to_lab(c: np.ndarray) -> np.ndarray:
    """Convert RGB float array [0..255] to CIELAB."""
    c = np.clip(c / 255.0, 0.0, 1.0)
    mask = c > 0.04045
    lin = np.where(mask, ((c + 0.055) / 1.055) ** 2.4, c / 12.92)
    X = lin[..., 0] * 0.4124564 + lin[..., 1] * 0.3575761 + lin[..., 2] * 0.1804375
    Y = lin[..., 0] * 0.2126729 + lin[..., 1] * 0.7151522 + lin[..., 2] * 0.0721750
    Z = lin[..., 0] * 0.0193339 + lin[..., 1] * 0.1191920 + lin[..., 2] * 0.9503041
    X /= 0.95047
    Z /= 1.08883
    fx = np.where(X > 0.008856, X ** (1.0 / 3.0), (7.787 * X) + 16.0 / 116.0)
    fy = np.where(Y > 0.008856, Y ** (1.0 / 3.0), (7.787 * Y) + 16.0 / 116.0)
    fz = np.where(Z > 0.008856, Z ** (1.0 / 3.0), (7.787 * Z) + 16.0 / 116.0)
    return np.stack([(116.0 * fy) - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)], axis=-1)


def _build_cielab_lut(grid_size: int = 32) -> np.ndarray:
    """Precompute 3D RGB lookup table using CIELAB Delta-E color distance."""
    grid = np.linspace(0, 255, grid_size, dtype=np.float32)
    r, g, b = np.meshgrid(grid, grid, grid, indexing='ij')
    grid_rgb = np.stack([r, g, b], axis=-1).reshape(-1, 3)
    grid_lab = _rgb_to_lab(grid_rgb)
    pal_lab = _rgb_to_lab(PALETTE_MEASURED_RGB)
    # Euclidean distance in CIELAB
    dists = np.linalg.norm(grid_lab[:, None, :] - pal_lab[None, :, :], axis=2)
    return np.argmin(dists, axis=1).reshape(grid_size, grid_size, grid_size).astype(np.uint8)


# Precompute lookup table once at module import (takes ~8ms)
_LUT_32 = _build_cielab_lut(32)


# The kernel works in float32 like the numpy arrays it replaced. A Python float holds any float32
# exactly, and rounding a double result to float32 gives the correctly rounded float32 result,
# so the fast kernel below reproduces _dither_reference bit for bit. Storing into an
# array("f") is that rounding.
_LUT = _LUT_32.tolist()
_MEASURED = tuple(tuple(rgb) for rgb in PALETTE_MEASURED_RGB.tolist())
_DECAY = float(np.float32(0.85))           # error decay, as the float32 the reference multiplies by
_LUT_SCALE = float(np.float32(31.0 / 255.0))
_AHEAD = 0.4375                            # Floyd-Steinberg weights
_BELOW, _BEHIND, _BELOW_AHEAD = np.float32(0.3125), np.float32(0.1875), np.float32(0.0625)
_SAFE_LOW, _SAFE_HIGH = 1e-3, 1.0 - 1e-3   # fraction of a LUT bin where doubles and float32 agree
_F32 = struct.Struct("=f")


def _tone_map(image: Image.Image, saturation_boost: float, contrast_boost: float) -> np.ndarray:
    """Tone mapping (inspired by epdoptimize 'vivid' preset), as a float32 (H, W, 3) array.
    E-ink reflective pigments are less saturated than emissive displays: boosting saturation
    before quantization gives rich primaries and prevents muddy washes."""
    rgb = image.convert("RGB")
    if saturation_boost != 1.0:
        rgb = ImageEnhance.Color(rgb).enhance(saturation_boost)
    if contrast_boost != 1.0:
        rgb = ImageEnhance.Contrast(rgb).enhance(contrast_boost)
    return np.array(rgb, dtype=np.float32)


def _encode(indices: np.ndarray) -> Tuple[Image.Image, bytes]:
    """Palette indices (H, W) -> (RGB preview, packed nibbles: high nibble = left pixel)."""
    nibbles = PALETTE_NIBBLES[indices]
    packed = (((nibbles[:, 0::2] & 0x0F) << 4) | (nibbles[:, 1::2] & 0x0F)).tobytes()
    return Image.fromarray(PALETTE_PREVIEW_RGB[indices], mode="RGB"), packed


def _f32(value: float) -> float:
    return _F32.unpack(_F32.pack(value))[0]


def _lut_bin(value: float) -> int:
    """The 0..31 LUT coordinate of one channel, exactly as float32 arithmetic bins it."""
    if value >= 255.0:
        return 31
    if not value > 0.0:
        return 0
    scaled = value * _LUT_SCALE + 0.5
    whole = int(scaled)
    if _SAFE_LOW < scaled - whole < _SAFE_HIGH:
        return whole
    return int(_f32(_f32(value * _LUT_SCALE) + 0.5))


def _scan_row(red, green, blue, white_preservation, black_preservation, out, errors) -> None:
    """Quantise one row in scan order, carrying 7/16 of each pixel's error to the next pixel.
    `red`, `green`, `blue` are float32 arrays one element longer than the row (the carry out of
    the last pixel lands in the spare one). Fills `out` with palette indices and the three
    float32 `errors` arrays with the decayed errors."""
    lut, measured, lut_bin = _LUT, _MEASURED, _lut_bin
    scale, decay, ahead, low, high = _LUT_SCALE, _DECAY, _AHEAD, _SAFE_LOW, _SAFE_HIGH
    err_r, err_g, err_b = errors
    f32_r, f32_g, f32_b = array("f", (0.0,)), array("f", (0.0,)), array("f", (0.0,))
    for i, r, g, b in zip(range(len(out)), red, green, blue):
        if r > g:
            max_c, min_c = r, g
        else:
            max_c, min_c = g, r
        if b > max_c:
            max_c = b
        elif b < min_c:
            min_c = b

        # White preservation: comic balloons & gutters stay crisp pure white
        if white_preservation and min_c > 220.0 and max_c - min_c < 32.0:
            idx = 1
        # Black preservation: comic text & ink outlines stay deep solid black
        elif black_preservation and max_c < 42.0:
            idx = 0
        else:
            # Nearest pigment from the CIELAB LUT. Binning in doubles is the fast path: it can
            # only disagree with float32 binning next to a bin edge or outside 0..255.
            bin_r, bin_g, bin_b = r * scale + 0.5, g * scale + 0.5, b * scale + 0.5
            ir, ig, ib = int(bin_r), int(bin_g), int(bin_b)
            if (min_c > 0.0 and max_c < 255.0 and low < bin_r - ir < high
                    and low < bin_g - ig < high and low < bin_b - ib < high):
                idx = lut[ir][ig][ib]
            else:
                idx = lut[lut_bin(r)][lut_bin(g)][lut_bin(b)]
        out[i] = idx

        # Error decay (85% error retained to avoid smearing across panel borders)
        pal_r, pal_g, pal_b = measured[idx]
        f32_r[0] = r - pal_r
        f32_g[0] = g - pal_g
        f32_b[0] = b - pal_b
        err_r[i] = f32_r[0] * decay
        err_g[i] = f32_g[0] * decay
        err_b[i] = f32_b[0] * decay
        f32_r[0] = err_r[i] * ahead
        f32_g[0] = err_g[i] * ahead
        f32_b[0] = err_b[i] * ahead
        i += 1
        red[i] += f32_r[0]
        green[i] += f32_g[0]
        blue[i] += f32_b[0]


def _diffuse_down(next_row: np.ndarray, errors) -> None:
    """Add a finished row's errors to the next row (both in scan order), in the order the
    per-pixel kernel adds them: from the pixel behind, then above, then ahead."""
    for channel, channel_errors in enumerate(errors):
        err = np.frombuffer(channel_errors, dtype=np.float32)
        target = next_row[:, channel]
        target[1:] += err[:-1] * _BELOW_AHEAD
        target += err * _BELOW
        target[:-1] += err[1:] * _BEHIND


def _dither_indices(arr: np.ndarray, white_preservation: bool, black_preservation: bool) -> np.ndarray:
    """Serpentine Floyd-Steinberg over a float32 (H, W, 3) array -> palette indices (H, W)."""
    h, w, _ = arr.shape
    out = np.zeros((h, w), dtype=np.uint8)
    errors = tuple(array("f", bytes(4 * w)) for _ in range(3))
    scanned = bytearray(w)
    spare = bytes(4)
    for y in range(h):
        step = 1 if y % 2 == 0 else -1
        red, green, blue = (array("f", arr[y, ::step, c].tobytes() + spare) for c in range(3))
        _scan_row(red, green, blue, white_preservation, black_preservation, scanned, errors)
        out[y, ::step] = scanned
        if y + 1 < h:
            _diffuse_down(arr[y + 1, ::step], errors)
    return out


def dither_spectra6(
    image: Image.Image,
    saturation_boost: float = 1.45,
    contrast_boost: float = 1.15,
    white_preservation: bool = True,
    black_preservation: bool = True,
) -> Tuple[Image.Image, bytes]:
    """
    Dither an RGB image to the 6-color Spectra 6 e-paper palette using calibrated
    pigment matching, tone mapping, and serpentine Floyd-Steinberg error diffusion.

    Returns:
        (preview_image: PIL Image in RGB mode, packed_bin: bytes of length W*H/2)
    """
    arr = _tone_map(image, saturation_boost, contrast_boost)
    return _encode(_dither_indices(arr, white_preservation, black_preservation))


def _dither_reference(
    image: Image.Image,
    saturation_boost: float = 1.45,
    contrast_boost: float = 1.15,
    white_preservation: bool = True,
    black_preservation: bool = True,
) -> Tuple[Image.Image, bytes]:
    """The original per-pixel numpy kernel. Slow; kept only so tests can pin dither_spectra6
    to it byte for byte (needs numpy 2 scalar promotion: float32 * Python float -> float32)."""
    arr = _tone_map(image, saturation_boost, contrast_boost)
    h, w, _ = arr.shape

    out = np.zeros((h, w), dtype=np.uint8)

    scale = 31.0 / 255.0

    for y in range(h):
        row = arr[y]
        if y % 2 == 0:
            xs = range(w)
            direction = 1
        else:
            xs = range(w - 1, -1, -1)
            direction = -1

        for x in xs:
            r_val, g_val, b_val = row[x]
            max_c = max(r_val, g_val, b_val)
            min_c = min(r_val, g_val, b_val)

            # White preservation: comic balloons & gutters stay crisp pure white
            if white_preservation and min_c > 220 and (max_c - min_c) < 32:
                idx = 1  # White
            # Black preservation: comic text & ink outlines stay deep solid black
            elif black_preservation and max_c < 42:
                idx = 0  # Black
            else:
                cr = int(max(0.0, min(255.0, r_val)) * scale + 0.5)
                cg = int(max(0.0, min(255.0, g_val)) * scale + 0.5)
                cb = int(max(0.0, min(255.0, b_val)) * scale + 0.5)
                idx = _LUT_32[cr, cg, cb]

            out[y, x] = idx

            # Error decay (85% error retained to avoid smearing across panel borders)
            new_rgb = PALETTE_MEASURED_RGB[idx]
            err_r = (r_val - new_rgb[0]) * 0.85
            err_g = (g_val - new_rgb[1]) * 0.85
            err_b = (b_val - new_rgb[2]) * 0.85

            if direction == 1:
                if x + 1 < w:
                    row[x + 1, 0] += err_r * 0.4375
                    row[x + 1, 1] += err_g * 0.4375
                    row[x + 1, 2] += err_b * 0.4375
                if y + 1 < h:
                    next_row = arr[y + 1]
                    if x > 0:
                        next_row[x - 1, 0] += err_r * 0.1875
                        next_row[x - 1, 1] += err_g * 0.1875
                        next_row[x - 1, 2] += err_b * 0.1875
                    next_row[x, 0] += err_r * 0.3125
                    next_row[x, 1] += err_g * 0.3125
                    next_row[x, 2] += err_b * 0.3125
                    if x + 1 < w:
                        next_row[x + 1, 0] += err_r * 0.0625
                        next_row[x + 1, 1] += err_g * 0.0625
                        next_row[x + 1, 2] += err_b * 0.0625
            else:
                if x > 0:
                    row[x - 1, 0] += err_r * 0.4375
                    row[x - 1, 1] += err_g * 0.4375
                    row[x - 1, 2] += err_b * 0.4375
                if y + 1 < h:
                    next_row = arr[y + 1]
                    if x + 1 < w:
                        next_row[x + 1, 0] += err_r * 0.1875
                        next_row[x + 1, 1] += err_g * 0.1875
                        next_row[x + 1, 2] += err_b * 0.1875
                    next_row[x, 0] += err_r * 0.3125
                    next_row[x, 1] += err_g * 0.3125
                    next_row[x, 2] += err_b * 0.3125
                    if x > 0:
                        next_row[x - 1, 0] += err_r * 0.0625
                        next_row[x - 1, 1] += err_g * 0.0625
                        next_row[x - 1, 2] += err_b * 0.0625

    return _encode(out)
