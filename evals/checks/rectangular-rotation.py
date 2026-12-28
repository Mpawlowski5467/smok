from grids.rotation import rotate
from grids.validation import validate_grid

base = [[1, 2, 3], [4, 5, 6]]
expected = [base, [[4, 1], [5, 2], [6, 3]], [[6, 5, 4], [3, 2, 1]], [[3, 6], [2, 5], [1, 4]]]
for turns in range(-7, 8):
    assert rotate(base, turns) == expected[turns % 4]
assert base == [[1, 2, 3], [4, 5, 6]]
assert validate_grid([]) == (0, 0) and validate_grid(base) == (2, 3)
for bad in [None, {}, "x", ((),), [[]], [[1], []], [[1], [2, 3]], [(1, 2)], [1]]:
    for fn in [validate_grid, lambda grid: rotate(grid, 0)]:
        try:
            fn(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid grid accepted")
for turns in [True, False, None, "1", 1.0]:
    try:
        rotate([], turns)
    except (TypeError, ValueError):
        pass
    else:
        raise AssertionError("invalid turns accepted")
shared = {"items": []}
grid = [[shared, shared]]
for turns in range(4):
    result = rotate(grid, turns)
    flat = [c for row in result for c in row]
    assert flat[0] is not flat[1] and flat[0] is not shared
    flat[0]["items"].append("changed")
    assert flat[1]["items"] == [] and shared["items"] == []
