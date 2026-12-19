"""tests/nvda/requirements.py, which turns NVDA's pyproject.toml into pip requirements for the load test."""

import importlib.util
import os
import unittest

_path = os.path.join(os.path.dirname(__file__), "..", "nvda", "requirements.py")
_spec = importlib.util.spec_from_file_location("nvdaRequirements", _path)
assert _spec and _spec.loader
nvdaRequirements = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(nvdaRequirements)


class RequirementsTest(unittest.TestCase):
	def test_pins_git_sources_and_skips_workspace_members(self) -> None:
		pyproject = {
			"project": {
				"dependencies": [
					"wxPython==4.2.4",
					"configobj",
					"miscDeps",
					"comtypes==1.4.16 ; sys_platform == 'win32'",
				],
			},
			"tool": {
				"uv": {
					"sources": {
						"configobj": {"git": "https://github.com/DiffSK/configobj", "rev": "abc123"},
						"miscDeps": {"workspace": True},
					},
				},
			},
		}
		self.assertEqual(
			nvdaRequirements.requirements(pyproject),
			[
				"wxPython==4.2.4",
				"configobj @ git+https://github.com/DiffSK/configobj@abc123",
				"comtypes==1.4.16 ; sys_platform == 'win32'",
			],
		)

	def test_no_sources(self) -> None:
		self.assertEqual(
			nvdaRequirements.requirements({"project": {"dependencies": ["requests"]}}), ["requests"]
		)


if __name__ == "__main__":
	unittest.main()
