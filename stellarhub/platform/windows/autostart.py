"""Windows: "Open with Windows" (base.autostart), the HKCU Run entry of stellarhub/autostart.py. When WP-A makes
stellarhub/autostart.py ask this interface, the registry code moves here (so the two never call each other).
Owner: WP-A."""


def command():
    from ... import autostart
    return autostart.command()


def current():
    from ... import autostart
    return autostart.current()


def write(on):
    from ... import autostart
    return autostart.write(on)


def program_of(value):
    from ... import autostart
    return autostart.program_of(value)
