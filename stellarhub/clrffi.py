"""pythonnet's start without pycparser.

pythonnet loads .NET through clr_loader, whose module clr_loader.ffi declares the functions of its helper DLL to cffi
as C source (ffi.cdef). cffi parses that source with pycparser at every start: on a 2-core m3-6Y30 importing pycparser
and parsing took 0.6-1.4 s of the start, pure Python on the prefetch thread, holding the GIL the main thread needs for
its own start work. tools/make_clr_ffi.py parses the same declarations once, when StellarHub is built, into
_clr_ffi.py (cffi's own "out-of-line ABI" form, which cffi reads without pycparser).

install() puts a finder in front of the import system for that one module. clr_loader.ffi's own code still runs, as
it is, with one difference: its `import cffi` gets a stand-in whose FFI() collects the declarations (cdef) instead of
parsing them. The first time anything else of that FFI is used, the declarations are compared with the ones
_clr_ffi.py was made from (SHA-256 of the exact text): the same, the prebuilt FFI answers; different (clr_loader or
cffi updated without running the tool again), unreadable, or anything unexpected, a real cffi.FFI parses them, as
before. Nothing else of the import changes: on any error the module is loaded the usual way."""
import builtins
import hashlib
import sys
import threading

NAME = "clr_loader.ffi"
_installed = []
_lock = threading.Lock()
used = {"prebuilt": None}  # True: the prebuilt declarations answered; False: they were parsed (for the log and tests)


def digest(defs):
    return hashlib.sha256("\0".join(defs).encode("utf-8")).hexdigest()


def declarations():
    """clr_loader's declarations, in the order clr_loader.ffi gives them to cffi (for the tool and the tests)."""
    from clr_loader.ffi import hostfxr, mono, netfx
    return list(hostfxr.cdef) + list(mono.cdef) + list(netfx.cdef)


def _prebuilt(defs):
    """The prebuilt FFI if `defs` are exactly what it was made from, else None."""
    try:
        from . import _clr_ffi
        if digest(defs) != _clr_ffi.SOURCE_SHA256:
            return None
        return _clr_ffi.build()
    except Exception:  # noqa: BLE001  a missing or stale file, a cffi that reads it no more: parse as before
        return None


class LazyFFI:
    """Stands in for cffi.FFI() inside clr_loader.ffi (see the module's notes)."""

    def __init__(self, *args, **kwargs):
        self._args, self._kwargs = args, kwargs
        self._defs = []
        self._ffi = None
        self._lock = threading.Lock()

    def cdef(self, csource, *args, **kwargs):
        if args or kwargs or self._ffi is not None:  # anything but the plain form clr_loader uses: the real thing
            return self._real().cdef(csource, *args, **kwargs)
        self._defs.append(csource)
        return None

    def _real(self):
        with self._lock:
            if self._ffi is None:
                ffi = None if (self._args or self._kwargs) else _prebuilt(self._defs)
                used["prebuilt"] = ffi is not None
                if ffi is None:
                    import cffi
                    ffi = cffi.FFI(*self._args, **self._kwargs)
                    for d in self._defs:
                        ffi.cdef(d)
                self._ffi = ffi
            return self._ffi

    def __getattr__(self, name):
        if name.startswith("__") or name in ("_args", "_kwargs", "_defs", "_ffi", "_lock"):
            raise AttributeError(name)
        return getattr(self._real(), name)


class _CffiStandIn:
    """What `import cffi` gives clr_loader.ffi's code: only FFI differs from the real module."""
    FFI = LazyFFI

    def __getattr__(self, name):
        import cffi
        return getattr(cffi, name)


class _Loader:
    def __init__(self, orig):
        self.orig = orig

    def create_module(self, spec):
        create = getattr(self.orig, "create_module", None)
        return create(spec) if create is not None else None

    def exec_module(self, module):
        real_import = builtins.__import__
        stand_in = _CffiStandIn()

        def imp(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "cffi" and level == 0:
                return stand_in
            return real_import(name, globals, locals, fromlist, level)
        ns = module.__dict__
        own = dict(builtins.__dict__)
        own["__import__"] = imp
        try:
            ns["__builtins__"] = own  # only this module's code sees the stand-in; no global is touched
            self.orig.exec_module(module)
            ns["__builtins__"] = builtins
            if not isinstance(ns.get("ffi"), LazyFFI):
                raise ImportError("clr_loader.ffi changed: no ffi made through cffi.FFI()")
            return
        except Exception as e:  # noqa: BLE001
            print("[clrffi] the usual import instead:", e, flush=True)
        for k in [k for k in ns if not (k.startswith("__") and k.endswith("__"))]:
            ns.pop(k, None)
        ns["__builtins__"] = builtins
        self.orig.exec_module(module)

    def __getattr__(self, name):  # anything else a loader is asked (get_code, is_package, resources...) is the original's
        return getattr(self.orig, name)


class _Finder:
    def find_spec(self, fullname, path=None, target=None):
        if fullname != NAME:
            return None
        for f in sys.meta_path:
            if f is self or not hasattr(f, "find_spec"):
                continue
            spec = f.find_spec(fullname, path, target)
            if spec is not None:
                break
        else:
            return None
        if spec.loader is None or not hasattr(spec.loader, "exec_module"):
            return spec
        spec.loader = _Loader(spec.loader)
        return spec


def install():
    """Once, before pythonnet loads (startup.prefetch, dotnet.load). False when clr_loader.ffi is already loaded."""
    with _lock:
        if _installed:
            return True
        if NAME in sys.modules:
            return False
        finder = _Finder()
        sys.meta_path.insert(0, finder)
        _installed.append(finder)
        return True
