# Development, Testing & Building

## Environment Setup

This project uses [`uv`](https://docs.astral.sh/uv/) with Python 3.11+ (see [`pyproject.toml`](../../pyproject.toml)).

```bash
uv sync
```

## Running Tests & Linter

The test suite uses lightweight synthetic 3D CT phantoms, so it runs in seconds without requiring the 1.1 GB DICOM dataset on disk:

```bash
uv run pytest
```

Lint and check formatting with `ruff` (configured in `pyproject.toml`, excluding `asg-3/` and `scripts/`):

```bash
uv run ruff check
```

## Building the Standalone Executable

To build the single-file viewer executable (`dist/sct-validator.exe` on Windows, `dist/sct-validator` on macOS/Linux):

```bash
uv run --group build python build_exe.py
```

On Windows, `build_exe.py` automatically moves an in-use `dist/sct-validator.exe` aside if it is currently locked by a running instance.

## Reproducing the Optuna Registration Strategy Search

The 4-stage rigid registration method (*Hybrid #34*) was selected via a two-phase Optuna search over 32 synthetic ground-truth cases (`asg-3/data_synthetic/`) plus the 5 task patients (`asg-3/task3data/`):

```bash
uv run python -m scripts.search_best_rir_strategy --help
```

For HPC execution (MetaCentrum PBS), see `scripts/run_strategy_search.pbs`. Detailed search outputs and charts are stored in `outputs/strategy_search/`.
