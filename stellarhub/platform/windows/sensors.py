"""Windows: telemetry's Sampler keeps its own readers (PDH, NVML, ADL, LibreHardwareMonitor, the battery IOCTL,
wlanapi), unchanged: nothing to add here (base.sensors). Owner: WP-B."""
NATIVE = True


def read():
    return {}
