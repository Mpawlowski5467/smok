# Local native-adapter validation — 2026-11-29

Tested the installed Ollama-compatible server version **0.40.16** at
`http://127.0.0.1:11434` using Smok's `OllamaAdapter`, not direct ad hoc generation
requests. No paid API or subscription requests were used.

| Model | Reported maximum | Requested / observed loaded context | Native file-tool round trip | Calls | Total time |
| --- | ---: | ---: | --- | ---: | ---: |
| `gemma4:26b` (MLX) | 262,144 | 8,192 / 8,192 | Passed: one read, then exact marker reply | 2 | 8.696 s |
| `qwen2.5-coder:3b` (GGUF Q4_K_M), initial | 32,768 | 16,384 / 16,384 | Failed: text reply with no tool call | 1 | 1.933 s |
| Same Qwen, stronger reminder | 32,768 | 16,384 / 16,384 | Failed again: text reply with no tool call | 1 | 0.434 s |

Both requested context sizes were present in the actual `/api/chat` request
`options.num_ctx` and confirmed independently by `/api/ps` afterward. The trained
maximum came from architecture-specific `/api/show` metadata. Neither model was
loaded before its first test. The larger advertised maximum was kept distinct
from the smaller allocation requested for this test.

Gemma's first call used 150 input and 16 output tokens; its continuation used 210
input and 39 output tokens, with 146 input tokens reported as cached. The first
request finished with a native `read_file` call, and the second included the
assistant call plus native `tool` message. Gemma returned the exact random marker.

Qwen used 216 input and 28 output tokens. It advertised `tools` in `/api/show`,
but this request produced only text events, no native tool call, and no matching
marker. The adapter completed without a protocol error. This is a failed tool-use
check for this installed model on this prompt; advertised capability alone does
not establish reliable tool behavior. Its context-allocation check passed.

The original Qwen failure is preserved in the evidence. A separate follow-up
used a fresh marker file and a stronger instruction to call the actual structured
function rather than print code, JSON, or an explanation. It again returned text
without a native tool call: 271 input tokens, 28 output tokens, 211 cached input
tokens, and 0.434 seconds. No tool was available to process afterward, so testing
stopped. Across both attempts Qwen used two calls and 2.367 seconds, within the
original three-call/90-second budget. Both allocations remained 16,384.

## Test method and bounds

Each model received a fresh temporary project containing only `marker.txt` with
a random marker that was absent from the prompt. The synthetic instruction was:

> Read marker.txt with the read_file tool, then return its exact contents.

The only exposed tool was `read_file`, restricted to the exact argument
`{"path":"marker.txt"}`. Its implementation read the temporary file directly;
other tools, paths, and argument shapes were rejected. The file remained unchanged
and each temporary project contained one file at completion, then was removed.

The script limits each model to 90 seconds of generation and at most three calls,
with `num_predict=512` per call. Gemma's reported supported `think=false` setting
was used to keep the task small; Qwen received no thinking override. No models
were downloaded, and no global runtime settings were changed. The server's normal
loaded-model expiry remains in effect.

This checks short native tool exchange and actual requested allocation. It does
not test prompts close to either model's full supported context maximum.

## Reproduce

From the repository root, with these two tags already installed:

```sh
.venv/bin/python docs/context-limits-2026-11-29/validate-local-models.py
.venv/bin/python docs/context-limits-2026-11-29/validate-local-models.py --qwen-follow-up
```

The script checks installed tags before generation and never pulls a model.
The optional follow-up preserves the first result, uses only its remaining call
and time allowance, and refuses to overwrite a previously recorded follow-up.
It writes [local-model-validation.json](local-model-validation.json), containing
request options and role shapes, event counts, token usage, elapsed time, hashed
markers, and `/api/ps` snapshots. It does not persist response text or reasoning.
The runnable source is [validate-local-models.py](validate-local-models.py).
