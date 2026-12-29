# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Environment failures during reproduction are not_attempted and retryable."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

_REF_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REF_ROOT not in sys.path:
    sys.path.insert(0, _REF_ROOT)

from core.context import RunContext, current_run_context  # noqa: E402
from core.cost import record_spend, run_ledger  # noqa: E402
from core.database import init_db  # noqa: E402
from core.environments.static_env import StaticOnlyEnvironment  # noqa: E402
from core.graph_loader import DEFAULT_ROUTE, create_classifier  # noqa: E402
from core.schemas import ReproVerdict  # noqa: E402
from tools.sandbox_tools import note_repro_environment_failure  # noqa: E402


class ReproNotAttemptedTests(unittest.TestCase):
    def test_schema_accepts_not_attempted(self):
        verdict = ReproVerdict(route="not_attempted", reason="g++ not found")
        self.assertEqual(verdict.route, "not_attempted")

    def test_missing_compiler_marks_setup_failure(self):
        ctx = RunContext(jail_dir="/tmp", db_path="", sandbox=SimpleNamespace())
        ctx.active_node = "reproducer"
        tok = current_run_context.set(ctx)
        try:
            note_repro_environment_failure("sh: g++: not found\n", 127)
            self.assertTrue(ctx.repro_setup_failure)
            self.assertIn("127", ctx.repro_setup_reason)
        finally:
            current_run_context.reset(tok)

    def test_timeout_is_not_a_setup_failure(self):
        ctx = RunContext(jail_dir="/tmp", db_path="", sandbox=SimpleNamespace())
        ctx.active_node = "reproducer"
        tok = current_run_context.set(ctx)
        try:
            note_repro_environment_failure("still running", 124, timed_out=True)
            self.assertFalse(ctx.repro_setup_failure)
        finally:
            current_run_context.reset(tok)

    def test_dynamic_setup_failure_rewrites_failed_repro(self):
        db = os.path.join(tempfile.mkdtemp(prefix="mantis_repro_"), "k.db")
        init_db(db)
        classifier = create_classifier("repro_classifier", ["success"])
        ctx = RunContext(
            jail_dir="/tmp",
            db_path=db,
            run_id="r1",
            target_file="/tmp/app",
            sandbox=SimpleNamespace(working_dir="/workspace"),
            repro_setup_failure=True,
            repro_setup_reason="command/interpreter not found or not executable (exit=127)",
        )
        tok = current_run_context.set(ctx)
        try:
            event = asyncio.run(
                classifier._func(
                    SimpleNamespace(
                        state={
                            "verdict": {
                                "route": "failed_repro",
                                "reason": "SETUP FAILURE: no C++ compiler",
                            }
                        }
                    ),
                    None,
                )
            )
        finally:
            current_run_context.reset(tok)
        self.assertEqual(event.actions.route, DEFAULT_ROUTE)
        self.assertTrue(ctx.repro_retry_eligible)

    def test_static_only_skip_is_not_queued_for_resume(self):
        classifier = create_classifier("repro_classifier", ["success"])
        ctx = RunContext(
            jail_dir="/tmp",
            db_path="",
            sandbox=StaticOnlyEnvironment(target_path="/tmp"),
        )
        tok = current_run_context.set(ctx)
        try:
            event = asyncio.run(
                classifier._func(
                    SimpleNamespace(
                        state={
                            "verdict": {
                                "route": "not_attempted",
                                "reason": "Skipped dynamic reproduction in static-only sandbox mode.",
                            }
                        }
                    ),
                    None,
                )
            )
        finally:
            current_run_context.reset(tok)
        self.assertEqual(event.actions.route, DEFAULT_ROUTE)
        self.assertFalse(ctx.repro_retry_eligible)

    def test_ledger_keeps_repro_not_attempted(self):
        tmp = tempfile.mkdtemp(prefix="mantis_repro_ledger_")
        db = os.path.join(tmp, "k.db")
        init_db(db)
        target = os.path.join(tmp, "expand.cpp")
        record_spend(
            db,
            "r-repro",
            target,
            "cross-functional",
            tokens=10,
            metadata={"failed": True, "repro_not_attempted": True},
        )
        ledger = run_ledger(db, "r-repro")
        self.assertEqual(len(ledger), 1)
        row = next(iter(ledger.values()))
        self.assertTrue(row["failed"])
        self.assertTrue(row["repro_not_attempted"])


if __name__ == "__main__":
    unittest.main()
