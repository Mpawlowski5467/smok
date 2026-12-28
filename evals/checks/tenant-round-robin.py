import copy

from queues.scheduler import select_jobs
from queues.validation import group_jobs

jobs = [
    {"tenant": t, "id": str(i), "extra": []} for i, t in enumerate(["b", "a", "b", "c", "b", "a"])
]
original = copy.deepcopy(jobs)
assert list(group_jobs(jobs)) == ["b", "a", "c"]
assert group_jobs(jobs) == {"b": ["0", "2", "4"], "a": ["1", "5"], "c": ["3"]}
order = ["0", "1", "3", "2", "5", "4"]
for limit in range(9):
    assert select_jobs(jobs, limit) == order[:limit]
assert jobs == original
assert group_jobs([]) == {} and select_jobs([], 5) == []
for bad in [
    None,
    {},
    "jobs",
    (),
    [None],
    [{}],
    [{"tenant": "", "id": "x"}],
    [{"tenant": 7, "id": "x"}],
    [{"tenant": [], "id": "x"}],
    [{"id": "x"}],
    [{"tenant": "a"}],
    [{"tenant": "a", "id": ""}],
    [{"tenant": "a", "id": []}],
    [{"tenant": "a", "id": False}],
    [{"tenant": "a", "id": "x"}, {"tenant": "b", "id": "x"}],
]:
    for fn in [group_jobs, lambda value: select_jobs(value, 0)]:
        try:
            fn(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid jobs accepted")
for limit in [True, False, -1, 1.5, "2", None]:
    try:
        select_jobs([], limit)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid limit accepted")
