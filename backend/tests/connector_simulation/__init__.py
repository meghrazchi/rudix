"""Simulated services for every connector, and one suite that runs all of them.

``wire``       the pretend internet: every httpx request ends here, checked against rules
``oauth``      a strict sign-in server
``service``    base of a simulated service: accounts, paging tokens, expected items
``world``      database, encrypted credentials, setup, sync engine, ingestion
``providers``  one module per connector, written from the provider's API documentation
``coverage``   the table in ``docs/connectors/TEST_COVERAGE.md``

A connector without a module in ``providers`` fails the suite.
"""
