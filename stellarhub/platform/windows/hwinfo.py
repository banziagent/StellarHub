"""Windows: the PC's raw facts (base.hwinfo), read the way engine/system.py reads them today (WMI in process, PowerShell
as the fallback). When WP-B moves the reading out of system.py, the code comes here. Owner: WP-B."""
import os


def query():
    from ...engine import system
    return system._query()


def displays():
    from ...engine import system
    return system.displays()


def cpu_name():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip() or None
    except OSError:
        return None


def sys_drive():
    return os.environ.get("SystemDrive", "C:").rstrip("\\") + "\\"
