"""What this build of the add-on offers.

A feature that is not ready for everyone is kept out of a release here. Its code
ships, and nothing leads to it: no menu item, no command in Input Gestures, no
setting and no word in the user guide. There is no setting for it. It is a fact
about the build, so it is read where a feature is offered and nowhere else.

To turn one on, change its line here, run `uv run python tools/makeGuide.py`, which
writes the user guide and the changelog for what the build offers, and build.
AGENTS.md, "Features held back", has the whole list of what follows a line here.

This module imports nothing, so the build and the tools can read it too.
"""

from __future__ import annotations

# Describing images, asking about them, and the image history. They are coming soon.
# Off, NVDA+Alt+D describes videos only.
IMAGES = False
