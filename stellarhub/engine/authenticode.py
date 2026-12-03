"""Authenticode signatures read inside StellarHub's own process (wintrust.dll through ctypes), the way PowerShell's
Get-AuthenticodeSignature reads them, so the answer is the same without starting powershell.exe:

    check(path) -> {"st": Status as Get-AuthenticodeSignature names it, "signer": the signer's simple name}
    check_many(paths, workers=8) -> {path: {"st", "signer"}}  (several files at once: the waits are Windows')

Like PowerShell (SignatureHelper.GetSignature): first WTGetSignatureInfo with a handle of the file opened for reading
(catalog first, then the embedded signature: a Windows file signed through a catalog is Valid), and when that is not
Valid, WinVerifyTrust (WINTRUST_ACTION_GENERIC_VERIFY_V2, no UI, the same revocation settings) on the embedded
signature. The status names: Valid, NotSigned, HashMismatch, NotTrusted, NotSupportedFileFormat, Incompatible,
UnknownError ("" for a file that can't be opened, as PowerShell's error left it). The signer is
X509Certificate2.GetNameInfo(SimpleName), i.e. CertGetNameString(CERT_NAME_SIMPLE_DISPLAY_TYPE), also for a signature
that is not valid. Anything missing in wintrust raises OSError, so the caller can fall back to PowerShell."""
import ctypes
import threading
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as wt

# SIGNATURE_INFO_FLAGS as PowerShell passes them
_SIF = 0x2 | 0x1000 | 0x100 | 0x800    # CATALOG_SIGNED | CATALOG_FIRST | BASE_VERIFICATION | CHECK_OS_BINARY
# SIGNATURE_STATE -> the Win32 error PowerShell turns it into (GetErrorFromSignatureState)
_STATE_ERR = {0: 0x800B0100, 1: 0x800B0003, 2: 0x800B0100, 3: 0x80096010, 4: 0x8009200D, 5: 0, 6: 0, 7: 0x800B0111}
# the Win32 error -> SignatureStatus (GetSignatureStatusFromWin32Error); anything else is UnknownError
_STATUS = {0: "Valid", 0x80090008: "Incompatible", 0x800B0100: "NotSigned", 0x80096010: "HashMismatch",
           0x8009200D: "HashMismatch", 0x800B0001: "NotSupportedFileFormat", 0x800B0111: "NotTrusted"}
_GENERIC_VERIFY_V2 = "{00AAC56B-CD44-11d0-8CC2-00C04FC295EE}"
_WTD_UI_NONE, _WTD_CHOICE_FILE, _WTD_STATEACTION_VERIFY, _WTD_STATEACTION_CLOSE = 2, 1, 1, 2
_CERT_NAME_SIMPLE_DISPLAY_TYPE = 4
_INVALID = wt.HANDLE(-1).value


class _GUID(ctypes.Structure):
    _fields_ = [("d1", wt.DWORD), ("d2", wt.WORD), ("d3", wt.WORD), ("d4", ctypes.c_ubyte * 8)]


class _FILE_INFO(ctypes.Structure):
    _fields_ = [("cbStruct", wt.DWORD), ("pcwszFilePath", wt.LPCWSTR), ("hFile", wt.HANDLE), ("pgKnownSubject", ctypes.c_void_p)]


class _TRUST_DATA(ctypes.Structure):
    _fields_ = [("cbStruct", wt.DWORD), ("pPolicyCallbackData", ctypes.c_void_p), ("pSIPClientData", ctypes.c_void_p),
                ("dwUIChoice", wt.DWORD), ("fdwRevocationChecks", wt.DWORD), ("dwUnionChoice", wt.DWORD),
                ("pFile", ctypes.POINTER(_FILE_INFO)), ("dwStateAction", wt.DWORD), ("hWVTStateData", wt.HANDLE),
                ("pwszURLReference", wt.LPCWSTR), ("dwProvFlags", wt.DWORD), ("dwUIContext", wt.DWORD),
                ("pSignatureSettings", ctypes.c_void_p)]


class _SIGNATURE_INFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("nSignatureState", ctypes.c_int), ("nSignatureType", ctypes.c_int),
                ("dwSignatureInfoAvailability", wt.DWORD), ("dwInfoAvailability", wt.DWORD),
                ("pszDisplayName", wt.LPWSTR), ("cchDisplayName", wt.DWORD), ("pszPublisherName", wt.LPWSTR),
                ("cchPublisherName", wt.DWORD), ("pszMoreInfoURL", wt.LPWSTR), ("cchMoreInfoURL", wt.DWORD),
                ("prgbHash", ctypes.c_void_p), ("cbHash", wt.DWORD), ("fOSBinary", wt.BOOL)]


class _PROVIDER_CERT(ctypes.Structure):     # the start of CRYPT_PROVIDER_CERT
    _fields_ = [("cbStruct", wt.DWORD), ("pCert", ctypes.c_void_p)]


_api = None
_lock = threading.Lock()


def _dlls():
    global _api
    with _lock:
        if _api is None:
            w = ctypes.WinDLL("wintrust", use_last_error=True)
            c = ctypes.WinDLL("crypt32", use_last_error=True)
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            o = ctypes.WinDLL("ole32")
            w.WinVerifyTrust.restype = ctypes.c_long
            w.WinVerifyTrust.argtypes = [wt.HWND, ctypes.POINTER(_GUID), ctypes.POINTER(_TRUST_DATA)]
            w.WTGetSignatureInfo.restype = ctypes.c_long
            w.WTGetSignatureInfo.argtypes = [wt.LPCWSTR, wt.HANDLE, wt.DWORD, ctypes.POINTER(_SIGNATURE_INFO),
                                             ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.HANDLE)]
            w.WTHelperProvDataFromStateData.restype = ctypes.c_void_p
            w.WTHelperProvDataFromStateData.argtypes = [wt.HANDLE]
            w.WTHelperGetProvSignerFromChain.restype = ctypes.c_void_p
            w.WTHelperGetProvSignerFromChain.argtypes = [ctypes.c_void_p, wt.DWORD, wt.BOOL, wt.DWORD]
            w.WTHelperGetProvCertFromChain.restype = ctypes.POINTER(_PROVIDER_CERT)
            w.WTHelperGetProvCertFromChain.argtypes = [ctypes.c_void_p, wt.DWORD]
            c.CertGetNameStringW.restype = wt.DWORD
            c.CertGetNameStringW.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.LPWSTR, wt.DWORD]
            c.CertFreeCertificateContext.argtypes = [ctypes.c_void_p]
            k.CreateFileW.restype = wt.HANDLE
            k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
            k.CloseHandle.argtypes = [wt.HANDLE]
            k.CloseHandle.restype = wt.BOOL
            g = _GUID()
            if o.CLSIDFromString(ctypes.c_wchar_p(_GENERIC_VERIFY_V2), ctypes.byref(g)) != 0:
                raise OSError("bad GUID")
            # WTGetSignatureInfo frees its state with WinVerifyTrust's own close (FreeWVTStateData in PowerShell)
            _api = (w, c, k, g)
    return _api


def _name(cert):
    """X509Certificate2.GetNameInfo(SimpleName, false) of a PCCERT_CONTEXT."""
    _, c, _, _ = _dlls()
    if not cert:
        return ""
    n = c.CertGetNameStringW(cert, _CERT_NAME_SIMPLE_DISPLAY_TYPE, 0, None, None, 0)
    if n <= 1:
        return ""
    buf = ctypes.create_unicode_buffer(n)
    c.CertGetNameStringW(cert, _CERT_NAME_SIMPLE_DISPLAY_TYPE, 0, None, buf, n)
    return buf.value


def _close_state(state):
    """WinVerifyTrust's state data freed (WTD_STATEACTION_CLOSE), as PowerShell's FreeWVTStateData does."""
    if not state:
        return
    w, _, _, g = _dlls()
    d = _TRUST_DATA(cbStruct=ctypes.sizeof(_TRUST_DATA), dwUIChoice=_WTD_UI_NONE, dwUnionChoice=_WTD_CHOICE_FILE,
                    dwStateAction=_WTD_STATEACTION_CLOSE, hWVTStateData=state)
    fi = _FILE_INFO(cbStruct=ctypes.sizeof(_FILE_INFO))
    d.pFile = ctypes.pointer(fi)
    w.WinVerifyTrust(None, ctypes.byref(g), ctypes.byref(d))


def _from_catalog(path):
    """(status, signer) from WTGetSignatureInfo, None when it can't answer; raises OSError when the file can't be
    opened for reading (PowerShell's File.OpenRead threw there)."""
    w, c, k, _ = _dlls()
    h = k.CreateFileW(path, 0x80000000, 0x1, None, 3, 0x80, None)     # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
    if not h or h == _INVALID:
        raise OSError(ctypes.get_last_error(), "can't open " + path)
    info = _SIGNATURE_INFO(cbSize=ctypes.sizeof(_SIGNATURE_INFO))
    cert = ctypes.c_void_p()
    state = wt.HANDLE()
    try:
        hr = w.WTGetSignatureInfo(path, h, _SIF, ctypes.byref(info), ctypes.byref(cert), ctypes.byref(state))
        if hr < 0:
            return None
        err = _STATE_ERR.get(info.nSignatureState, 0x80004005)
        return _STATUS.get(err, "UnknownError"), _name(cert.value)
    finally:
        if state:
            _close_state(state)
        if cert.value:
            c.CertFreeCertificateContext(cert)
        k.CloseHandle(h)


def _from_file(path):
    """(status, signer) from WinVerifyTrust on the file's embedded signature, as PowerShell asks it."""
    w, _, _, g = _dlls()
    fi = _FILE_INFO(cbStruct=ctypes.sizeof(_FILE_INFO), pcwszFilePath=path)
    d = _TRUST_DATA(cbStruct=ctypes.sizeof(_TRUST_DATA), dwUIChoice=_WTD_UI_NONE, fdwRevocationChecks=0,
                    dwUnionChoice=_WTD_CHOICE_FILE, dwStateAction=_WTD_STATEACTION_VERIFY, dwProvFlags=0)
    d.pFile = ctypes.pointer(fi)
    err = w.WinVerifyTrust(None, ctypes.byref(g), ctypes.byref(d)) & 0xFFFFFFFF
    signer = ""
    try:
        if d.hWVTStateData:
            prov = w.WTHelperProvDataFromStateData(d.hWVTStateData)
            if prov:
                sg = w.WTHelperGetProvSignerFromChain(prov, 0, False, 0)
                if sg:
                    pc = w.WTHelperGetProvCertFromChain(sg, 0)
                    if pc:
                        signer = _name(pc.contents.pCert)
    finally:
        d.dwStateAction = _WTD_STATEACTION_CLOSE
        w.WinVerifyTrust(None, ctypes.byref(g), ctypes.byref(d))
    return _STATUS.get(err, "UnknownError"), signer


def check(path):
    """{"st", "signer"} for one file, as Get-AuthenticodeSignature reports it."""
    _dlls()
    try:
        got = _from_catalog(path)
    except OSError:
        return {"st": "", "signer": ""}
    if got is None or got[0] != "Valid":
        got = _from_file(path)
    return {"st": got[0], "signer": got[1]}


def check_many(paths, workers=8):
    """{path: check(path)} for several files at once (the time is Windows' catalog and certificate lookups)."""
    _dlls()                     # a missing API raises here, before any thread
    paths = list(dict.fromkeys(p for p in paths if p))
    if not paths:
        return {}
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(paths)))) as ex:
        return dict(zip(paths, ex.map(check, paths)))
