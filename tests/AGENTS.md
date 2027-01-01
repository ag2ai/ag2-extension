# tests/ Guidelines

Run `just test tests/<extension>` for the affected extension. Follow the repository's root `AGENTS.md` for checks with and without extras.

## Testing conventions

Test through the public API. Exercise the behavior a user observes, not how the implementation happens to produce it.

- Use `ag2.testing.TestConfig` to script LLM responses in agent tests. Wrap it in `ag2.testing.TrackingConfig` to verify messages sent to the model, including user input and tool results.
- Use `ag2.testing.Gate` to synchronize concurrent calls instead of relying on sleeps.
- Use the shared `context` fixture from `tests/conftest.py`. For `Variable` parameters, cover both a value resolved from context and a missing key raising `KeyError`.

## No monkeypatching internals

Do not use pytest's `monkeypatch` fixture or `pytest.MonkeyPatch`. Test through public configuration, injected collaborators, or a local test server. For tests that exercise environment variables, pass an explicit `env=` to a subprocess.

Do not use `setattr` or `unittest.mock.patch` to replace a private function, method, or attribute. Trigger failure paths through public collaborators. For example, return an error response from the local server rather than patching an SDK's private request method.

For SDK tests, use `run_module` or `run_sdk_cases` from `tests/_helpers.py` to isolate process settings. Pass only the configuration the child needs. Use loopback endpoints and test credentials, never a developer's real account.

## Assertions and structure

- Compare whole results. For partial matches, use `IsPartialDict({"role": "assistant"})` with a dictionary, not keyword arguments. Avoid long chains of field and index lookups.
- Keep imports at module level. Guard optional SDK tests with `pytest.importorskip` before importing the SDK or dependent modules so collection works without extras.
- Use plain functions for standalone tests. Group related tests in a class and put shared markers on the class. Do not wrap a single test in a class.
- Use descriptive test and class names instead of banner comments.
