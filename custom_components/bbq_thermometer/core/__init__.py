"""The thermometer logic, copied byte for byte from the Raspberry Pi gateway (bbq/).

Every module here except this file and store.py is an exact copy of the file
with the same name in bbq/; tests_ha/test_core_copy.py fails if they differ.
Fix a bug in bbq/ first, then copy the file here again.

store.py is the only part written for Home Assistant: the same methods as
bbq/store.py, kept in a JSON document instead of SQLite.
"""

PROBE_COUNT = 4
