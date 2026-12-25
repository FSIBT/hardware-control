"""All examples start without hardware and without an error."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "docs/make_pictures.py"

spec = importlib.util.spec_from_file_location("make_pictures", SCRIPT)
make_pictures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(make_pictures)

EXAMPLES = make_pictures.list_examples()


@pytest.fixture(scope="module")
def results(request):
    """Start the examples of all selected tests, a few at the same time."""
    names = [
        item.callspec.params["name"]
        for item in request.session.items
        if item.path == Path(__file__) and hasattr(item, "callspec")
    ]
    if not (importlib.util.find_spec("flask") and importlib.util.find_spec("webauthn")):
        names = [name for name in names if not name.startswith("web_")]
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        yield {
            name: pool.submit(make_pictures.start, name, EXAMPLES[name], "", 4)
            for name in names
        }


@pytest.mark.parametrize("name", EXAMPLES)
def test_example_starts(name, results):
    if name not in results:
        pytest.skip("needs the extra server")
    assert not results[name].result()
