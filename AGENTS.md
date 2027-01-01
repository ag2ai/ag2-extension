# AG2 Extension Development Guidelines

## Code Style Guidelines

- Keep imports at module level in both `ag2_extension/` and `tests/`. Do not import inside functions or methods. Ruff enforces this with `PLC0415`.
- Put type-only imports under a module-level `if TYPE_CHECKING:` and quote forward references. Do not use `from __future__ import annotations`.
- For optional SDKs, import the SDK at the top of the extension's implementation module. Handle `ImportError` in the public package's `__init__.py` with `missing_additional_dependency` and the correct `ag2-extension[<extra>]` install hint. See `ag2_extension/daytona/__init__.py`.
- Keep runtime helpers at module level rather than defining them inside functions on each call.
- Avoid mutable global state. Perform I/O at runtime, not at import time or in `__init__`.
- Use `pathlib.Path` internally for local files and accept `str | os.PathLike[str]` in public signatures.
- Annotate `@contextmanager` and `@asynccontextmanager` functions with `Generator[T]` and `AsyncGenerator[T]` from `collections.abc`, not `Iterator[T]` or `AsyncIterator[T]`.

## Extensions

- Re-export public implementations from the extension's `__init__.py` and list them in `__all__`. Use `ag2_extension`, not the legacy `ag2.extensions` namespace.
- Declare third-party SDKs in the extension's extra in `pyproject.toml`. Verify that unrelated extensions remain importable without that extra.
- When a parameter accepts `Variable`, resolve it against the current context. Test both successful resolution and a missing variable.

## Verification

- Run `uv run --locked ruff check`, `uv run --locked ruff format --check` and `uv run --locked mypy`.
- Run the affected tests with their extras installed. For dependency or import changes, also run `uv run --isolated --locked --no-default-groups --group test pytest` to check the minimal installation.
- Before opening a PR, verify the diff and describe the actual behavior change, tests run and any unverified scenarios.
