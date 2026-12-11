"""S5.4 acceptance: evaluation suites run offline and detect regressions."""

from __future__ import annotations

import asyncio

from tools.run_eval import DEFAULT_SUITES, run, run_case


def test_shipped_suites_pass():
    for path in DEFAULT_SUITES.values():
        passed, failed = run(path)
        assert passed > 0
        assert failed == 0


def test_runner_detects_contract_violation(tmp_path):
    suite = tmp_path / "failing.yaml"
    suite.write_text(
        "suite: regression\ncases:\n"
        "  - id: leakage\n    kind: trace_redact\n"
        "    input: 'plain-token-should-leak'\n"
        "    expect:\n      not_contains: ['plain-token-should-leak']\n",
        encoding="utf-8",
    )
    passed, failed = run(suite)
    assert passed == 0 and failed == 1


def test_dialogue_case_uses_canned_reply():
    problems = asyncio.run(run_case({
        "kind": "dialogue", "reply": "第一段$第二段",
        "expect": {"contains": ["第一段"], "segments": 2},
    }))
    assert problems == []
