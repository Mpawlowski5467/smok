# Provider capability evidence

Updated 29 November 2026. This table describes Smok's implemented routes and test
evidence, not a promise that every model behind a route supports every feature.
Use an exact installed or provider-issued model ID and explicit configuration.

| Route | Implementation | Evidence in this project | Still unverified here |
| --- | --- | --- | --- |
| Ollama | Native `/api/chat` streaming with per-call `num_ctx`, structured tools, optional reasoning/sampling controls, usage, cancellation, opt-in images; explicit compatibility profiles remain supported | Protocol regressions and recorded local coding runs; [context validation](context-limits-2026-11-29/README.md) | General coding reliability, live image interpretation, hardware/context limits beyond recorded profiles |
| Local compatible endpoint | Same compatibility adapter with configurable endpoint | Protocol tests | Each server/model combination, live capability and accounting differences |
| Anthropic | Streaming messages/tools, cache accounting, token counting, opt-in images | Synthetic protocol and failure tests | Live provider tools, billing, caching, cancellation and representative coding tasks |
| OpenAI | Native stateless Responses API; `openai-chat` retains Chat Completions compatibility | Mocked streaming/tools, private reasoning continuation, accounting and failure tests | Live selected-model controls, tools, billing and quality |
| Gemini, xAI, Mistral, DeepSeek, Moonshot/Kimi, Z.ai | Named API presets and bounded model discovery through compatible routes | Shared adapter and mocked discovery tests | Provider-specific live behavior, billing, images, context and quality |
| OpenRouter, Together, Fireworks, Groq, Cerebras, Custom | Compatible gateways with manual model IDs and discovery where available | Shared adapter and mocked discovery tests | Each gateway/model combination and tool support |
| Codex subscription in Smok chats | Unmodified official CLI as a model transport, built-in CLI tools disabled, structured requests executed by Smok's existing tool and approval loop; normal chat history and workflows | Protocol/session/browser tests and [actual GPT-6.1 Sol Smok tool round trip](evidence/unified-native-transport.json) with Codex 0.162.0 | Representative coding quality, live images, billing ledger and other model entitlement; GPT-5.5 was rejected by this account |
| Claude subscription in Smok chats | Unmodified CLI as a model transport with the same Smok history, tool, approval, checkpoint, and workflow handling | Protocol/session/browser tests and [actual Sonnet Smok tool round trip](evidence/unified-native-transport.json) with Claude Code 2.1.295 | Representative coding quality, live images and other aliases; Haiku handled plain chat but its tool format failed validation |
| Advanced native Codex run | Official app-server/CLI, native tools, permissions, bounded tasks, output, approvals and cancellation | Mocked lifecycle/process tests; read-only real account and model-list checks with Codex 0.162.0 | Representative native coding tasks; no native run resume or Smok budget mapping |
| Advanced native Claude Code run | Unmodified CLI, restricted native file-tool tasks, output and cancellation | Mocked lifecycle/process tests; read-only real subscription status with Claude Code 2.1.295 | Representative native coding tasks; aliases do not establish availability; no native run resume or Smok budget mapping |

The model-list connection check proves discovery only. The explicit generation/tool
smoke check proves a small structured file-read round trip for its selected profile.
It does not test edits, shell execution, images, coding quality, or long context.

Context defaults to automatic discovery. The UI separates reported model capacity,
runtime allocation/defaults, the requested window, and Smok's working budget. Missing
metadata stays **Unknown** with an explicit fallback. A reported capacity is not a
successful full-window stress test; see [context handling](gui.md#automatic-context-limits).
Reasoning and sampler fields are sent only when configured;
model acceptance varies. Unknown hosted prices remain unknown. Smok accounts local
API spend as zero; hardware, power, and opportunity cost are not measured.

Subscription transports run in an empty temporary directory and receive public
conversation history, images where supported, and Smok tool schemas/results. They
exclude private provider continuation state. Output arrives after structured
completion rather than as a live token stream. The official CLI may perform its
own retries; Smok's token budget and requested output allowance are estimates, not
provider hard caps. Smok does not assign a USD price to subscription usage. These
transports require subscription authentication and do not fall back to API billing.

Provider API keys remain separate from subscription authentication. Both account
transports and APIs can use the normal Smok chat; advanced native agent runs are
an explicit separate feature. See [model connections](connections.md) for the
boundaries. Credentials are not included in profile exports or setup reports.
The [setup guide](setup.md) documents optional OS credential storage.

Use [model results](model-results.md) for dated trial outcomes and
[current status](current-status.md) for remaining release gates. New support claims
need a recorded provider/model/version, controls, tool and cancellation outcomes,
usage comparison, and representative tasks with independent correctness checks.
