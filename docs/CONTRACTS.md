# Contracts

A contract is documentation that a test keeps honest. It says what a piece of code needs
and what it promises, in words short enough to read before reading the code. This is
design by contract after Meyer, with the vocabulary of the RESOLVE tradition: a
**convention** is a representation invariant, a **correspondence** is an abstraction
function (what the hidden state stands for).

## Where

A `Contract:` block at the end of the docstring, after the existing text. A class gets
one for its hidden state; each method that matters gets one for the call.

## Clauses

- `requires`: the caller's duty. If it is not met, the code owes nothing.
- `ensures`: the function's promise when the `requires` held.
- `updates`: what may change. Everything else is left as it was.
- `#x`: the value x had at the call, so `stream = #stream + samples`.
- For a class with hidden state: `model` (the simple thing it stands for),
  `convention` (what is always true of the real fields) and `correspondence` (how the
  fields map to the model).

## Rules

- **Edges are total.** Code that reads outside data (files, users, drivers, another
  process) has no `requires`: its `ensures` covers every bad input. `requires` belongs
  to inner code, whose callers are ours.
- **Every clause has a seeded property test** in `tools/test_contract_<module>.py`: a
  plain script in the house style (a `check()` helper, a `failures` list, exit 1 on
  failure, no new dependency). **Each test was seen red once**, by breaking the code on
  purpose in a throwaway copy.
- **A contract states what the code does.** Where the code has a hole, the contract says
  so, as a `requires` the caller must meet or as the true `ensures`; it does not promise
  what the code does not do. The fix is a separate change.
- **No contract checks at run time on the audio thread.** `assert` is stripped by the
  build (`optimize=1` in `Ascolta.spec`), so it is never a contract check. A guard the
  program needs is real code.
- **A pull request that changes a contract says so in its body.**

## Where a contract cannot reach

Threads, timing, the UI and sound. A contract describes a call that nothing overlaps.
A torn read is concurrency: it stays with the threaded tests
(`tools/test_w1_core_ringbuffer.py`), and a missed deadline or a click with other tests
and the Owner's ear. Behaviour outside a `requires` is owed nothing, so a contract may
name it in a note but no test pins it.

## Where they are so far

`ascolta/core/ringbuffer.py`, `ascolta/core/preamp.py` (`db_to_lin`, `_clamp_db`) and
`ascolta/utils/settings.py` (`_finite`, `_as_bool`, `_coerce`, `_validate`).
Run any test with `python tools/test_contract_<module>.py`; CI runs them all.
