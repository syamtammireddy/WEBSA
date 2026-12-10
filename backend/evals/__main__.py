import argparse
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


def main() -> int:
    parser = argparse.ArgumentParser(description="Run offline planner and browser workflow evals.")
    parser.add_argument("--browser", choices=("chromium", "firefox", "webkit"), default="chromium")
    args = parser.parse_args()

    original_directory = Path.cwd()
    with TemporaryDirectory(prefix="agent-evals-") as workspace, patch.dict(
        os.environ,
        {
            "ENV": "development",
            "DATABASE_URL": "sqlite+aiosqlite:///./data/evals.db",
            "STORAGE_DIR": "./storage",
            "SCREENSHOTS_DIR": "./storage/screenshots",
            "REPORTS_DIR": "./storage/reports",
            "SESSIONS_DIR": "./storage/sessions",
            "GEMINI_API_KEY": "",
            "OPENAI_API_KEY": "",
            "AI_PROVIDER_PRIORITY": "gemini,openai",
            "AI_CACHE_ENABLED": "true",
            "API_PREFIX": "/api",
            "BROWSER_HEADLESS": "true",
            "DEFAULT_TIMEOUT_MS": "1500",
            "EVIDENCE_SCREENSHOTS": "true",
            "RATE_LIMIT_PER_MINUTE": "1000",
        },
    ):
        os.chdir(workspace)
        try:
            from evals.workflows import EvalWorkflows

            EvalWorkflows.browser = args.browser
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(EvalWorkflows)
            return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
        finally:
            os.chdir(original_directory)


if __name__ == "__main__":
    raise SystemExit(main())
