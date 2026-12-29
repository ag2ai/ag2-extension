# Publishing ag2-extensions

## One-time setup

Restrict the GitHub environment `pypi` to the `main` branch. Register a
[PyPI pending publisher](https://pypi.org/manage/account/publishing/)
for project `ag2-extensions`, GitHub owner `ag2ai`, repository
`ag2-extensions`, workflow `publish.yml` and environment `pypi`.
Confirm ownership by the `ag2ai` PyPI organization after the first upload.
The workflow uses Trusted Publishing and needs no stored PyPI token.

## Release

1. Confirm the version in `pyproject.toml` is unpublished. For a version
   bump, run `uv version <version>` and merge the metadata and lockfile via PR.
2. Wait for Checks to pass on the intended commit on `main`.
3. Open **Actions → Publish to PyPI → Run workflow**. Select `main` and
   enter the exact version without a leading `v`. This publishes to live PyPI.
4. Verify the wheel and source archive on
   [PyPI](https://pypi.org/project/ag2-extensions/#files).
