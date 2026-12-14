# essentia ships no type stubs and builds its algorithms at import time:
# these cover only what tag_track.py uses.

class _Log:
    infoActive: bool
    warningActive: bool

log: _Log
