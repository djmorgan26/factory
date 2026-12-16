import pytest
from conftest import PRACTICE_APP

from factory.config import load_config
from factory.tasks import expectation, find_task, load_tasks, staged, verify


@pytest.fixture(scope="module")
def config():
    return load_config(PRACTICE_APP)


def test_every_task_file_is_valid(config):
    tasks = load_tasks(PRACTICE_APP, config)
    assert len(tasks) >= 6
    for bundle in tasks:
        assert bundle.tests_dir.is_dir(), bundle.task.id
        assert bundle.solution_dir.is_dir(), bundle.task.id


def test_hidden_tests_cover_every_criterion(config):
    for bundle in load_tasks(PRACTICE_APP, config):
        text = "".join(p.read_text(encoding="utf-8") for p in bundle.tests_dir.rglob("*.py"))
        for criterion in bundle.task.criteria:
            assert f'criterion("{criterion.id}")' in text, criterion.id


def test_staged_copy_hides_tasks_and_adds_hidden_tests(config):
    bundle = find_task(PRACTICE_APP, config, "T01")
    with staged(PRACTICE_APP, config, bundle, with_solution=False) as work:
        assert not (work / "tasks").exists()
        assert not (work / ".venv").exists()
        assert (work / "tests" / "hidden" / "test_t01.py").is_file()
        assert (work / "shop" / "cart.py").read_text() == (
            PRACTICE_APP / "shop" / "cart.py"
        ).read_text()


@pytest.mark.integration
def test_t01_fails_as_shipped_and_passes_with_fix(config):
    bundle = find_task(PRACTICE_APP, config, "T01")
    shipped = verify(PRACTICE_APP, config, bundle, with_solution=False)
    assert expectation(config, shipped, with_solution=False) is None
    assert any("test_t01.py" in line for r in shipped.results for line in r.summary)
    fixed = verify(PRACTICE_APP, config, bundle, with_solution=True)
    assert expectation(config, fixed, with_solution=True) is None
