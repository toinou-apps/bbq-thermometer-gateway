"""The thermometer logic, copied byte for byte from the Raspberry Pi gateway (bbq/).

Every module here except this file is an exact copy of the file with the
same name in bbq/; tests_ha/test_core_copy.py fails if they differ. Fix a bug
in bbq/ first, then copy the file here again.

store.py (SQLite) is used only as the cook-history archive, on its own
thread (archive.py). The copied Device works on memstore.py, which has the
same methods and keeps everything in memory.
"""

PROBE_COUNT = 4
