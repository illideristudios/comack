"""A complete Comack image-generator plugin: every panel is a checkerboard.

Comack finds it through the `comack.image_generators` entry point in pyproject.toml and
builds it with `create(settings, **options)`. Nothing here imports Comack: a plugin only
has to have the right methods (see server/generation/ports.py: ImageGenerator).
"""
import hashlib

from PIL import Image, ImageDraw

PAPER = (244, 240, 228)
INKS = ((196, 48, 40), (44, 88, 168), (56, 132, 76), (24, 24, 28))


class CheckerboardImageGenerator:
    def __init__(self, square: int = 24):
        self.square = max(1, int(square))

    def generate(self, request):
        """`request` is a PanelRequest: scene_description, size, art_style, text_anchor.
        The same scene always gets the same ink, so a page redraws identically."""
        width, height = request.size
        ink = INKS[hashlib.sha256(request.scene_description.encode()).digest()[0] % len(INKS)]
        art = Image.new("RGB", (width, height), PAPER)
        draw = ImageDraw.Draw(art)
        for y in range(0, height, self.square):
            for x in range(0, width, self.square):
                if (x // self.square + y // self.square) % 2 == 0:
                    draw.rectangle([x, y, x + self.square - 1, y + self.square - 1], fill=ink)
        return art

    def release(self):
        """Nothing was loaded, so there is nothing to free."""


def create(settings, **options):
    """Comack's factory hook. `settings` is the server's Settings object; `options` are this
    plugin's COMACK_PLUGIN_CHECKERBOARD_<KEY> variables, lowercased, as strings."""
    return CheckerboardImageGenerator(square=options.get("square", 24))
