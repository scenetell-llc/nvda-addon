"""The sign-in, kept in Windows Credential Manager.

Not in NVDA's configuration: nvda.ini is plain text, and NVDA copies it to the system
profile when a user chooses to use their settings on the sign-in screen. A generic
credential is the user's alone, is encrypted at rest, and shows in Control Panel's
Credential Manager, where the user can see and delete it.

ctypes against our own advapi32 handle, so setting argtypes here touches no other
add-on's use of the shared `ctypes.windll.advapi32`.
"""

from __future__ import annotations

import ctypes
import json
from ctypes import wintypes
from typing import Any

CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
CRED_MAX_CREDENTIAL_BLOB_SIZE = 5 * 512
ERROR_NOT_FOUND = 1168


class CREDENTIALW(ctypes.Structure):
	_fields_ = [
		("Flags", wintypes.DWORD),
		("Type", wintypes.DWORD),
		("TargetName", wintypes.LPWSTR),
		("Comment", wintypes.LPWSTR),
		("LastWritten", wintypes.FILETIME),
		("CredentialBlobSize", wintypes.DWORD),
		("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
		("Persist", wintypes.DWORD),
		("AttributeCount", wintypes.DWORD),
		("Attributes", ctypes.c_void_p),
		("TargetAlias", wintypes.LPWSTR),
		("UserName", wintypes.LPWSTR),
	]


PCREDENTIALW = ctypes.POINTER(CREDENTIALW)

_advapi: Any = None


def _api() -> Any:
	global _advapi
	if _advapi is None:
		lib = ctypes.WinDLL("advapi32", use_last_error=True)
		lib.CredWriteW.argtypes = [PCREDENTIALW, wintypes.DWORD]
		lib.CredWriteW.restype = wintypes.BOOL
		lib.CredReadW.argtypes = [
			wintypes.LPCWSTR,
			wintypes.DWORD,
			wintypes.DWORD,
			ctypes.POINTER(PCREDENTIALW),
		]
		lib.CredReadW.restype = wintypes.BOOL
		lib.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
		lib.CredDeleteW.restype = wintypes.BOOL
		lib.CredFree.argtypes = [ctypes.c_void_p]
		lib.CredFree.restype = None
		_advapi = lib
	return _advapi


def target(host: str) -> str:
	"""The credential's name for one SceneTell server, so that each server has a sign-in of its own."""
	return f"SceneTell NVDA add-on:{host}"


def write(name: str, data: dict[str, Any]) -> None:
	blob = json.dumps(data, separators=(",", ":")).encode("utf-8")
	if len(blob) > CRED_MAX_CREDENTIAL_BLOB_SIZE:
		raise ValueError("credential too large")
	buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
	cred = CREDENTIALW()
	cred.Type = CRED_TYPE_GENERIC
	cred.TargetName = name
	cred.Comment = "Sign-in for the SceneTell add-on for NVDA"
	cred.CredentialBlobSize = len(blob)
	cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
	cred.Persist = CRED_PERSIST_LOCAL_MACHINE
	cred.UserName = "SceneTell"
	if not _api().CredWriteW(ctypes.byref(cred), 0):
		raise ctypes.WinError(ctypes.get_last_error())


def read(name: str) -> dict[str, Any] | None:
	pcred = PCREDENTIALW()
	api = _api()
	if not api.CredReadW(name, CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
		err = ctypes.get_last_error()
		if err == ERROR_NOT_FOUND:
			return None
		raise ctypes.WinError(err)
	try:
		cred = pcred.contents
		raw = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
	finally:
		api.CredFree(pcred)
	try:
		data = json.loads(raw.decode("utf-8"))
	except (UnicodeDecodeError, ValueError):
		return None
	return data if isinstance(data, dict) else None


def delete(name: str) -> None:
	if not _api().CredDeleteW(name, CRED_TYPE_GENERIC, 0):
		err = ctypes.get_last_error()
		if err != ERROR_NOT_FOUND:
			raise ctypes.WinError(err)
