from pathlib import Path

import pytest

from ovg_crf_mapper.standard import STANDARD_FILENAME, OVGStandard, load_standard

REPO_ROOT = Path(__file__).resolve().parents[1]
STANDARD_DIR = REPO_ROOT / "standard"
STANDARD_PATH = STANDARD_DIR / STANDARD_FILENAME

# The OVG Vaccine CRF Abstract Standard v1.1 is the reference artefact of this earlier
# implementation. It is an external input and is not distributed with this repository
# (see ../../DATA_AVAILABILITY.md). Almost everything here loads it, so when it is absent
# the dependency is reported as a skip that names it, rather than as a file-not-found
# error. Nothing else is converted: a test that fails for any other reason still fails.
_SKIP_REASON = (
    f"Requires standard/{STANDARD_FILENAME} — the OVG Vaccine CRF Abstract Standard "
    f"v1.1, an external input that is not distributed with this repository. "
    f"See ../../DATA_AVAILABILITY.md."
)


@pytest.fixture(scope="session")
def standard() -> OVGStandard:
    if not STANDARD_PATH.is_file():
        pytest.skip(_SKIP_REASON)
    return load_standard(STANDARD_DIR)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """Report the absent reference artefact as a skip, naming it."""
    outcome = yield
    report = outcome.get_result()
    if report.outcome != "failed" or call.excinfo is None:
        return
    if STANDARD_PATH.is_file():
        return
    text = str(call.excinfo.getrepr(style="line"))
    if "FileNotFoundError" not in text or STANDARD_FILENAME not in text:
        return
    report.outcome = "skipped"
    # pytest unpacks a skip's longrepr as (path, lineno, reason) for its short summary.
    report.longrepr = (str(item.path), (item.location[1] or 0) + 1, _SKIP_REASON)


def pytest_report_header(config) -> str:
    del config
    state = "present" if STANDARD_PATH.is_file() else "ABSENT (not distributed)"
    return f"reference artefact: standard/{STANDARD_FILENAME} — {state}"
