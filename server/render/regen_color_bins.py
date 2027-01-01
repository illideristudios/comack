"""
Batch regenerate Spectra 6 color binary (.bin) files for all historical comic issues.
Run it after the dither changes: every issue is redone, fresh or not.
"""
import re
from typing import List

from server.render import comic_compositor


def saved_issue_numbers() -> List[int]:
    """Every issue with any page in the comics directory, in order."""
    found = (re.match(r"issue_(\d+)", p.stem) for p in comic_compositor.COMICS_DIR.glob("issue_*.png"))
    return sorted({int(m.group(1)) for m in found if m})


def regenerate_all_color_bins():
    print(f"Scanning {comic_compositor.COMICS_DIR} for comic issues...")
    issues = saved_issue_numbers()
    print(f"Found {len(issues)} issues: {issues}")

    count = 0
    for issue in issues:
        source = comic_compositor.color_bin_source(issue)
        if source is None:
            continue
        out_bin = comic_compositor.build_color_bin(issue, force=True)
        tag = "COLOR" if source.name.endswith("_color.png") else "B&W"
        print(f"[{count+1}/{len(issues)}] Issue #{issue:04d} ({tag}) -> "
              f"{out_bin.stat().st_size} bytes written to {out_bin.name}")
        count += 1

    print(f"Successfully regenerated {count} color binaries!")


if __name__ == "__main__":
    regenerate_all_color_bins()
