"""Read-only lookups in one response overlap; anything else keeps its order."""

import asyncio

from test_loop import DONE, STOP, agent, call


async def allow(_prepared):
    return True


def track(model_agent):
    active, peak, order = 0, [0], []
    original = model_agent.tools.execute

    async def execute(prepared, **kwargs):
        nonlocal active
        active += 1
        peak[0] = max(peak[0], active)
        order.append(prepared.call.name)
        try:
            await asyncio.sleep(0.02)
            return await original(prepared, **kwargs)
        finally:
            active -= 1

    model_agent.tools.execute = execute
    return peak, order


async def test_read_only_batch_runs_concurrently_and_keeps_result_order(tmp_path):
    (tmp_path / "a.txt").write_text("alpha")
    (tmp_path / "b.txt").write_text("beta")
    model_agent = agent(
        tmp_path,
        [
            [
                call("read_file", {"path": "a.txt"}, "one"),
                call("read_file", {"path": "missing.txt"}, "two"),
                call("read_file", {"path": "b.txt"}, "three"),
                STOP,
            ],
            DONE,
        ],
    )
    peak, _order = track(model_agent)
    events = [e async for e in model_agent.run("Look around")]
    assert peak[0] == 3
    results = [e.data for e in events if e.type == "tool_result"]
    assert [r["id"] for r in results] == ["one", "two", "three"]
    assert "alpha" in results[0]["content"] and "beta" in results[2]["content"]
    assert results[1]["is_error"] and not results[0]["is_error"]
    saved = model_agent.messages[2].content
    assert [block.tool_call_id for block in saved] == ["one", "two", "three"]


async def test_batch_with_a_write_stays_sequential_so_reads_see_it(tmp_path):
    (tmp_path / "a.txt").write_text("old")
    model_agent = agent(
        tmp_path,
        [
            [call("read_file", {"path": "a.txt"}, "one"), STOP],
            [
                call("write_file", {"path": "a.txt", "content": "new"}, "two"),
                call("read_file", {"path": "a.txt"}, "three"),
                STOP,
            ],
            DONE,
        ],
        approver=allow,
    )
    peak, order = track(model_agent)
    events = [e async for e in model_agent.run("Update it")]
    assert peak[0] == 1 and order == ["read_file", "write_file", "read_file"]
    final = [e.data for e in events if e.type == "tool_result"][-1]
    assert "new" in final["content"]
