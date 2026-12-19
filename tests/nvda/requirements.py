"""Print NVDA's runtime requirements, as its pyproject.toml pins them, for pip.

	python tests/nvda/requirements.py <NVDA checkout>/pyproject.toml

Packages NVDA takes from git are given as their git URL and revision. Members of
NVDA's own uv workspace are left out: they are its submodules, not packages.
"""

from __future__ import annotations

import re
import sys
import tomllib


def requirements(pyproject: dict) -> list[str]:
	sources = pyproject.get("tool", {}).get("uv", {}).get("sources", {})
	lines: list[str] = []
	for dep in pyproject["project"]["dependencies"]:
		match = re.match(r"[A-Za-z0-9_.\-]+", dep)
		name = match.group(0) if match else dep
		source = sources.get(name, {})
		if source.get("workspace"):
			continue
		if "git" in source:
			lines.append(f"{name} @ git+{source['git']}@{source['rev']}")
		else:
			lines.append(dep)
	return lines


if __name__ == "__main__":
	with open(sys.argv[1], "rb") as f:
		print("\n".join(requirements(tomllib.load(f))))
