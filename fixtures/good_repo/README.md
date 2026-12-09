# good_repo fixture

A tiny, fully-green repository used by the demo's **success** scenario.

- `src/main.py` — the subject code (`add` is correct).
- `tests/test_main.py` — five tests, all passing.
- `test_report.json` — `{"failures": 0, "total": 5}`, matching the suite.
- `manifest.json` — the delivered file list.

`TestReportPredicate` reads `test_report.json`; the demo attaches it as evidence
and delivers the repo with the manifest hash.
