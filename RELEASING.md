# Releasing swarm-provenance-mcp

One version tag publishes two things:

- the Python package on PyPI, [`swarm-provenance-mcp`](https://pypi.org/project/swarm-provenance-mcp/), through `.github/workflows/publish.yml`
- the Docker image on GitHub Container Registry, `ghcr.io/datafund/swarm-provenance-mcp`, through `.github/workflows/docker-publish.yml`

No API token is stored anywhere. PyPI trusts the workflow file `publish.yml` running in the GitHub environment `pypi` (trusted publishing).

## Release steps

1. **Choose the version.** Use `MAJOR.MINOR.PATCH`. Look at what changed since the last tag:

   ```bash
   git fetch --tags
   git log --oneline "$(git describe --tags --abbrev=0 origin/main)"..origin/development
   ```

2. **Set the version on `development`.** Change `version` in `pyproject.toml`, for example to `0.3.0`, in a pull request into `development`. The pull request's "Package check" builds the package and runs the same checks as the release.

3. **Merge `development` into `main`.** Open a pull request from `development` to `main` and merge it when the checks pass.

4. **Tag the merge commit on `main` and push the tag.** The tag is the version with a leading `v`:

   ```bash
   git fetch origin
   git tag v0.3.0 origin/main
   git push origin v0.3.0
   ```

   Only maintainers can create `v*` tags (ruleset "Release tags").

5. **Approve the PyPI publish.** In GitHub, open Actions > Publish > the run for the tag. The "Publish to PyPI" job waits for a required reviewer of the `pypi` environment. Click "Review deployments", select `pypi`, approve.

6. **Check the result.**

   ```bash
   pip index versions swarm-provenance-mcp      # shows the new version
   # starts the published package and asks it for its tool list (no gateway needed)
   SWARM_GATEWAY_URL=http://127.0.0.1:9 python scripts/mcp_stdio_smoke.py -- uvx swarm-provenance-mcp@0.3.0
   docker pull ghcr.io/datafund/swarm-provenance-mcp:0.3.0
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
| "is not on main; only tags on main are published" | The tag points at a commit that is not on `main`. Tag `origin/main` instead. |
| PyPI upload fails with "invalid-publisher" or a trusted-publishing error | The PyPI publisher settings do not match. They must be: owner `datafund`, repository `swarm_provenance_MCP`, workflow `publish.yml`, environment `pypi`. Renaming the workflow file or the environment breaks publishing. |
| The PyPI job waits forever | Nobody approved it. See step 5. |
| "File already exists" on PyPI | That version was published before. PyPI never accepts the same version twice: raise the version and release again. |

## One-time setup (already done, December 2026)

Recorded so it can be checked or redone:

1. **PyPI:** a trusted publisher for project `swarm-provenance-mcp` with owner `datafund`, repository `swarm_provenance_MCP`, workflow `publish.yml`, environment `pypi`. The same on TestPyPI with environment `testpypi`.
2. **GitHub environments** (Settings > Environments):
   - `pypi`: required reviewer, deployments only from tags matching `v*.*.*`
   - `testpypi`: no rules
3. **Tag ruleset** (Settings > Rules > Rulesets): "Release tags" on `refs/tags/v*`, restricting creation, update and deletion; only repository admins bypass it.
