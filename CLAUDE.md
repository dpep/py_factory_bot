# factory_bot

Test data for Python: factories as decorated functions, with a pytest plugin.

## Design principles

Every change is judged against these, in this order.

1. **Hard to get silently wrong.** A mistake fails loudly at the earliest point that can see it: when the factory is defined, then when it builds, never as plausible wrong data. A check that might refuse valid code stays quiet instead; when in doubt, narrow the check rather than add an exception.
2. **Errors say how to fix it.** An error names the factory and attribute (and file:line where known), says what's wrong, and shows what to write instead, as code that works when pasted. An agent or a developer should get back on track in one read.
3. **Reproducible.** A test gets the same data alone, in the suite, in any order, and in parallel. Randomness is seeded per test, and nothing leaks between tests.

Fewer concepts beat more capability: if a change makes a rule longer to state, look for a simpler one.

## Working here

- Gate before every commit: `script/check.sh` (pytest with coverage, pyright, ruff check, ruff format --check). CI also runs Python 3.11–3.15 and a lowest-dependencies job, so run the full suite on 3.11 and 3.14 for changes that inspect signatures or bytecode.
- Code blocks in README.md and docs/ run as tests (tests/test_docs.py); a `<!-- doctest: NAME -->` marker hands a block to a named test.
- New behavior gets a test watched failing first. User-facing changes get a CHANGELOG entry under `## Unreleased`; anything that newly raises on code that worked goes under "What you must do".
- factory_boy is a dev dependency only (for `as_factory_boy()` and interop tests); factory_bot must never import it at runtime.
