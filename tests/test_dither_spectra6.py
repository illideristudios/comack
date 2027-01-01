"""Golden and performance tests for the Spectra 6 dither kernel.

The golden digests were recorded from the original per-pixel numpy kernel (kept as
`_dither_reference`) before the fast kernel replaced it: the packed bytes must never change.

Pillow's saturation and contrast steps truncate a float, and compilers fuse its multiply-add on
arm64 but not on x86-64, so a few tone-mapped pixels differ by one between the two. Images where
that shows in the output have one digest for each.
"""
import hashlib
import random
import sys
import time
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from server.render import dither_spectra6 as ds
from server.render.dither_spectra6 import dither_spectra6

PALETTE = {0x0, 0x1, 0x2, 0x3, 0x5, 0x6}
FLAGS = [(True, True), (True, False), (False, True), (False, False)]  # (white, black) preservation

GOLDEN = {
    ("blocks", True, True): "0d9c897b70a2c46ef15f40391e8dd97bb60d3db79fa3f10def95d8898f176873",
    ("blocks", True, False): "0d9c897b70a2c46ef15f40391e8dd97bb60d3db79fa3f10def95d8898f176873",
    ("blocks", False, True): "0d9c897b70a2c46ef15f40391e8dd97bb60d3db79fa3f10def95d8898f176873",
    ("blocks", False, False): "0d9c897b70a2c46ef15f40391e8dd97bb60d3db79fa3f10def95d8898f176873",
    ("noise", True, True): "9e4f98b993de4f7c1236059a58793ca1b850516aa2b4bf62f95d9bed7151f8f8",
    ("noise", True, False): "9e4f98b993de4f7c1236059a58793ca1b850516aa2b4bf62f95d9bed7151f8f8",
    ("noise", False, True): "9e4f98b993de4f7c1236059a58793ca1b850516aa2b4bf62f95d9bed7151f8f8",
    ("noise", False, False): "9e4f98b993de4f7c1236059a58793ca1b850516aa2b4bf62f95d9bed7151f8f8",
}
# arm64 digest (above) -> x86-64 digest of the same image
X86_64 = {
    "9e4f98b993de4f7c1236059a58793ca1b850516aa2b4bf62f95d9bed7151f8f8":
        "8345989a11a00595611cd8e5e8b71d06af635dbac144e66815b0bb698367f0a2",
}


def blocks_image() -> Image.Image:
    """64x48: an RGB gradient with white, black and saturated colour blocks on top."""
    img = Image.new("RGB", (64, 48))
    img.putdata([(x * 4, y * 5, (x + y) * 2) for y in range(48) for x in range(64)])
    blocks = [(255, 255, 255), (0, 0, 0), (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    for i, colour in enumerate(blocks):
        img.paste(colour, (4 + i * 10, 8, 12 + i * 10, 20))
    return img


def noise_image(width: int = 96, height: int = 64, seed: int = 6) -> Image.Image:
    return Image.frombytes("RGB", (width, height), random.Random(seed).randbytes(width * height * 3))


FIXTURES = {"blocks": blocks_image, "noise": noise_image}


def nibbles(packed: bytes) -> list:
    return [n for byte in packed for n in (byte >> 4, byte & 0x0F)]


def digest(packed: bytes) -> str:
    return hashlib.sha256(packed).hexdigest()


class TestGoldenBytes(unittest.TestCase):
    def test_packed_bytes_match_the_recorded_goldens(self):
        for (name, white, black), expected in GOLDEN.items():
            with self.subTest(image=name, white=white, black=black):
                _, packed = dither_spectra6(FIXTURES[name](), white_preservation=white,
                                            black_preservation=black)
                self.assertIn(digest(packed), {expected, X86_64.get(expected, expected)})

    def test_deterministic(self):
        first = dither_spectra6(noise_image())
        second = dither_spectra6(noise_image())
        self.assertEqual(first[1], second[1])
        self.assertEqual(first[0].tobytes(), second[0].tobytes())


class TestOutputShape(unittest.TestCase):
    def test_800x480_page_packs_to_192000_bytes(self):
        preview, packed = dither_spectra6(noise_image(800, 480, seed=1))
        self.assertEqual(len(packed), 192_000)
        self.assertEqual((preview.mode, preview.size), ("RGB", (800, 480)))

    def test_every_nibble_is_a_palette_nibble(self):
        for name, make in FIXTURES.items():
            with self.subTest(image=name):
                _, packed = dither_spectra6(make())
                self.assertLessEqual(set(nibbles(packed)), PALETTE)

    def test_pure_white_and_pure_black_stay_a_single_nibble(self):
        for colour, byte in (((255, 255, 255), 0x11), ((0, 0, 0), 0x00)):
            with self.subTest(colour=colour):
                preview, packed = dither_spectra6(Image.new("RGB", (32, 16), colour))
                self.assertEqual(packed, bytes([byte]) * (32 * 16 // 2))
                self.assertEqual(preview.getcolors(), [(32 * 16, colour)])

    def test_high_nibble_is_the_left_pixel(self):
        img = Image.new("RGB", (2, 1), (255, 255, 255))
        img.putpixel((1, 0), (0, 0, 0))
        self.assertEqual(dither_spectra6(img)[1], bytes([0x10]))
        self.assertEqual(dither_spectra6(img.transpose(Image.FLIP_LEFT_RIGHT))[1], bytes([0x01]))

    def test_preview_uses_the_preview_palette_for_each_nibble(self):
        preview, packed = dither_spectra6(blocks_image())
        by_nibble = dict(zip(ds.PALETTE_NIBBLES.tolist(), map(tuple, ds.PALETTE_PREVIEW_RGB.tolist())))
        raw = preview.tobytes()
        pixels = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 3)]
        self.assertEqual(pixels, [by_nibble[n] for n in nibbles(packed)])


class TestAgainstReference(unittest.TestCase):
    """`_dither_reference` is the original kernel, kept only to pin the fast one to it."""

    def test_fast_kernel_is_byte_identical_to_the_reference(self):
        images = [blocks_image(), noise_image(), noise_image(34, 7, seed=9), noise_image(2, 5, seed=2),
                  noise_image(40, 1, seed=3), Image.new("RGB", (16, 8), (128, 128, 128))]
        for img in images:
            for white, black in FLAGS:
                with self.subTest(size=img.size, white=white, black=black):
                    fast = dither_spectra6(img, white_preservation=white, black_preservation=black)
                    ref = ds._dither_reference(img, white_preservation=white, black_preservation=black)
                    self.assertEqual(fast[1], ref[1])
                    self.assertEqual(fast[0].tobytes(), ref[0].tobytes())

    def test_tone_mapping_arguments_reach_the_kernel(self):
        img = blocks_image()
        fast = dither_spectra6(img, saturation_boost=1.0, contrast_boost=1.3)
        ref = ds._dither_reference(img, saturation_boost=1.0, contrast_boost=1.3)
        self.assertEqual(fast[1], ref[1])

    def test_800x480_page_dithers_faster_than_the_reference(self):
        # About 4x in normal use. Coverage (CI) traces every line of the pure-Python fast kernel,
        # which costs it far more than the numpy-bound reference: about 1.9x is left.
        margin = 3 if sys.gettrace() is None else 1.3
        page = noise_image(800, 480, seed=1)

        def seconds(fn, runs):
            best = float("inf")
            for _ in range(runs):
                start = time.perf_counter()
                result = fn(page)
                best = min(best, time.perf_counter() - start)
            return best, result

        baseline, ref = seconds(ds._dither_reference, 1)
        fast, out = seconds(dither_spectra6, 3)
        self.assertEqual(out[1], ref[1])
        self.assertLess(fast * margin, baseline, f"fast {fast:.3f}s vs reference {baseline:.3f}s")



class TestBranchesTheFixturesCannotReach(unittest.TestCase):
    """With the calibrated LUT a near-white pixel is already nearest to white and a near-black
    one to black, so the preservation flags never change the output (hence the equal goldens),
    and 8-bit pixels never sit on a LUT bin edge. A stand-in LUT exercises both."""

    def test_preservation_flags_override_the_lut(self):
        img = Image.new("RGB", (8, 2), (255, 255, 255))
        img.paste((0, 0, 0), (4, 0, 8, 2))
        red = np.full_like(ds._LUT_32, 3)   # a LUT that answers red for every colour
        expected = {(True, True): {0x1, 0x0}, (True, False): {0x1, 0x3},
                    (False, True): {0x3, 0x0}, (False, False): {0x3}}
        with patch.object(ds, "_LUT_32", red), patch.object(ds, "_LUT", red.tolist()):
            for (white, black), seen in expected.items():
                with self.subTest(white=white, black=black):
                    fast = dither_spectra6(img, white_preservation=white, black_preservation=black)
                    ref = ds._dither_reference(img, white_preservation=white, black_preservation=black)
                    self.assertEqual(set(nibbles(fast[1])), seen)
                    self.assertEqual(fast[1], ref[1])

    def test_lut_bins_follow_float32_rounding_at_bin_edges(self):
        # Diffused errors make pixel values arbitrary floats. Right at a bin edge the reference's
        # float32 arithmetic rounds into the next bin where exact arithmetic would not.
        scale, half = np.float32(31.0 / 255.0), np.float32(0.5)
        by_red_bin = [[[r % 6] * 32] * 32 for r in range(32)]   # neighbouring red bins differ
        rounded_up = 0
        with patch.object(ds, "_LUT", by_red_bin):
            for edge in range(1, 32):
                value = np.float32((edge - 0.5) * 255.0 / 31.0)
                for _ in range(8):
                    value = np.nextafter(value, np.float32(0))
                for _ in range(16):
                    float32_bin = int(value * scale + half)
                    rounded_up += float32_bin != int(float(value) * (31.0 / 255.0) + 0.5)
                    pixel = np.array([[[value, 128, 128]]], dtype=np.float32)
                    self.assertEqual(ds._dither_indices(pixel, False, False)[0, 0], float32_bin % 6,
                                     float(value))
                    value = np.nextafter(value, np.float32(256))
        self.assertGreater(rounded_up, 0)   # or this test would not be testing the float32 path


if __name__ == "__main__":
    unittest.main()
