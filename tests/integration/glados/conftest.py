"""Shared fixtures for the glados integration suite.

``weaver`` is defined inside ``test_flatten.py`` (S1b built it for the flatten cases) and re-exported here so
other suites in this directory can take it as a parameter without importing their neighbour's test module —
importing a fixture into a test module shadows it in every test signature, which is not a thing to argue with
a linter over eight times.
"""

from tests.integration.glados.test_flatten import weaver  # noqa: F401  (re-exported as a fixture)
