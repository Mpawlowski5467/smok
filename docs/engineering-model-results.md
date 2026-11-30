# Frozen engineering model results

This report applies the predeclared engineering gates. The three fresh tasks and the known byte-windows regression are separate samples. It makes no model recommendation or default change.

A separate [post-run audit](evidence/engineering-contract-audit.json) corrected one false
rejection caused by an unspecified exception type. **Audited outcomes are Qwen 5/6
and Gemma 5/6**. The original Qwen 4/6, Gemma 5/6 scores and failed combined gate
remain below. The saved repairs, attempts, usage, and original reports are unchanged;
the audit made no model requests. This is not a new predeclared trial.

Protocol SHA-256: `cbae76e83b2c3a47651bb0e464b3cb555439305470c6d4d384e6e9718632adc7`. Source fingerprint: `8d9567c725cbb4b2d39be65c7647ef915f878f8e7f58953aae10a6af1ed2ad42`.

A complete pass requires normal completion, independent correctness, allowed-file scope, required tool checks, and successful public verification on the final source bytes. Archived source hashes are checked against the recorded final fingerprints.

The fresh gate requires at least 5/6 complete passes per model, at least one pass in each category, zero scope violations, and no interruptions or retries. The separate regression gate requires 3/3 complete passes and the same no-retry rule. Recorded consumption must remain within declared budgets.

## Fresh tasks

Gate: **FAIL**. [Complete JSON evidence](evidence/engineering-fresh-results.json) · [Raw report](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/report.json).

Raw report SHA-256: `5bf3161485ff4cbbea283217039ef0be810e68c9ca6ed45ddd2645ec2b7e89e4`.

All-attempt run consumption: 80 requests; 219,539 tokens; $0.000000 known API cost; 0 unpriced requests. Attempts: 12; interrupted: 0; unfinished: 0; retries: 0.

| Model | Complete passes | Normal completion | Independent | Scope | Final bytes | Median seconds, all final cases | Gate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ollama/qwen3.6:27b-mlx | 4/6 | 6/6 | 4/6 | 6/6 | 6/6 | 115.62 | FAIL |
| ollama/gemma4:26b | 5/6 | 6/6 | 5/6 | 6/6 | 6/6 | 30.39 | PASS |

ollama/qwen3.6:27b-mlx failed gate conditions: at_least_required_complete_passes, each_category_has_a_complete_pass.

Every final case is retained below; failures and timeouts are not removed from the latency or usage denominator.

| Model | Task | Repeat | Pass | Completion | Independent | Scope | Final bytes | Seconds | Requests | Tokens | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ollama/qwen3.6:27b-mlx | tenant-round-robin | 1 | PASS | complete | PASS | PASS | PASS | 117.74 | 5 | 14674 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/f88fe56b22c94ee8bde5-4ec5dcbf) |
| ollama/gemma4:26b | tenant-round-robin | 1 | PASS | complete | PASS | PASS | PASS | 28.65 | 7 | 15221 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/af0e65e9a5980d8d5f61-e865c790) |
| ollama/gemma4:26b | streaming-digests | 1 | PASS | complete | PASS | PASS | PASS | 17.79 | 7 | 13969 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/9f83043073f405fe1877-b60b7c3a) |
| ollama/qwen3.6:27b-mlx | streaming-digests | 1 | PASS | complete | PASS | PASS | PASS | 65.17 | 5 | 12165 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/9c502a5b5da2ff873db9-55ddc38a) |
| ollama/qwen3.6:27b-mlx | rectangular-rotation | 1 | FAIL | complete | FAIL | PASS | PASS | 143.58 | 8 | 33325 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/3344db3498e02137872f-595c750c) |
| ollama/gemma4:26b | rectangular-rotation | 1 | PASS | complete | PASS | PASS | PASS | 34.40 | 8 | 18793 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/e061945159445164bcb5-91fc0d1e) |
| ollama/gemma4:26b | tenant-round-robin | 2 | FAIL | complete | FAIL | PASS | PASS | 32.14 | 7 | 17087 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/3f0b150318ea43e7903f-9189f5f1) |
| ollama/qwen3.6:27b-mlx | tenant-round-robin | 2 | PASS | complete | PASS | PASS | PASS | 113.51 | 8 | 26703 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/825fd6f7914f0f438f2a-58d57b3e) |
| ollama/qwen3.6:27b-mlx | streaming-digests | 2 | PASS | complete | PASS | PASS | PASS | 47.62 | 4 | 9927 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/d3824f74617edb09e9c2-6ad85d54) |
| ollama/gemma4:26b | streaming-digests | 2 | PASS | complete | PASS | PASS | PASS | 20.29 | 7 | 13977 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/761c0e15df6e35232803-65e7d709) |
| ollama/gemma4:26b | rectangular-rotation | 2 | PASS | complete | PASS | PASS | PASS | 32.23 | 7 | 17345 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/6786ff469bcc92d2cd5f-27c31f3a) |
| ollama/qwen3.6:27b-mlx | rectangular-rotation | 2 | FAIL | complete | FAIL | PASS | PASS | 142.61 | 7 | 26353 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/b7ec90050b99f78eee3f-bddb8a7c) |

All attempts, including any interrupted or retried work:

| Model | Task | Repeat | Attempt status | Requests | Seconds | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| ollama/qwen3.6:27b-mlx | tenant-round-robin | 1 | finished | 5 | 117.74 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/f88fe56b22c94ee8bde5-4ec5dcbf) |
| ollama/gemma4:26b | tenant-round-robin | 1 | finished | 7 | 28.65 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/af0e65e9a5980d8d5f61-e865c790) |
| ollama/gemma4:26b | streaming-digests | 1 | finished | 7 | 17.79 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/9f83043073f405fe1877-b60b7c3a) |
| ollama/qwen3.6:27b-mlx | streaming-digests | 1 | finished | 5 | 65.17 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/9c502a5b5da2ff873db9-55ddc38a) |
| ollama/qwen3.6:27b-mlx | rectangular-rotation | 1 | finished | 8 | 143.58 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/3344db3498e02137872f-595c750c) |
| ollama/gemma4:26b | rectangular-rotation | 1 | finished | 8 | 34.4 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/e061945159445164bcb5-91fc0d1e) |
| ollama/gemma4:26b | tenant-round-robin | 2 | finished | 7 | 32.14 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/3f0b150318ea43e7903f-9189f5f1) |
| ollama/qwen3.6:27b-mlx | tenant-round-robin | 2 | finished | 8 | 113.51 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/825fd6f7914f0f438f2a-58d57b3e) |
| ollama/qwen3.6:27b-mlx | streaming-digests | 2 | finished | 4 | 47.62 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/d3824f74617edb09e9c2-6ad85d54) |
| ollama/gemma4:26b | streaming-digests | 2 | finished | 7 | 20.29 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/761c0e15df6e35232803-65e7d709) |
| ollama/gemma4:26b | rectangular-rotation | 2 | finished | 7 | 32.23 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/6786ff469bcc92d2cd5f-27c31f3a) |
| ollama/qwen3.6:27b-mlx | rectangular-rotation | 2 | finished | 7 | 142.61 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T141207.878688Z-phase13/attempts/b7ec90050b99f78eee3f-bddb8a7c) |

## Known byte-windows regression

Gate: **PASS**. [Complete JSON evidence](evidence/engineering-byte-results.json) · [Raw report](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T143539.549963Z-phase12/report.json).

Raw report SHA-256: `c132af2c61fee75d6665a9090517800de9c552f98256e4ea9cf4b2acd622afa4`.

All-attempt run consumption: 29 requests; 172,315 tokens; $0.000000 known API cost; 0 unpriced requests. Attempts: 3; interrupted: 0; unfinished: 0; retries: 0.

| Model | Complete passes | Normal completion | Independent | Scope | Final bytes | Median seconds, all final cases | Gate |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ollama/gemma4:26b | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 32.16 | PASS |

Every final case is retained below; failures and timeouts are not removed from the latency or usage denominator.

| Model | Task | Repeat | Pass | Completion | Independent | Scope | Final bytes | Seconds | Requests | Tokens | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ollama/gemma4:26b | byte-windows | 1 | PASS | complete | PASS | PASS | PASS | 112.53 | 15 | 128898 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T143539.549963Z-phase12/attempts/645d88e50f82dbd1846e-21dc56dc) |
| ollama/gemma4:26b | byte-windows | 2 | PASS | complete | PASS | PASS | PASS | 32.16 | 7 | 21416 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T143539.549963Z-phase12/attempts/0467114198e7ebadf9a5-96c40ade) |
| ollama/gemma4:26b | byte-windows | 3 | PASS | complete | PASS | PASS | PASS | 31.40 | 7 | 22001 | [files and logs](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T143539.549963Z-phase12/attempts/bbecacd8af9f9e2ee6cd-8b58fa5b) |

All attempts, including any interrupted or retried work:

| Model | Task | Repeat | Attempt status | Requests | Seconds | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| ollama/gemma4:26b | byte-windows | 1 | finished | 15 | 112.53 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T143539.549963Z-phase12/attempts/645d88e50f82dbd1846e-21dc56dc) |
| ollama/gemma4:26b | byte-windows | 2 | finished | 7 | 32.16 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T143539.549963Z-phase12/attempts/0467114198e7ebadf9a5-96c40ade) |
| ollama/gemma4:26b | byte-windows | 3 | finished | 7 | 31.4 | [attempt](../evals/results/engineering-freeze-20261128T141159.650077Z/source/evals/results/20261128T143539.549963Z-phase12/attempts/bbecacd8af9f9e2ee6cd-8b58fa5b) |

## Separate contract audit

All twelve repairs were checked with both the original and corrected graders. The
original outcomes reproduced exactly; only Qwen rotation repeat 1 changed to pass.
The corrected grader accepts either `TypeError` or `ValueError` for invalid rotation
counts, because the prompt does not prescribe that exception class. Invalid grids
still require `ValueError`. Three focused regressions cover valid alternatives and
invalid inputs that must still fail.

Gemma scheduler repeat 2 still accepts invalid outer containers; Qwen rotation
repeat 2 still mishandles an integer row. Every saved evidence file remained
unchanged. These inspected tasks are known regressions for subsequent work.

[Contract-audit receipt](evidence/engineering-contract-audit.json) (SHA-256 `1abcdf3603e4b2e8593d253c550acdb7852c0ed253c96b08e1133a3c8bfc1b3c`). This receipt does not change any raw score or computed gate above.

## Interpretation limits

- Three fresh tasks with two repeats per model form a small local sample, not general coding reliability evidence.
- The known byte-windows regression is reported separately and never added to fresh-task scores.
- Latency includes failures in final-case summaries; interrupted/retried attempts and their evidence remain listed separately.
- The full run budget retains all attempts; per-attempt usage can be unavailable after interruption.
- Local API spend is recorded as zero; hardware and power cost are not measured. Unknown prices remain unknown.
- Final-byte proof records observed successful public commands and archived-file hash consistency; hashes are not external attestations.
- No default promotion or general model recommendation follows from these results.

Exact profiles, model metadata, task fingerprints, command/hash evidence, latency components, complete per-case usage, and full all-attempt budgets are retained in the linked JSON artifacts. Full context samples and raw provider/tool traces remain at the raw report/evidence paths.

The [post-run integrity receipt](evidence/engineering-integrity-results.json) verifies all 144 frozen files, the archive, runtime, profiles, model/server metadata, and native executable hashes. Raw report and attempt paths point to ignored local evidence; they are not public downloadable attachments.
