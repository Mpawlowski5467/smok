"""Keep native parser faults isolated while exercising long-file line references."""

import os
import subprocess
import sys
import textwrap


def test_repeated_long_source_maps_survive_and_keep_correct_lines(tmp_path):
    program = textwrap.dedent(
        """
        import asyncio
        import gc
        from pathlib import Path
        import sys
        from smok.repo_map import RepoMap
        from smok.tools.files import Workspace

        root = Path(sys.argv[1])
        sources = {
            'long.py': ('# padding\\n', 'def symbol_{i}():\\n    return {i}\\n'),
            'long.js': ('// padding\\n', 'function symbol_{i}() {{\\n  return {i}; }}\\n'),
            'long.ts': ('// padding\\n', 'function symbol_{i}(): number {{\\n  return {i}; }}\\n'),
        }
        mapper = RepoMap(Workspace(root))
        for attempt in range(12):
            for name, (padding, template) in sources.items():
                path = root / name
                path.write_text(padding * (300 + attempt) + ''.join(
                    template.format(i=i) for i in range(300)
                ))
                symbols, _ = mapper.outline(path)
                assert symbols[0]['line'] == 301 + attempt
                assert symbols[199]['line'] == 699 + attempt
                assert mapper.outline(path)[0] == symbols
            result = asyncio.run(mapper.build('symbol_199', max_chars=6000))
            assert f'{699 + attempt}: function symbol_199' in result
            gc.collect()
        print('long-file maps passed')
        """
    )
    result = subprocess.run(
        [sys.executable, "-X", "faulthandler", "-c", program, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "PYTHONFAULTHANDLER": "1"},
    )
    assert result.returncode == 0, result.stderr
    assert "long-file maps passed" in result.stdout
