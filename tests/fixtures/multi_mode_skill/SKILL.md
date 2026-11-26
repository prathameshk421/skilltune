---
name: doc-craft
description: Audit, tailor, and build crisp technical project summaries without AI slop, raw CLI flags, or fabricated scale numbers. Use whenever the user asks to write, edit, or audit a technical profile or project summary.
---

# Doc Craft

## Core Rules
- Hard-banned words: `spearheaded`, `leveraged`, `synergistic`, `seamlessly`, `utilizing`, `cutting-edge`.
- Ban raw CLI flags (`--flag`) in final bullet text.
- No em-dash spam (`---`, max 2).
- Never fabricate metrics or claim unverified scale.
- See [references/style-guide.md](references/style-guide.md) for concrete examples.

## Workflows

### Mode A: Audit Existing Doc
1. Read the target document in full.
2. Flag banned words, raw CLI flags, and unverified metrics.
3. Rewrite in plain active English.

### Mode B: Tailor to Spec
1. Extract required capabilities from the target spec.
2. Map real project overlaps honestly without inventing skills.
3. Surface genuine gaps plainly.

### Mode C: Add New Project
1. Read the project README and code.
2. Distill to 3 crisp bullets covering problem, architecture, and verified outcome.

## Verification Gate
Run the local checker script before finishing:
```bash
python3 -I scripts/check_doc.py <target_file>
```
