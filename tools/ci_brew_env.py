"""CI diagnosis (temporary): which variable of the package layer's environment (platform/posix/packages._env) makes
Homebrew refuse a trusted third-party tap's formula. Prints how many times shci-test is listed with the layer's
environment, with the runner's, and with the layer's minus each variable it changes."""
import os
import subprocess

from stellarhub.platform.posix import packages as P

brew = P.which("brew")
print("brew:", brew)


def count(env):
    r = subprocess.run([brew, "outdated", "--json=v2", "--greedy-auto-updates"], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, env=env, start_new_session=True)
    return r.stdout.count("shci-test"), r.stderr.strip()[-300:]


base = dict(os.environ)
layer = P._env()
changed = sorted(k for k in layer if base.get(k) != layer[k])
print("changed:", {k: (base.get(k), layer[k]) for k in changed})
print("runner env:", count(base))
print("layer env:", count(layer))
for k in changed:
    e = dict(layer)
    if k in base:
        e[k] = base[k]
    else:
        e.pop(k)
    print(f"layer env without {k}:", count(e))
