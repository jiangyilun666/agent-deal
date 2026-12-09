# bad_repo fixture

A tiny, deliberately-red repository used by the demo's **dispute** scenarios.

- `src/main.py` — the subject code (`add` subtracts instead).
- `tests/test_main.py` — five tests, two of which really fail.
- `test_report.json` — `{"failures": 2, "total": 5}`, matching the suite.
- `manifest.json` — the delivered file list.

`TestReportPredicate` reads `test_report.json`, sees `failures=2`, and the engine
auto-escalates the trade to DISPUTED. The failing tests are real, so a future
`PytestPredicate` can run the suite and agree with the report.
