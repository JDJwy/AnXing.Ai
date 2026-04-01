from __future__ import annotations

import json

from core.rag.eval import _load_cases_from_file


def test_load_cases_from_file(tmp_path) -> None:
    cases_path = tmp_path / "cases.json"
    cases_path.write_text(
        json.dumps(
            [
                {
                    "query": "find sql injection",
                    "expected_paths": ["/workspace/a.py"],
                    "case_type": "security:sql_injection",
                },
                {
                    "query": "route handler auth",
                    "expected_paths": ["/workspace/b.py", "/workspace/c.py"],
                    "case_type": "chain",
                },
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    cases = _load_cases_from_file(str(cases_path))
    assert len(cases) == 2
    assert cases[0].query == "find sql injection"
    assert "/workspace/a.py" in cases[0].expected_paths
