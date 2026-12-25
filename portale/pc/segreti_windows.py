"""Nome utente e password in Gestione credenziali di Windows. Non passano mai da file, riga di comando o registro."""
import ctypes
from ctypes import wintypes


class _Credenziale(ctypes.Structure):
    _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_char)), ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]


def _windows():
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.CredWriteW.argtypes = [ctypes.POINTER(_Credenziale), wintypes.DWORD]
    a.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(_Credenziale))]
    a.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    a.CredFree.argtypes = [ctypes.c_void_p]
    return a


def conserva(nome, utente, password):
    b = password.encode("utf-16-le")
    x = _Credenziale(Type=1, TargetName=nome, CredentialBlobSize=len(b), CredentialBlob=ctypes.cast(ctypes.create_string_buffer(b, len(b)), ctypes.POINTER(ctypes.c_char)), Persist=2, UserName=utente)
    if not _windows().CredWriteW(ctypes.byref(x), 0):
        raise OSError("Windows non ha salvato la password")


def leggi(nome):
    """(utente, password), oppure None se non c'è."""
    a, p = _windows(), ctypes.POINTER(_Credenziale)()
    if not a.CredReadW(nome, 1, 0, ctypes.byref(p)):
        return None
    try:
        return p.contents.UserName, ctypes.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize).decode("utf-16-le")
    finally:
        a.CredFree(p)


def togli(nome):
    return bool(_windows().CredDeleteW(nome, 1, 0))
