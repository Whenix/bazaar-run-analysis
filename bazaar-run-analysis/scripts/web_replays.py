"""Read the bundled battle replays in a locally archived BazaarPlusPlus run."""

import gzip
from pathlib import Path
import zlib

import bpp_choices

REPLAY_ERRORS = (OSError, EOFError, ValueError, IndexError, KeyError, TypeError, zlib.error, bpp_choices.msgpack.UnpackException)


def read_web_replays(directory, rid):
    if Path(rid).name != rid:
        return {}
    try:
        with gzip.open(directory / (rid + ".msgpack.gz"), "rb") as stream:
            bundle = bpp_choices.msgpack.unpackb(stream.read(), raw=False, strict_map_key=False)
        if bundle[0] == 6 and bundle[1] == rid:
            return {b[0]: b[4] for b in bundle[5] if len(b) > 4 and b[4] and len(b[4]) > 2}
    except REPLAY_ERRORS:
        pass
    return {}
