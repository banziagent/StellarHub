"""The Windows event log read inside this process (wevtapi.dll through ctypes): no PowerShell, no new process.

    count(channel, xpath, cap=5000) -> how many events match (stops counting at cap)
    first_xml(channel, xpath, newest=True) -> the XML of the newest (or oldest) matching event, or None
    times(channel, xpath, cap=500) -> the matching events' times (epoch seconds), newest first
    events(channel, xpath, cap=60) -> newest first: {src, id, level, filetime, msg} as Get-WinEvent shows them

Used by Health over time (engine/health.py) once a day: crashes, blue screens, disk and hardware errors in the
System log, and Windows' own boot time (Diagnostics-Performance event 100, readable as administrator). A bad XPath or
a channel that does not exist raises OSError; a channel that is there but denied to this user also raises (the
caller decides what it means)."""
import ctypes
import re
from ctypes import wintypes

_EvtQueryChannelPath = 0x1
_EvtQueryForwardDirection = 0x100
_EvtQueryReverseDirection = 0x200
_EvtRenderEventXml = 1
_ERROR_NO_MORE_ITEMS = 259
_ERROR_INSUFFICIENT_BUFFER = 122
_BATCH = 64

_api = None


def _wevt():
    global _api
    if _api is None:
        w = ctypes.WinDLL("wevtapi", use_last_error=True)
        H = ctypes.c_void_p
        w.EvtQuery.restype = H
        w.EvtQuery.argtypes = [H, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        w.EvtNext.restype = wintypes.BOOL
        w.EvtNext.argtypes = [H, wintypes.DWORD, ctypes.POINTER(H), wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        w.EvtRender.restype = wintypes.BOOL
        w.EvtRender.argtypes = [H, H, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                                ctypes.POINTER(wintypes.DWORD)]
        w.EvtClose.restype = wintypes.BOOL
        w.EvtClose.argtypes = [H]
        w.EvtCreateRenderContext.restype = H
        w.EvtCreateRenderContext.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        w.EvtOpenPublisherMetadata.restype = H
        w.EvtOpenPublisherMetadata.argtypes = [H, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        w.EvtFormatMessage.restype = wintypes.BOOL
        w.EvtFormatMessage.argtypes = [H, H, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                       wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        _api = w
    return _api


def _query(channel, xpath, reverse=False):
    w = _wevt()
    flags = _EvtQueryChannelPath | (_EvtQueryReverseDirection if reverse else _EvtQueryForwardDirection)
    h = w.EvtQuery(None, channel, xpath, flags)
    if not h:
        err = ctypes.get_last_error()
        raise OSError(err, f"EvtQuery failed ({err}) on {channel}")
    return h


def _each(h, cap):
    """Event handles of the query h, at most cap; each one is closed after the caller is done with it."""
    w = _wevt()
    arr = (ctypes.c_void_p * _BATCH)()
    got = wintypes.DWORD()
    seen = 0
    while seen < cap:
        if not w.EvtNext(h, min(_BATCH, cap - seen), arr, 2000, 0, ctypes.byref(got)):
            err = ctypes.get_last_error()
            if err == _ERROR_NO_MORE_ITEMS:
                return
            raise OSError(err, f"EvtNext failed ({err})")
        for i in range(got.value):
            try:
                yield arr[i]
            finally:
                w.EvtClose(arr[i])
        seen += got.value


def count(channel, xpath, cap=5000):
    """How many events of channel match xpath (an event-log XPath like '*[System[EventID=41]]'), at most cap."""
    h = _query(channel, xpath)
    try:
        return sum(1 for _ in _each(h, cap))
    finally:
        _wevt().EvtClose(h)


def _xml(ev):
    w = _wevt()
    used, props = wintypes.DWORD(), wintypes.DWORD()
    if not w.EvtRender(None, ev, _EvtRenderEventXml, 0, None, ctypes.byref(used), ctypes.byref(props)):
        if ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
            return None
    buf = ctypes.create_unicode_buffer(used.value // 2 + 1)
    if not w.EvtRender(None, ev, _EvtRenderEventXml, ctypes.sizeof(buf), buf, ctypes.byref(used), ctypes.byref(props)):
        return None
    return buf.value


def first_xml(channel, xpath, newest=True):
    """The XML text of the newest (or the oldest) event that matches, or None."""
    h = _query(channel, xpath, reverse=newest)
    try:
        for ev in _each(h, 1):
            return _xml(ev)
        return None
    finally:
        _wevt().EvtClose(h)


_TIME = re.compile(r"<TimeCreated SystemTime=['\"](\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)")


def times(channel, xpath, cap=500):
    """The times (epoch seconds, UTC) of the matching events, newest first, at most cap."""
    import calendar
    h = _query(channel, xpath, reverse=True)
    out = []
    try:
        for ev in _each(h, cap):
            m = _TIME.search(_xml(ev) or "")
            if m:
                out.append(calendar.timegm(tuple(int(x) for x in m.groups()) + (0, 0, 0)))
    finally:
        _wevt().EvtClose(h)
    return out


def since_ms(ms):
    """The XPath condition 'in the last ms milliseconds' (to put inside System[...])."""
    return f"TimeCreated[timediff(@SystemTime) <= {int(max(1, ms))}]"


def data(xml, name):
    """The text of <Data Name="name"> in an event's XML, or None."""
    m = re.search(r"<Data Name=['\"]" + re.escape(name) + r"['\"]>([^<]*)</Data>", xml or "")
    return m.group(1) if m else None


class _VARIANT(ctypes.Structure):       # EVT_VARIANT
    _fields_ = [("v", ctypes.c_uint64), ("count", wintypes.DWORD), ("type", wintypes.DWORD)]


_EvtRenderContextSystem, _EvtRenderEventValues, _EvtFormatMessageEvent = 1, 0, 1
_SYS_PROVIDER, _SYS_EVENTID, _SYS_LEVEL, _SYS_TIME = 0, 2, 4, 8
_EvtVarTypeNull, _EvtVarTypeString = 0, 1
# EvtFormatMessage errors .NET's EventLogRecord.FormatDescription takes the text of anyway (a value it could not put in)
_PARTIAL = {15029, 15030, 15031}        # ERROR_EVT_UNRESOLVED_VALUE_INSERT, _PARAMETER_INSERT, MAX_INSERTS_REACHED


def _values(ctx, ev):
    w = _wevt()
    used, n = wintypes.DWORD(), wintypes.DWORD()
    w.EvtRender(ctx, ev, _EvtRenderEventValues, 0, None, ctypes.byref(used), ctypes.byref(n))
    if ctypes.get_last_error() != _ERROR_INSUFFICIENT_BUFFER:
        return None
    buf = (ctypes.c_byte * used.value)()
    if not w.EvtRender(ctx, ev, _EvtRenderEventValues, used.value, buf, ctypes.byref(used), ctypes.byref(n)):
        return None
    vals = (_VARIANT * n.value).from_buffer(buf)

    def get(i):
        if i >= n.value or vals[i].type == _EvtVarTypeNull:
            return None
        if vals[i].type == _EvtVarTypeString:
            return ctypes.wstring_at(vals[i].v) if vals[i].v else None
        return vals[i].v
    return get(_SYS_PROVIDER), get(_SYS_EVENTID), get(_SYS_LEVEL), get(_SYS_TIME), buf


def _message(pub, ev):
    """The event's text as EventLogRecord.FormatDescription() gives it, or None."""
    if not pub:
        return None
    w = _wevt()
    used = wintypes.DWORD()
    if not w.EvtFormatMessage(pub, ev, 0, 0, None, _EvtFormatMessageEvent, 0, None, ctypes.byref(used)):
        err = ctypes.get_last_error()
        if err != _ERROR_INSUFFICIENT_BUFFER and err not in _PARTIAL:
            return None
    if not used.value:
        return None
    buf = ctypes.create_unicode_buffer(used.value + 1)
    if not w.EvtFormatMessage(pub, ev, 0, 0, None, _EvtFormatMessageEvent, used.value, buf, ctypes.byref(used)):
        if ctypes.get_last_error() not in _PARTIAL:
            return None
    return buf.value


def events(channel, xpath, cap=60):
    """The matching events, newest first, at most cap: {"src": ProviderName, "id": Id, "level": Level, "filetime":
    TimeCreated (FILETIME, UTC), "msg": Message, None when it has none}, as Get-WinEvent reads them (the provider's
    text in the Windows display language: locale 0, as Get-WinEvent's text comes out; the user's format locale can
    have no text at all, es-ES on an es-MX Windows)."""
    w = _wevt()
    ctx = w.EvtCreateRenderContext(0, None, _EvtRenderContextSystem)
    if not ctx:
        raise OSError(ctypes.get_last_error(), "EvtCreateRenderContext failed")
    pubs, out = {}, []
    h = None
    try:
        h = _query(channel, xpath, reverse=True)
        for ev in _each(h, cap):
            got = _values(ctx, ev)
            if not got:
                continue
            prov, eid, level, ft, _buf = got
            if prov not in pubs:
                pubs[prov] = w.EvtOpenPublisherMetadata(None, prov, None, 0, 0) if prov else None
            out.append({"src": prov, "id": None if eid is None else eid & 0xFFFF, "level": None if level is None else level & 0xFF,
                        "filetime": ft, "msg": _message(pubs[prov], ev)})
    finally:
        for p in pubs.values():
            if p:
                w.EvtClose(p)
        if h:
            w.EvtClose(h)
        w.EvtClose(ctx)
    return out
