# factory_bot

Test data for Python: factories as decorated functions, with a pytest plugin.

## Design principles

Judge every change against these three.

1. **Reproducible.** A test gets the same data alone, in the suite, in any order, and in parallel. Randomness is seeded per test and per fixture, and nothing leaks between tests. Example: a module-scoped fixture's `fake.seed()` covers that fixture only, not whichever test happens to set it up.
2. **Errors say how to fix it.** An error names the factory and attribute (and file:line where known), says what's wrong, and shows what to write instead, as code that works when pasted. One read should get a developer or an agent back on track. Example: `author__name="Bea"` on an association is an error suggesting `author=association("author", name="Bea")`.
3. **Hard to get silently wrong.** A mistake fails loudly at the earliest point that can see it: when the factory is defined, else when it builds, never as plausible wrong data. Example: a factory body that returns a value is an error, not a value dropped. A check that might refuse valid code stays quiet instead; when in doubt, narrow the check rather than add an exception to it.

Fewer concepts beat more capability: if a change makes a rule longer to state, look for a simpler one.

## Working here

- Gate before every commit: `script/check.sh` (pytest with coverage, pyright, ruff check, ruff format --check).
- CI runs that gate on every Python version it supports, plus the test suite on the oldest version with the lowest dependency versions pyproject.toml allows. If a change inspects signatures or bytecode, run the suite on the oldest and newest CI versions locally.
- docs/cheatsheet.md is the whole API on one page: read it first, and update it in the same change as anything that alters the public API or what gets refused.
- Python code blocks in README.md and docs/ run as tests (tests/test_docs.py). A `<!-- doctest: NAME -->` line above a block hands it to a named test; `<!-- skip-doctest -->` leaves it unrun.
- New behavior gets a test watched failing first.
- User-facing changes get a CHANGELOG entry under `## Unreleased`, in "What you must do", "Added" or "Changed". Anything that newly raises on code that worked goes in "What you must do": lead with the fix, then "Applies if ..." to say who it affects.
- factory_boy is a dev dependency only. factory_bot imports it only inside `as_factory_boy()`; everywhere else it recognizes factory_boy objects through `sys.modules`, never an import.
