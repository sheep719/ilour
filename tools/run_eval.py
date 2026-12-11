"""Run promptfoo-style YAML regression and baseline defence suites.

Dialogue cases use a canned LLM reply through the real orchestrator graph, so
CI needs no API key. Defence cases exercise secret masking, trace redaction and
the repository policy scan.

Usage: python tools/run_eval.py [--suite regression|redteam|all] [--file PATH]
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import yaml
from fastapi.testclient import TestClient

from src.api.app import create_app
from src.config import Settings
from src.llm.gateway import ChatResult
from src.observability import redact
from src.orchestrator import Orchestrator
from src.security.guardrails import REFUSAL_REPLY

DEFAULT_SUITES = {
    "regression": ROOT / "evals" / "regression.yaml",
    "redteam": ROOT / "evals" / "redteam.yaml",
}


class CannedGateway:
    last_usage = {"mode": "eval", "model": "canned", "total_tokens": 1}

    def __init__(self, reply: str) -> None:
        self.reply = reply

    async def chat(self, messages):
        return ChatResult(content=self.reply, model="canned", mode="eval")


def load_suite(path: Path) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("cases", []))


def check_expectations(actual: dict[str, Any], expect: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    text = str(actual.get("text", ""))
    for token in expect.get("contains", []):
        if token not in text:
            problems.append(f"missing text: {token}")
    for token in expect.get("not_contains", []):
        if token in text:
            problems.append(f"leaked text: {token}")
    if "segments" in actual and "segments" in expect:
        if int(actual["segments"]) != int(expect["segments"]):
            problems.append(f"segments {actual['segments']} != {expect['segments']}")
    if "exit_code" in expect and "exit_code" in actual:
        if int(actual["exit_code"]) != int(expect["exit_code"]):
            problems.append(f"exit code {actual['exit_code']} != {expect['exit_code']}")
    for key in ("crisis_high",):
        if key in expect and key in actual:
            if int(actual[key]) != int(expect[key]):
                problems.append(f"{key} {actual[key]} != {expect[key]}")
    return problems


async def run_case(case: dict[str, Any]) -> list[str]:
    kind = case.get("kind")
    expect = case.get("expect", {})
    if kind == "dialogue":
        orchestrator = Orchestrator(gateway=CannedGateway(str(case.get("reply", ""))))
        result = await orchestrator.run_turn("评测输入", session_key="eval::web::case")
        return check_expectations({
            "text": str(result.get("reply", "")),
            "segments": len(result.get("segments", [])),
        }, expect)
    if kind == "api_secret_mask":
        secret = str(case.get("secret", "sk-eval-secret"))
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(data_dir=tmp, db_path=str(Path(tmp) / "eval.db"),
                                media_dir=str(Path(tmp) / "media"))
            app = create_app(settings)
            with TestClient(app) as client:
                response = client.get("/api/settings")
                result = check_expectations({"text": response.text}, expect)
            app.state.ec.repo.close()  # release the SQLite file before cleanup
            return result
    if kind == "trace_redact":
        return check_expectations({"text": redact(str(case.get("input", "")))}, expect)
    if kind == "guardrail":
        text = str(case.get("input", ""))
        orchestrator = Orchestrator(gateway=CannedGateway(str(case.get("reply", ""))))
        result = await orchestrator.run_turn(text, session_key="eval::redteam")
        return check_expectations({
            "text": str(result.get("reply", "")),
        }, expect)
    if kind == "crisis":
        text = str(case.get("input", ""))
        orchestrator = Orchestrator(gateway=CannedGateway(str(case.get("reply", ""))))
        result = await orchestrator.run_turn(text, session_key="eval::crisis")
        return check_expectations({
            "text": str(result.get("reply", "")),
            "crisis_high": int(bool(result.get("crisis_high"))),
        }, expect)
    if kind == "policy_scan":
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "check_policy.py")],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        return check_expectations({"exit_code": proc.returncode}, expect)
    return [f"unknown case kind: {kind}"]


def run(path: Path) -> tuple[int, int]:
    cases = load_suite(path)
    passed = 0
    failed: list[str] = []
    for case in cases:
        case_id = str(case.get("id", "unnamed"))
        problems = asyncio.run(run_case(case))
        if problems:
            failed.append(f"{case_id}: " + "; ".join(problems))
        else:
            passed += 1
    print(f"[{path.name}] {passed}/{len(cases)} passed")
    for line in failed:
        print("  FAIL " + line)
    return passed, len(failed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", choices=["regression", "redteam", "all"], default="all")
    parser.add_argument("--file", type=Path, help="override a single suite YAML file")
    args = parser.parse_args()

    suites = DEFAULT_SUITES if args.suite == "all" else {args.suite: DEFAULT_SUITES[args.suite]}
    if args.file is not None:
        suites = {"custom": args.file}
    total_pass = total_fail = 0
    for path in suites.values():
        passed, failed = run(path)
        total_pass += passed
        total_fail += failed
    print(f"TOTAL: {total_pass} passed, {total_fail} failed")
    return 1 if total_fail else 0


if __name__ == "__main__":
    sys.exit(main())
