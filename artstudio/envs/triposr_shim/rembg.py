"""Stand-in for ``rembg``: TripoSR imports it at start, but the studio removes backgrounds itself, so the package (and
its separate model download) is not needed."""


def remove(*_a, **_k):
    raise RuntimeError("Background removal is done by the studio before TripoSR runs")


def new_session(*_a, **_k):
    return None
