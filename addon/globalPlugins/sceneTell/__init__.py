"""SceneTell for NVDA.

On secure screens, such as Windows sign-in and User Account Control, the add-on does
nothing at all: no network, no browser, no sound. NVDA keeps a plugin's scripts active
there even when its __init__ returns early, so the whole plugin is replaced by an
empty one instead, and nothing else of the add-on is even imported.
"""

import globalPluginHandler
import globalVars

GlobalPlugin: type[globalPluginHandler.GlobalPlugin]

if globalVars.appArgs.secure:

	class _Inert(globalPluginHandler.GlobalPlugin):
		pass

	GlobalPlugin = _Inert
else:
	from .plugin import GlobalPlugin as _SceneTell

	GlobalPlugin = _SceneTell

__all__ = ["GlobalPlugin"]
