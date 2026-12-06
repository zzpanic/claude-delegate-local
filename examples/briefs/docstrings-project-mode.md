# Add docstrings to public functions in src/calc

## Goal

Add a one-paragraph Google-style docstring to every public function (name not starting with `_`)
in the 4 files under `src/calc/` that lacks one. There are 4 files. Do all 4.

## Context

Match the existing docstring style in `src/calc/round.py`, which already has them.

## Inputs

- C:\git\app\src\calc\ — the four .py files to edit
- C:\git\app\src\calc\round.py — style reference

## Constraints

- Change docstrings only. Do not change code, imports, or formatting.
- Write files in this order, one Write/Edit call per file: add.py, mul.py, div.py, pow.py.

## Output contract

`RESULT.md` is a manifest: one line per file changed, `path — N docstrings added`.

## Done when

- Every public function in the 4 files has a docstring.
- RESULT.md has exactly one line per changed file.
