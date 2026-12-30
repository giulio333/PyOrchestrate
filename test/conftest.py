import gc

import pytest

from test.submitting import free_address

OPEN_FILES = 10240
"""The limit the suite asks for, the one it was tried with on macOS."""


@pytest.fixture(autouse=True, scope="session")
def _allow_enough_open_files():
    """Raise the limit of open files, which is 256 in a terminal of macOS.

    The suite needs more, and ZeroMQ aborts the whole process when no file is left
    for its sockets. The processes that the tests start inherit the limit.
    """
    try:
        import resource
    except ImportError:  # Windows has no such limit.
        return
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    unlimited = resource.RLIM_INFINITY
    wanted = OPEN_FILES if hard == unlimited else min(OPEN_FILES, hard)
    if soft != unlimited and soft < wanted:
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))


@pytest.fixture
def address() -> str:
    """An address of this computer that nobody uses.

    Never a fixed one: the tests also run in parallel, and next to other programs.
    """
    return free_address()


def pytest_collection_finish():
    """Leave out of the collections below what is here before the first test.

    The imports of all the test modules have made some 200,000 objects that stay to
    the end. Looking at them again took 25 ms after each of almost 3,000 tests.
    """
    gc.collect()
    gc.freeze()


@pytest.fixture(autouse=True)
def _collect_reference_cycles():
    """Collect each test's reference cycles before the next test starts.

    An `Orchestrator` and its components reference each other, so they are
    freed only by the cyclic garbage collector, together with the
    multiprocessing semaphores they hold. Left to run whenever it likes, the
    collector can fire while the multiprocessing resource tracker holds its
    lock: the semaphores' finalizers then call back into it and every one of
    them warns "ResourceTracker called reentrantly" (CPython gh-109629).
    Nothing leaks, but a single unlucky collection floods the report.
    """
    yield
    gc.collect()
