# Releasing

Changelog, version numbers, tags, GitHub Releases and PyPI uploads are automated, the same way
as in podi. You never edit `CHANGELOG.md`, bump `__version__` or run `git tag` by hand. What
drives it all is the **commit message** (in practice the pull request title, since pull
requests are squash-merged).

## How it works

Releases happen **only from `main`**.

1. Work is merged into `main` with a squash merge. The pull request title follows
   [Conventional Commits](https://www.conventionalcommits.org/): `feat: ...`, `fix: ...`,
   `chore: ...`. That title becomes the commit message on `main`.
2. On every push to `main`, the **Release** workflow (`.github/workflows/release.yml`) runs
   [release-please](https://github.com/googleapis/release-please). It reads the commits since
   the last release and keeps one pull request open, titled `chore(main): release X.Y.Z`.
3. That pull request only holds the new `CHANGELOG.md` section and the version bump
   (`__version__` in `src/haashi/__init__.py`, `.release-please-manifest.json`).
4. **A person merges that pull request when they want to ship.** Merging creates the tag
   `vX.Y.Z` and a GitHub Release with the same notes. Until then nothing is tagged.
5. The Release workflow then starts **Publish to PyPI** (`.github/workflows/publish.yml`) for
   that tag. It re-runs lint, types and tests on the tag, builds, checks the built version
   equals the tag, and uploads with PyPI Trusted Publishing (no API token stored anywhere).

## What each commit type does

| Commit type | Appears in changelog | Version effect |
|---|---|---|
| `feat:` | Features | minor bump (1.3.2 → 1.4.0) |
| `fix:`, `perf:` | Bug fixes, Performance | patch bump (1.3.2 → 1.3.3) |
| `refactor:`, `docs:` | Refactoring, Documentation | no release on their own |
| `test:`, `chore:`, `ci:`, `build:`, `style:` | hidden | no release on their own |
| `feat!:` or a `BREAKING CHANGE:` footer | Features, flagged | major bump (1.3.2 → 2.0.0) |

A scope is optional: `feat(logger): add bind()`. The **Commit messages (advisory)** CI job
warns about any commit on a branch that is not in this form. It never fails the build.

## One-time setup (in GitHub, not in code)

1. **Allow Actions to open pull requests:** Settings → Actions → General → Workflow permissions →
   tick "Allow GitHub Actions to create and approve pull requests".
2. **Create the token** `RELEASE_PLEASE_TOKEN`: a fine-grained personal access token for this
   repository only, with *Contents: read and write* and *Pull requests: read and write*. Save it
   as a repository secret with that exact name. Pull requests opened by the default token do not
   trigger CI, so without it the required `ci-ok` check never runs on the release pull request.
3. **Protect `main`:** require a pull request and the status check **`ci-ok`**, and block force
   pushes and deletion (already in place).
4. **Release tags:** release-please creates the `vX.Y.Z` tag through the API with the token
   above. If the `protect-release-tags` ruleset restricts creating `v*` tags, the token's owner
   must be on its bypass list, or the release fails after the merge.
5. **PyPI:** nothing changes. The Trusted Publisher stays registered for workflow
   `publish.yml` and environment `pypi`. Don't rename either.

## First release

`.release-please-manifest.json` says the current version is `1.3.2`, the last release made the
old way (tag `v1.3.2`). `release-please-config.json` has a `bootstrap-sha`, the commit from which
history is counted. The first release pull request will propose `1.4.0` once a `feat:` has been
merged, or `1.3.3` for a `fix:`.

## CI and releases

CI (`.github/workflows/ci.yml`) skips the checks on the release pull request and the release
commit: they only change version numbers and the changelog, and the code was already tested on
its own branch and on `main`. `ci-ok` still runs and goes green, so branch protection lets the
release pull request merge. Check that `main` is green before merging a release pull request.
`publish.yml` runs the checks again on the tag before anything is uploaded.

## Rules to remember

- **A PyPI version can never be re-uploaded**, even after deleting it. If a release is wrong,
  fix forward: merge a `fix:` and release the next patch.
- Don't push tags by hand. A hand-made tag is not seen by release-please and does not publish.

## If something goes wrong

- **The release pull request has a wrong version:** edit its branch, or set `"release-as"` in
  `release-please-config.json` in a commit with a visible type, then remove it after the release.
- **A pull request was squash-merged with a non-conventional title:** edit the merged pull
  request's description, add the block below, then merge anything small into `main` (or press
  *Run workflow* on Release) so release-please runs again:

  ```
  BEGIN_COMMIT_OVERRIDE
  feat(logger): add bind()
  END_COMMIT_OVERRIDE
  ```
- **The Release workflow fails with a permissions error:** setup step 1, 2 or 4 was missed.
- **The release was created but nothing reached PyPI:** Actions → *Publish to PyPI* →
  **Run workflow** with the tag (e.g. `v1.4.0`). A trusted-publisher error means the publisher
  settings on PyPI (owner, repo, workflow `publish.yml`, environment `pypi`) don't match.
- **Publish says the file already exists:** that version is already on PyPI. Release the next
  patch.
