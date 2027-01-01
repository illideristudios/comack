"""FluxGenerator's public contract on a machine with no local diffusion stack."""
from unittest.mock import patch

from server.render import flux_generator as fg


def no_stack():
    raise fg.FluxUnavailable("No module named 'torch'")


def test_no_local_stack_yields_none_without_sleeping():
    """FluxUnavailable means retrying cannot help: the caller gets None (the
    compositor then draws procedural art) at once, with no backoff sleeps."""
    sleeps = []
    with patch.object(fg, "_load_flux_pipeline", no_stack), \
         patch.object(fg.time, "sleep", sleeps.append):
        art = fg.FluxGenerator().generate_panel_art(
            "A futuristic cybernetic cat in a rain-soaked alley", (380, 420))
    assert art is None
    assert sleeps == []
