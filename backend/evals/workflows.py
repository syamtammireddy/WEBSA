import asyncio
import json
import time
import unittest
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.ai.orchestrator import AIOrchestrator
from app.ai.providers import AIResponse
from app.ai.rule_planner import build_rule_based_plan
from app.core import amazon
from app.database.models import TestRun, TestStepResult
from app.database.session import async_session_maker
from app.main import app


EVAL_DIR = Path(__file__).resolve().parent
SAMPLE_PATH = EVAL_DIR.parents[1] / "samples" / "workflows.json"


class FixtureHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


class EvalWorkflows(unittest.TestCase):
    browser = "chromium"

    @classmethod
    def setUpClass(cls):
        cls.samples = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
        handler = partial(FixtureHandler, directory=str(EVAL_DIR / "fixtures"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.addClassCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)
        cls.catalog_url = f"http://127.0.0.1:{server.server_port}/Catalog.html"
        cls.client = cls.enterClassContext(TestClient(app))

    def test_rule_plans_match_sample_workflows(self):
        for case in self.samples:
            if case["planner"] != "rules":
                continue
            with self.subTest(workflow=case["name"]):
                steps = build_rule_based_plan(case["prompt"], case.get("base_url"))
                self.assertEqual(
                    [step.model_dump(mode="json", exclude_none=True) for step in steps],
                    case["expected_plan_shape"],
                )

    def test_provider_fallback_and_cache(self):
        case = next(case for case in self.samples if case["planner"] == "cloud")
        gemini = AsyncMock()
        gemini.generate.return_value = AIResponse(
            provider="gemini",
            model="eval-stub",
            raw_text=json.dumps([{"action": "open_url", "value": "https://example.test"}]),
        )
        openai = AsyncMock()
        openai.generate.return_value = AIResponse(
            provider="openai",
            model="eval-stub",
            raw_text=json.dumps({"steps": case["expected_plan_shape"]}),
        )

        async def plan_twice():
            with patch("app.ai.orchestrator.provider_for_name", {"gemini": gemini, "openai": openai}.__getitem__):
                async with async_session_maker() as db:
                    first_steps, first_meta = await AIOrchestrator(db).plan_steps(case["prompt"], None)
                async with async_session_maker() as db:
                    cached_steps, cached_meta = await AIOrchestrator(db).plan_steps(case["prompt"], None)
            self.assertEqual(
                [step.model_dump(mode="json", exclude_none=True) for step in first_steps],
                case["expected_plan_shape"],
            )
            self.assertEqual(first_steps, cached_steps)
            self.assertEqual(first_meta, {"provider": "openai", "model": "eval-stub", "cache_hit": False})
            self.assertEqual(cached_meta, {**first_meta, "cache_hit": True})

        asyncio.run(plan_twice())
        gemini.generate.assert_awaited_once()
        openai.generate.assert_awaited_once()

    def test_search_assertion_and_report_evidence(self):
        result = self.run_workflow(f'Open {self.catalog_url}, search plum notebook, then verify text "Plum notebook in stock"')
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(
            [step["action"] for step in result["steps"]],
            ["open_url", "search", "verify_text"],
        )
        self.assertEqual((result["total_steps"], result["passed_steps"], result["failed_steps"]), (3, 3, 0))
        self.assert_evidence(result)

    def test_missing_text_fails_assertion(self):
        result = self.run_workflow('Search plum notebook, then verify text "Out of stock"', base_url=self.catalog_url)
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual((result["passed_steps"], result["failed_steps"]), (2, 1))
        failed = result["steps"][-1]
        self.assertEqual((failed["action"], failed["status"]), ("verify_text", "failed"))
        self.assertIn("Out of stock", failed["message"])
        self.assert_evidence(result)

    def test_http_error_stops_workflow(self):
        missing_url = self.catalog_url.replace("Catalog.html", "missing.html")
        result = self.run_workflow('Open the catalog and verify text "Catalog"', base_url=missing_url)
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual((result["total_steps"], result["passed_steps"], result["failed_steps"]), (2, 0, 1))
        self.assertEqual(len(result["steps"]), 1)
        self.assertIn("HTTP 404", result["steps"][0]["message"])

    def test_unsupported_verification_fails_planning(self):
        result = self.run_workflow(
            "Open the catalog, then verify the product badge",
            base_url=self.catalog_url,
        )
        self.assertEqual(result["status"], "failed", result)
        self.assertEqual(result["steps"], [])
        self.assertIn("No AI provider produced a valid plan", result["error_message"])

    def test_assertion_text_does_not_add_actions(self):
        steps = build_rule_based_plan('Open the catalog and verify text "Search catalog"', self.catalog_url)
        self.assertEqual([step.action.value for step in steps], ["open_url", "verify_text"])
        self.assertEqual(steps[-1].value, "Search catalog")

    def test_evidence_failure_does_not_retry_browser_action(self):
        with patch("app.automation.engine.PlaywrightEngine._screenshot", side_effect=OSError("Fixture storage error")) as screenshot:
            result = self.run_workflow(f"Open {self.catalog_url}", max_retries=1)
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["passed_steps"], 1)
        self.assertIsNone(result["steps"][0]["screenshot_url"])
        screenshot.assert_awaited_once()

    def test_api_rejects_non_amazon_workflows(self):
        cases = [
            {"prompt": "Open Make My Trip search flights from Hubli to Goa"},
            {"prompt": "Open the Make My Trip flights page"},
            {"prompt": "Go to another retailer and search for headphones"},
            {"prompt": "Search on another retailer for headphones"},
            {"prompt": "Open https://www.amazon.in.example.test and search for headphones"},
            {"prompt": "Search Amazon for notebooks", "base_url": self.catalog_url},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                response = self.client.post("/api/tests/run", json=payload)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn("Amazon", response.json()["detail"][0]["msg"])

    def test_history_lists_old_amazon_runs_without_showing_other_sites(self):
        now = datetime.now(timezone.utc)
        old_amazon = TestRun(id="old-amazon", prompt="Search Amazon for shoes", status="passed", created_at=now)
        old_amazon.steps.append(
            TestStepResult(
                step_index=1,
                action="open_url",
                value=amazon.DEFAULT_URL,
                status="passed",
                started_at=now,
                ended_at=now,
            )
        )
        old_other = TestRun(
            id="old-other",
            prompt="Open another retailer",
            base_url="https://example.test",
            status="failed",
            created_at=now,
        )

        async def store_legacy_runs():
            async with async_session_maker() as db:
                db.add_all([old_amazon, old_other])
                await db.commit()

        asyncio.run(store_legacy_runs())
        history = self.client.get("/api/tests?limit=1")
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual([run["id"] for run in history.json()], ["old-amazon"])
        self.assertEqual(self.client.get("/api/tests/old-other").status_code, 200)

    def run_workflow(self, prompt, base_url=None, max_retries=0):
        fixture_origin = self.catalog_url.removesuffix("Catalog.html")
        validate_url = amazon.is_amazon_url

        def allow_fixture(value):
            return (isinstance(value, str) and value.startswith(fixture_origin)) or validate_url(value)

        with patch.object(amazon, "is_amazon_url", new=allow_fixture):
            queued = self.client.post(
                "/api/tests/run",
                json={
                    "prompt": prompt,
                    "base_url": base_url,
                    "browser": self.browser,
                    "headless": True,
                    "max_retries": max_retries,
                },
            )
            self.assertEqual(queued.status_code, 202, queued.text)
            run_id = queued.json()["run_id"]
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                response = self.client.get(f"/api/tests/{run_id}")
                self.assertEqual(response.status_code, 200, response.text)
                result = response.json()
                if result["status"] in {"passed", "failed"}:
                    return result
                time.sleep(0.2)
        self.fail(f"Run {run_id} did not finish within 30 seconds")

    def assert_evidence(self, result):
        for step in result["steps"]:
            self.assertIsNotNone(step["screenshot_url"])
            screenshot = self.client.get(step["screenshot_url"])
            self.assertEqual(screenshot.status_code, 200)
            self.assertTrue(screenshot.content.startswith(b"\x89PNG\r\n\x1a\n"))
        report = self.client.get(result["report_url"])
        self.assertEqual(report.status_code, 200)
        status = result["status"]
        status_class = "pass" if status == "passed" else "fail"
        self.assertIn(f'<span class="status {status_class}">{status}</span>', report.text)
        self.assertIn(result["id"], report.text)
