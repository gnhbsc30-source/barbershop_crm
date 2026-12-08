"""Run every local quality gate and reject skipped or missing test suites."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ("tests/browser_web_foundation.py", "test_chromium_through_supported_launcher")
REQUIRED_BROWSER_FILES = frozenset({
    LAUNCHER[0], "tests/browser_owner_calendar.py", "tests/browser_owner_setup.py", "tests/browser_staff_calendar.py", "tests/browser_guest_booking.py", "tests/browser_guest_claim.py",
})


def validate_report(
    path: Path,
    required: tuple[str, str] | None = None,
    *,
    required_files: frozenset[str] = frozenset(),
) -> int:
    """Validate actual JUnit test cases, not only pytest's success exit status."""
    cases = list(ElementTree.parse(path).iter("testcase"))
    if not cases:
        raise ValueError("No tests ran")
    bad = [
        f"{case.get('classname')}.{case.get('name')}"
        for case in cases
        if any(case.find(status) is not None for status in ("skipped", "failure", "error"))
    ]
    if bad:
        raise ValueError("Tests did not pass: " + ", ".join(bad))
    # pytest's xunit1 report gives each case its source file. The classname
    # can end in a class name instead of the source module.
    ran = {(case.get("file"), case.get("name")) for case in cases}
    missing_files = required_files - {source for source, _ in ran}
    if missing_files:
        raise ValueError("No passing tests reported for browser suites: " + ", ".join(sorted(missing_files)))
    if required and required not in ran:
        raise ValueError("Required real loopback launcher test did not run")
    return len(cases)


def main() -> int:
    env = {**os.environ, "TZ": "Asia/Jerusalem"}
    env.pop("PYTEST_ADDOPTS", None)

    def run(*args: str) -> None:
        subprocess.run(args, cwd=ROOT, env=env, check=True)

    def pytest_suite(report: Path, *files: str) -> None:
        run(sys.executable, "-m", "pytest", "-q", "--strict-config", "--strict-markers",
            "-o", "junit_family=xunit1", f"--junitxml={report}", *files)

    try:
        browser_files = frozenset(path.relative_to(ROOT).as_posix()
                                  for path in (ROOT / "tests").glob("browser_*.py") if path.is_file())
        missing_files = REQUIRED_BROWSER_FILES - browser_files
        if missing_files:
            raise ValueError("Required browser test files missing: " + ", ".join(sorted(missing_files)))
        with TemporaryDirectory(prefix="barbershop-quality-") as directory:
            server_report, browser_report = (Path(directory) / f"{suite}.xml" for suite in ("server", "browser"))
            print("== Python: unit and integration tests ==", flush=True)
            pytest_suite(server_report)
            server_count = validate_report(server_report)

            for task in ("check", "test", "build"):
                print(f"== Frontend: {task} ==", flush=True)
                run("npm", "--prefix", "frontend", "run", task)

            print("== Chromium: browser and real loopback launcher tests ==", flush=True)
            pytest_suite(browser_report, *sorted(browser_files))
            browser_count = validate_report(browser_report, required=LAUNCHER, required_files=browser_files)
            print(f"Quality gate passed: {server_count} Python and {browser_count} Chromium tests, "
                  "plus frontend tests, TypeScript and build; no pytest skips.", flush=True)
        return 0
    except (OSError, subprocess.CalledProcessError, ValueError, ElementTree.ParseError) as error:
        print(f"Quality gate failed: {error}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
