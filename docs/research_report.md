# How to Tell an LLM About a Skill: Formats, Protocols, Papers & What Beats `.md` (2024–2026 Research Report)

> **TL;DR:** Markdown (`.md`) is **not** the optimal format in every dimension, nor is MCP "just a skill." The 2024–2026 empirical literature from OpenAI, Anthropic, DeepSeek, Microsoft, Google, ETH Zurich, and Stanford shows that the highest-performing way to teach an LLM a skill is a **layered hybrid**:
> - **YAML frontmatter + concise Markdown** for progressive discovery and human-readable heuristics,
> - **XML tags** for hard structural boundaries and prompt-injection isolation,
> - **Executable code / scripts** for deterministic mechanics (never prose for exact logic),
> - **MCP (with Code Mode / Tool Search)** for authenticated remote connectivity and live execution, and
> - **Automated skill compilation (GEPA / DSPy)** when squeezing maximum reliability out of a target model.

---

## 1. Which Language & Format Do LLMs Understand Best? (Papers & Lab Guides)

### A. Empirical Benchmarks on Format Sensitivity
1. **He et al. (Microsoft & MIT, Nov 2024) — *"Does Prompt Formatting Have Any Impact on LLM Performance?"*** ([arXiv:2411.10541](https://arxiv.org/abs/2411.10541))
   - Tested semantically identical prompts in **Plain Text, Markdown, JSON, and YAML** on MMLU, HumanEval, and code translation.
   - **Up to 40% performance swing** on code translation and **up to 42% accuracy swing** on MMLU (International Law) for `GPT-3.5-turbo` purely from changing the wrapper format.
   - At `temperature=0`, `GPT-3.5-turbo` produced only **16% identical answers** between Markdown and JSON.
   - Larger models (`GPT-4`) are significantly more robust, yet still exhibit statistically significant task-dependent sensitivity. **No single format wins every task.**

2. **Sclar et al. (ICLR 2024) — *FormatSpread*** ([arXiv:2310.11324](https://arxiv.org/abs/2310.11324))
   - Minor, meaning-preserving formatting tweaks (spacing, casing, delimiters) caused up to **76 accuracy points** of variance on `LLaMA-2-13B` and a **56-point max spread** (6.4-point median) on `GPT-3.5`.

3. **Tam et al. (EMNLP 2024) — *"Let Me Speak Freely? A Study on the Impact of Format Restrictions on Performance of Large Language Models"*** ([arXiv:2408.02442](https://arxiv.org/abs/2408.02442))
   - **The "Format Tax" on Reasoning:** Forcing strict JSON/XML output during multi-step reasoning causes severe accuracy drops compared to free-form text, whereas classification tasks maintain or improve accuracy.
   - **Zero-Shot GSM8K Reasoning Accuracy (%):**

| Model | Free-form Text | JSON | XML | YAML |
| :--- | :---: | :---: | :---: | :---: |
| **Claude 3 Haiku** | **86.51%** | 23.44% | 79.76% | 80.63% |
| **GPT-3.5 Turbo** | **76.60%** | 49.25% | 45.06% | 73.85% |
| **LLaMA-3-8B** | **74.73%** | 48.90% | 56.74% | 46.08% |
| **Gemini-1.5-Flash** | **89.33%** | 89.21% | 88.20% | 87.42% |

   - *Fix:* Decouple reasoning into a free-form scratchpad/thought field **before** emitting structured JSON, or use a two-step NL-then-format pass.

4. **StructEval (2025, [arXiv:2505.20139](https://arxiv.org/abs/2505.20139)) & LLMStructBench (2026, [arXiv:2602.14743](https://arxiv.org/abs/2602.14743))**
   - Across 18–21 structured formats, even `o1-mini` averaged **75.58%** on StructEval.
   - LLMStructBench (22 models, 5 strategies) found **prompting/format design has a larger impact on structural validity and missing-key rates than model size alone**.

5. **Pseudocode & Code-Structured Instructions Beat Prose on Procedural Logic**
   - **Mishra et al. (EMNLP 2023, [arXiv:2305.11790](https://arxiv.org/abs/2305.11790)):** Pseudocode instructions beat natural language by **+7 to +16 F1 points** on classification and **+12% to +38% relative ROUGE-L** on generation (132 tasks).
   - **Program of Thoughts (PoT, [arXiv:2211.12588](https://arxiv.org/abs/2211.12588)):** Offloading computation to executable code beat text CoT by **+12% to +15% absolute accuracy**.
   - **Structured CoT (SCoT, [arXiv:2305.06599](https://arxiv.org/abs/2305.06599)):** Sequence/branch/loop reasoning beat NL CoT by **up to +13.79% Pass@1**.

6. **Language Choice: English Still Has a Structural Advantage**
   - 2024–2026 studies (Kang et al., *BRIDGE*, *MRRE*) confirm frontier models and reasoning models (DeepSeek-R1, Qwen, GPT, Claude) operate in English-centric latent reasoning spaces and suffer a double tax (reasoning drift + higher tokenization cost) in non-English prompts.

### B. What the Frontier Labs Officially Recommend

| Lab / Model Family | Official Guidance & Key Papers |
| :--- | :--- |
| **Anthropic (Claude 3.5–4.6)** | **XML tags for semantic structure & boundaries** (`<instructions>`, `<context>`, `<examples>`) + **Markdown for content/presentation**. Claude is explicitly trained on XML tags to separate instructions from untrusted data. |
| **OpenAI (GPT-4.1, o1/o3, GPT-5)** | **Instruction Hierarchy** ([arXiv:2404.13208](https://arxiv.org/abs/2404.13208)): System > User > Tool > Third-Party (+63% prompt-extraction defense). **GPT-4.1/GPT-5 guides:** Markdown for macro headers, XML for nesting/metadata/scoping (`<persistence>`, `<context_gathering>`), **explicitly avoid JSON for bulk long-context documents** (performs poorly). For **o1/o3**: keep prompts simple/zero-shot; do not prescribe manual CoT. |
| **DeepSeek (R1 & V3)** | **DeepSeek-R1** ([arXiv:2501.12948](https://arxiv.org/abs/2501.12948)): Minimal, direct zero-shot prompts in the user message; **avoid system prompts, few-shot examples, and manual CoT** (they interfere with RL-trained `<think>` tokens). Specify *output* constraints only. **DeepSeek-V3**: responds well to structured XML system prompts. |
| **Google (Gemini)** | Consistent **XML tags** or **Markdown**—pick one convention per prompt and avoid mixing haphazardly. Use the dedicated `system_instruction` API field without an outer `<system_instruction>` wrapper. |

### C. Token Efficiency Comparison (BPE Tokenizers)

| Format | Token Cost vs. Pretty JSON | Best Use Case | Primary Weakness |
| :--- | :--- | :--- | :--- |
| **CSV** | **~50–60% fewer** | Flat tabular inputs | No nesting/hierarchy |
| **TOON** (`toonformat.dev`) | **~30–60% fewer** (~40–46% avg) | Uniform arrays / SQL / API lists (70–74% accuracy vs. JSON's 65–70%) | Loses edge on irregular/deeply nested data |
| **Markdown** | **~30–38% fewer** | Prose instructions, macro structure, human-AI docs | Weak untrusted-data boundary isolation |
| **YAML** | **~20–30% fewer** (~10% more than MD) | Configs, skill frontmatter, structured metadata | Whitespace/indentation fragility |
| **JSON (Compact)** | **~15–25% fewer** | API payloads, **final model outputs** | Syntax/escaping overhead |
| **JSON (Pretty)** | **Baseline (0%)** | Debugging, tool schemas | ~25–30% tokens wasted on punctuation/whitespace |
| **XML** | **More tokens than JSON** (+40–80% vs. MD) | Prompt section boundaries, RAG isolation, security | Closing-tag token tax |

---

## 2. Is MCP "Just a Skill"? — The 4-Layer Agent Stack

**No.** Saying MCP is "just instructions" confuses **runtime connectivity/execution** with **procedural knowledge**. Under the Linux Foundation's **Agentic AI Foundation (AAIF)**, the industry has converged on four distinct, complementary layers:

| Layer | Standard / Mechanism | What It Does | Runtime & Auth | Analogy |
| :--- | :--- | :--- | :--- | :--- |
| **1. Model Primitive** | **Tool Calling / JSON Schema** | Model-API contract for structured function arguments | Stateless per turn; host handles auth | CPU instruction set |
| **2. Connectivity & Execution Protocol** | **MCP** ([modelcontextprotocol.io](https://modelcontextprotocol.io)) | JSON-RPC 2.0 protocol exposing **Tools**, **Resources**, **Prompts**, plus **Sampling**, **Roots**, **Elicitation** | **Stateful session** (stdio / Streamable HTTP); native **OAuth 2.1**, user-scoped permissions, audit logs | USB-C / network plumbing |
| **3. Procedural Knowledge & Workflows** | **Agent Skills (`SKILL.md`)** ([agentskills.io](https://agentskills.io)) | Modular domain playbooks + bundled `scripts/`, `references/`, `assets/` loaded via **3-phase progressive disclosure** | **Stateless files** on disk; executes via CLI or MCP | Employee onboarding manual + helper scripts |
| **4. Repo / Session Context** | **`AGENTS.md`**, **`CLAUDE.md`**, **`.cursor/rules/*.mdc`** | Always-on (or glob-scoped) project invariants & build/test commands | Static Markdown injected at session start | Project README for agents |

### The MCP Context-Bloat Problem & Benchmarks
Naive MCP dumps every server's JSON Schema tool definitions upfront (often **10,000–50,000+ tokens** before the user types a word) and routes massive intermediate payloads back through context.
- **Anthropic — *Code execution with MCP*** ([anthropic.com](https://www.anthropic.com/engineering/code-execution-with-mcp)): Presenting MCP tools as a discoverable code API cut a Google Drive → Salesforce workflow from **~150,000 tokens to ~2,000 tokens (98.7% reduction)**.
- **Cloudflare — *Code Mode*** ([blog.cloudflare.com/code-mode](https://blog.cloudflare.com/code-mode)): Collapsing 2,500+ Cloudflare API endpoints into `search()` + `execute()` over TypeScript definitions dropped upfront schema overhead from **>1.17 million tokens to ~1,000 tokens (99.9% reduction)**.
- **Anthropic — *Tool Search Tool***: Deferring tool schemas cut multi-tool catalog tokens by **~85%** and boosted MCP eval accuracy on **Claude Opus 4 (49% → 74%, +25 pp)** and **Claude Opus 4.5 (79.5% → 88.1%, +8.6 pp)**.
- **Scalekit MCP vs. CLI Benchmark**: On GitHub tasks, naive MCP used **4×–32× more tokens** than `gh` CLI (e.g., 44,026 vs. 1,365 tokens; projected $55.20 vs. $3.20 per 10k ops) with **72% vs. 100% reliability**.
- **Agent Skills' 3-Phase Progressive Disclosure**:
  1. *Discovery:* YAML `name` + `description` (~30–100 tokens/skill).
  2. *Activation:* Full `SKILL.md` loads only when triggered.
  3. *Execution:* `scripts/` run in a sandbox—raw script code never enters the context window, only stdout/stderr.

### Do `AGENTS.md` and `SKILL.md` Actually Help? (2026 Empirical Studies)
- **ETH Zurich / LogicStar.ai — *Evaluating AGENTS.md*** (Feb 2026, [arXiv:2602.11988](https://arxiv.org/abs/2602.11988)):
  - **LLM-generated `AGENTS.md` files HURT success rate (~-3%)** while increasing inference cost by **>20%** (1.6×–2.5× more tool calls).
  - **Human-written `AGENTS.md` files gave only ~+4% lift**, mostly from non-inferable build/test commands.
- **SkillsBench** (Feb 2026, [arXiv:2602.12670](https://arxiv.org/abs/2602.12670)):
  - **Curated `SKILL.md` packages raised pass rates from 33.9% → 50.5% (+16.6 pp)** across 87 tasks and 18 model–harness configs; smaller models with curated skills matched larger models without them.
  - **Self-generated / cold-start skills failed** to improve average performance; focused skills (**≤3 modules**) beat monolithic doc dumps.

---

## 3. Beyond Markdown: 5 Alternative Paradigms for Expressing Skills (2024–2026)

| Paradigm | Representative Tools / Papers | Strengths | Why It Hasn't Replaced `.md` Everywhere |
| :--- | :--- | :--- | :--- |
| **1. Structured Prompt DSLs** | **POML** (Microsoft, [arXiv:2508.13948](https://arxiv.org/abs/2508.13948)), **PDL** (IBM, [arXiv:2410.19135](https://arxiv.org/abs/2410.19135)), **BAML**, **DSPy**, **Guidance** | Typed schemas, CSS-like separation of semantics/format (POML), IDE tooling, constrained decoding | Toolchain friction; constrained decoding needs logit access and can hurt reasoning if over-applied |
| **2. Code-as-Skill** | **Voyager** ([arXiv:2305.16291](https://arxiv.org/abs/2305.16291)), **CodeAct** ([arXiv:2402.01030](https://arxiv.org/abs/2402.01030)), **ToolMaker** ([arXiv:2502.11705](https://arxiv.org/abs/2502.11705)) | Deterministic execution, unit-testable, zero prose ambiguity, composable | Needs a sandbox; bad for fuzzy judgment, policy, or open-ended heuristics |
| **3. Procedural Memory** | **Agent Workflow Memory** ([arXiv:2409.07429](https://arxiv.org/abs/2409.07429)), **SkillRL** ([arXiv:2602.08234](https://arxiv.org/abs/2602.08234), +15.3%), **Letta/MemGPT**, **Mem0** | Continuous learning from live trajectories without retraining | Risk of **skill rot / retrieval noise**; hard to audit or `git diff` |
| **4. Model-Native (Weights / Activations)** | **S-LoRA** ([arXiv:2311.03285](https://arxiv.org/abs/2311.03285)), **LoRAX**, Soft Prompts, Context Distillation, Activation Steering ([arXiv:2310.1405](https://arxiv.org/abs/2310.01405)) | Near-zero runtime prompt token cost; strong style/domain baking | **Zero cross-model portability** (breaks on every model upgrade), unavailable on closed frontier APIs, opaque/un-debuggable tensors; prompt caching eroded the cost argument |
| **5. Automated Skill Compilation** | **GEPA** (ICLR 2026 Oral, [arXiv:2507.19457](https://arxiv.org/abs/2507.19457)), **DSPy MIPROv2** ([arXiv:2406.11695](https://arxiv.org/abs/2406.11695)), **TextGrad** ([arXiv:2406.07496](https://arxiv.org/abs/2406.07496)) | Compiles readable text skills for a specific model; GEPA beats RL (GRPO) by 6–20% with **35× fewer rollouts** | Requires eval datasets + deterministic verifiers; needs re-compilation on model swaps |

---

## 4. Why Are We Still Using `.md` Files—and Where Do They Break?

### Why Markdown Survives
1. **3-Stage Training Bias:** Pre-training (GitHub READMEs, docs, Stack Overflow) + SFT traces + RLHF preference models (proven in **LMSYS's *Style Control*** study, Aug 2024) heavily reinforce Markdown as the native "instruction register."
2. **BPE Tokenization Efficiency:** Uses **30–38% fewer tokens than JSON** and **40–80% fewer than XML**.
3. **Dual-Audience Ergonomics:** Clean `git diff`s, trivial PR reviews, zero compile step, universal portability across Claude, GPT, Gemini, and open-weight models.

### Where `.md` Demonstrably Fails
1. **Context Rot:** **Chroma Research** (July 2025, 18 models, ~195k calls) proved *every* frontier model degrades as input length grows, even on trivial tasks.
2. **Instruction Load Ceiling:** **IFScale** ([arXiv:2507.11538](https://arxiv.org/abs/2507.11538)) showed frontier models degrade noticeably past **150–200 simultaneous instructions**, averaging only **68% at 500 instructions**.
3. **Out-of-Distribution & Multi-Turn Decay:** **IFBench** ([arXiv:2507.02833](https://arxiv.org/abs/2507.02833)) dropped frontier models below **50%** on novel constraints; **Multi-IF** ([arXiv:2410.15553](https://arxiv.org/abs/2410.15553)) showed `o1-preview` falling from **87.7% → 70.7%** by Turn 3.
4. **Long-Horizon Policy Collapse:** **Surge AI's `HANDBOOK.md`** (July 2026, [arXiv:2607.25398](https://arxiv.org/abs/2607.25398)) found frontier models struggled to clear **25% strict pass rate** on 20–124 page rulebooks, failing via *Plausible Override*, *Caveat Decay*, and *Phantom Compliance*.
5. **Advisory, Not Enforced:** `.md` is a soft natural-language channel—easily overridden by prompt injection or ignored under pressure.

---

## 5. Practical Blueprint: The Best Way to Express a Skill Today

If you want to beat plain `.md` without losing portability:
1. **Discovery Layer (YAML Frontmatter):** Keep trigger metadata (`name`, `description`) under ~100 tokens so skills stay out of context until needed.
2. **Structure Layer (XML + Concise Markdown):** Wrap hard constraints, workflows, and examples in semantic XML tags (`<constraints>`, `<workflow>`, `<examples>`), write crisp imperative Markdown inside, and stay under **200–500 lines** (≤3 focused modules). Use pseudocode/typed steps for complex branching logic.
3. **Execution Layer (Bundled Code / CLI / MCP Code Mode):** Move every deterministic step (validation, parsing, API loops, security checks) out of prose into **executable scripts**, **hooks/linters**, or **MCP wrapped in Code Mode / Tool Search**.
4. **Optimization Layer (Optional for High-Stakes Skills):** Build a small eval set with deterministic verifiers and compile/tune the skill prose for your target model using **GEPA / DSPy**.
