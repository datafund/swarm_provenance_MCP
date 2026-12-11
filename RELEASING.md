# Releasing swarm-provenance-mcp

One version tag publishes three things:

- the Python package on PyPI, [`swarm-provenance-mcp`](https://pypi.org/project/swarm-provenance-mcp/), through `.github/workflows/publish.yml`
- the Docker image on GitHub Container Registry, `ghcr.io/datafund/swarm-provenance-mcp`, through `.github/workflows/docker-publish.yml`. Only a release tag publishes the image; pushes to `main` build and start it in the `Tests` workflow without pushing it
- the listing `io.github.datafund/swarm-provenance-mcp` in the official [MCP Registry](https://registry.modelcontextprotocol.io), from `server.json`, through the "Publish to MCP Registry" job in `publish.yml` (after the PyPI job)

No API token is stored anywhere. PyPI trusts the workflow file `publish.yml` running in the GitHub environment `pypi` (trusted publishing). The image push uses the workflow's own `GITHUB_TOKEN` in the GitHub environment `ghcr`. The MCP Registry trusts the workflow's GitHub identity (OIDC) for names under `io.github.datafund/`.

## Release steps

1. **Choose the version.** Use `MAJOR.MINOR.PATCH`. Look at what changed since the last tag:

   ```bash
   git fetch --tags
   git log --oneline "$(git describe --tags --abbrev=0 origin/main)"..origin/development
   ```

2. **Set the version on `development`.** In a pull request into `development`, change the version, for example to `0.3.1`, in all of these places:

   - `pyproject.toml` (`version`)
   - `uv.lock`: after changing the version in `pyproject.toml`, run `uv lock` with uv 0.13.14 (for example `uvx --from uv==0.13.14 uv lock`) and commit `uv.lock`. Do not edit `uv.lock` by hand, even though the `git grep` below finds its version line. Until the lock is regenerated, `uv sync --locked` in CI and `uv lock --check` in the release build fail.
   - `server.json`: the top-level `version`, the `pypi` package `version` and the tag at the end of the `oci` package `identifier`
   - `swarm_provenance_mcp/__init__.py` (`__version__`) and the `default` of `mcp_server_version` in `swarm_provenance_mcp/config.py`
   - `Dockerfile` (`ARG VERSION`), `docker-compose.yml` (`VERSION`) and the `MCP_SERVER_VERSION` line in `.env.example`
   - the examples in `README.md` (Docker build), `CLAUDE.md` (`MCP_SERVER_VERSION` default) and `docker/mcp-registry/readme.md` (pin example)

   Find them with `git grep -n -F "<old version>"`. `tests/test_publish.py` fails when `server.json` and `pyproject.toml` disagree. The pull request's "Package check" builds the package and runs the same checks as the release.

3. **Merge `development` into `main`.** Open a pull request from `development` to `main` and merge it when the checks pass.

4. **Tag the merge commit on `main` and push the tag.** The tag is the version with a leading `v`:

   ```bash
   git fetch origin
   git tag v0.3.0 origin/main
   git push origin v0.3.0
   ```

   Only maintainers can create `v*` tags (ruleset "Release tags").

5. **Approve the PyPI publish and the image push.** The tag starts two workflow runs, and each waits for a required reviewer:

   - Actions > Publish > the run for the tag. The "Publish to PyPI" job waits in the `pypi` environment. Click "Review deployments", select `pypi`, approve.
   - Actions > Build and Publish Docker Image > the run for the tag. The `Tests` workflow runs first (unit tests, fresh-install start, image start). When it passes, the "Push image to GHCR" job waits in the `ghcr` environment. Click "Review deployments", select `ghcr`, approve.

   The approved job rebuilds the image from the tagged commit for amd64 and arm64 and pushes it. It reuses a build cache entry if one is available to the tag (for example from an earlier run of the same tag); otherwise it builds without one. It is not the exact image that the `Tests` workflow started, and arm64 is built but not started. It pushes the version tag (`0.3.0`); for a final release also `0.3` when no higher `0.3.x` final release exists, and `latest` when no higher final release exists. A pre-release tag such as `v0.4.0rc1` pushes only `0.4.0rc1`.

   After the PyPI job, the "Publish to MCP Registry" job waits until the new PyPI version and the Docker image exist (up to 30 minutes), then publishes `server.json`. It needs no approval. Approve both deployments within those 30 minutes.

6. **Check the result.**

   ```bash
   pip index versions swarm-provenance-mcp      # shows the new version
   # starts the published package and asks it for its tool list (no gateway needed)
   SWARM_GATEWAY_URL=http://127.0.0.1:9 python scripts/mcp_stdio_smoke.py -- uvx swarm-provenance-mcp@0.3.0
   docker pull ghcr.io/datafund/swarm-provenance-mcp:0.3.0
   # for a final release: latest names the same image (the same digest)
   docker buildx imagetools inspect ghcr.io/datafund/swarm-provenance-mcp:0.3.0 | grep Digest
   docker buildx imagetools inspect ghcr.io/datafund/swarm-provenance-mcp:latest | grep Digest
   # starts the published image and asks it for its tool list
   python scripts/mcp_stdio_smoke.py -- docker run -i --rm -e SWARM_GATEWAY_URL=http://127.0.0.1:9 ghcr.io/datafund/swarm-provenance-mcp:0.3.0
   # the registry listing shows the new version
   curl -s "https://registry.modelcontextprotocol.io/v0/servers?search=io.github.datafund/swarm-provenance-mcp"
   ```

7. **Write the GitHub release** (optional): Releases > Draft a new release, choose the tag, generate the notes.

## Dry run on TestPyPI

To try the build and the upload without touching PyPI: Actions > Publish > Run workflow, check "testpypi", run. It builds and checks the package and publishes it to [TestPyPI](https://test.pypi.org/project/swarm-provenance-mcp/). TestPyPI keeps every version, so a second dry run of the same version skips the files already there.

## What the release build checks

Every build (the pull request "Package check" and the release) runs:

- `twine check --strict` on the sdist and the wheel (metadata and README rendering)
- `scripts/check_dist.py`, which fails when an archive holds a `.env*` file, a `*.key` file, `.claude/`, `tests/` or `user-tests/`; when the name is not `swarm-provenance-mcp`; when the `swarm-provenance-mcp` command is missing; or when `server.py`, `SKILLS.md` or the contract ABI is missing
- on a tag only: the tag must be on `main` and must equal `v` + the built version

## When something fails

| Symptom | Cause and fix |
|---|---|
| "tag vX.Y.Z does not match the built version" | `version` in `pyproject.toml` differs from the tag. Delete the tag (a maintainer can), fix the version through steps 2 and 3, tag again. |
| "is not on main; only tags on main are published" | The tag points at a commit that is not on `main`. The PyPI build and the image job both check this. Tag `origin/main` instead. |
| PyPI upload fails with "invalid-publisher" or a trusted-publishing error | The PyPI publisher settings do not match. They must be: owner `datafund`, repository `swarm_provenance_MCP`, workflow `publish.yml`, environment `pypi`. Renaming the workflow file or the environment breaks publishing. |
| The PyPI job waits forever | Nobody approved it. See step 5. |
| The "Push image to GHCR" job waits forever | Nobody approved it in the `ghcr` environment. See step 5. |
| `latest` or `0.3` did not move | The tag is a pre-release, or a higher final release tag exists on `main` (for `0.3`: a higher `0.3.x`). Tags that are not on `main` do not count. The job log of "Decide the release tags" shows `final`, `newest_in_series` and `latest`. |
| "File already exists" on PyPI | That version was published before. PyPI never accepts the same version twice: raise the version and release again. |
| Registry job: "server.json versions … differ from the tag version" | `server.json` still names the old version. Raise it in all three places (step 2) and release a new version. |
| Registry job times out waiting for PyPI or the image | The PyPI job or `docker-publish.yml` failed or was not approved. Fix that run; then re-run the failed registry job from the Actions page. |
| Registry rejects the PyPI package (ownership) | The published README lacks the line `mcp-name: io.github.datafund/swarm-provenance-mcp`. It is read from the package on PyPI, so the fix needs a new release. |
| Registry rejects the image (ownership) | The image lacks the label `io.modelcontextprotocol.server.name` in the `Dockerfile`. Same: new release. |
| Registry login fails | `id-token: write` is missing from the registry job, or the repository is no longer under the `datafund` GitHub organization. |
| Registry says the version already exists | A version is published once. Raise the version. |

## One-time setup (already done, December 2026)

Recorded so it can be checked or redone:

1. **PyPI:** a trusted publisher for project `swarm-provenance-mcp` with owner `datafund`, repository `swarm_provenance_MCP`, workflow `publish.yml`, environment `pypi`. The same on TestPyPI with environment `testpypi`.
2. **GitHub environments** (Settings > Environments):
   - `pypi`: required reviewer, deployments only from tags matching `v*.*.*`
   - `ghcr`: required reviewer, deployments only from tags matching `v*.*.*`. Create it before the first release tag that runs the new `docker-publish.yml`: if it does not exist, GitHub creates it on first use without a reviewer, and the image is pushed without approval.
   - `testpypi`: no rules
3. **Tag ruleset** (Settings > Rules > Rulesets): "Release tags" on `refs/tags/v*`, restricting creation, update and deletion; only repository admins bypass it.
4. **MCP Registry:** nothing to set up. The name `io.github.datafund/swarm-provenance-mcp` is proven by the workflow's GitHub identity, the `mcp-name:` line in `README.md` and the image label in the `Dockerfile`. The publisher binary is pinned in `publish.yml` (`MCP_PUBLISHER_VERSION`); raise it deliberately.

## The lockfile (uv.lock)

`pyproject.toml` declares version ranges, and the published wheel keeps them. `uv.lock` records one exact version, with hashes, of every dependency for Python 3.10 and later, including the `dev`, `test` and `security` extras and the `ci` dependency group. CI, local development and the Docker image install from it, so two runs of the same commit get the same packages.

- uv version: 0.13.14. CI installs it with `astral-sh/setup-uv` (`version: "0.13.14"`), and the `Dockerfile` takes `uv` from the image `ghcr.io/astral-sh/uv:0.13.14`, pinned by digest. Make the lock with the same version (for example `uvx --from uv==0.13.14 uv lock`). To move to another uv version, change it everywhere at once: `git grep -n -F <old version> -- ':!uv.lock'` finds every place. They are the `version:` line of each setup-uv step in `.github/workflows/tests.yml`, `.github/workflows/regression_tests.yml` and `.github/workflows/publish.yml`; the uv image tag and its digest in `Dockerfile`; the setup instructions in `README.md`, `AGENTS.md` and `CLAUDE.md`; this file, `RELEASING.md`; and the `UV_VERSION` constant in `tests/test_lockfile_329.py`. Then run `uv lock` with the new version and commit `uv.lock`. `tests/test_lockfile_329.py` fails while these places disagree. Dependabot updates the setup-uv action, not the uv version it installs.
- After any change to the dependencies or the extras in `pyproject.toml`, and after a version bump (release step 2), run `uv lock` and commit `uv.lock` in the same pull request. `uv sync --locked` in CI, `uv lock --check` in the release build and `tests/test_lockfile_329.py` fail while `uv.lock` does not match `pyproject.toml`.
- To update one dependency within its range: `uv lock --upgrade-package <name>`. To update all of them:

  ```bash
  uv lock --upgrade
  ```

  Run the tests on the result before you merge it. Dependabot (`uv` entry in `.github/dependabot.yml`) opens these updates against `development` every week.
- The release build: `publish.yml` runs `uv lock --check` before it builds the package, and builds the wheel and the sdist with the pinned `build` and `twine`. The Docker image installs the dependencies from `uv.lock` with `pip install --require-hashes`, then the package itself with `--no-deps`.
- Advisories: the "Security audit" job in `regression_tests.yml` runs `pip-audit` (pinned in the `ci` group) on a `pylock.toml` export of the whole lock and fails on a finding. If it finds one, update the package with `uv lock --upgrade-package <name>` when a fixed version fits the ranges in `pyproject.toml`; if none does, report it in an issue. Do not add an ignore rule without one. `safety` was removed from the `security` extra in #329: it requires `filelock` below 4.0, and the advisory fixes for `filelock` are only in 4.x.
- The `install-smoke` job in `tests.yml` still installs with `pip install .` from the version ranges on purpose: it checks what a user who installs the package gets.
