"""Windows: one StellarHub per session (base.instance), the named mutex of stellarhub/instance.py. Owner: WP-A."""


def claim(wait=0.0):
    from ... import instance
    return instance.claim_single_instance(wait)


def exists():
    from ... import instance
    return instance.mutex_exists()


def session_id(pid=None):
    from ... import instance
    return instance.session_id(pid)
