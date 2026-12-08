"""macOS and Linux (shared): one StellarHub per session (flock) (base.instance).
Skeleton from WP-0; owner: WP-A."""
from ..base import todo

claim = todo("posix.instance.claim", "WP-A")
exists = todo("posix.instance.exists", "WP-A")
session_id = todo("posix.instance.session_id", "WP-A")

__all__ = ['claim', 'exists', 'session_id']
