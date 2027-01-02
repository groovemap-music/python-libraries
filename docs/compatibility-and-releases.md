# Compatibility and release policy

## Supported environment

Both distributions require Python 3.14 or 3.15 (`>=3.14,<3.16`) and are typed (`py.typed`). The
development version is Python 3.14, pinned to Python 3.14.7 in CI through `.mise.toml`. CI also runs
the unit tests on Python 3.15 in a second job (`python-3-15`), against the same lock file. Python
lines after 3.15 are not considered supported until a dedicated validation lane passes.
Optional integrations are supported only when installed through the corresponding
`groovemap-runtime` extra.

## Compatibility promises

Until version 1.0, a minor release may change a public API and a patch release must remain
backward-compatible. Starting with version 1.0, the repository follows semantic versioning:
major releases may break public contracts, minor releases add compatible behavior, and patch
releases provide compatible fixes.

The compatibility-controlled surface is:

- every name in `common.__all__` and `common.agent_tools.__all__`;
- documented arguments, return shapes, configuration precedence, health routes, and metrics
  opt-in behavior;
- distribution names, Python requirement, extras, typing marker, and the intentional absence of
  console commands;
- synchronized runtime and agent-tools versions.

Implementation submodules, leading-underscore helpers, deployment policy, consumer settings,
resolver implementations, and application behavior are outside this promise. Deprecations should
be documented for at least one minor release before removal when practical.

Releases are tagged `v<version>` on GitHub (`git ls-remote --tags origin` lists them; a tag can be missing
there, and `v0.2.0` exists only in local clones). Nothing is published to a package index, and no GitHub
release object is created from a tag, so a tag is a marker on a commit and not a download. A service
takes the library as a git dependency pinned by `rev` in `[tool.uv.sources]`. The services in this
organization pin a full commit SHA, which may be a release commit or a later one, together with the exact
version (`groovemap-runtime==<version>`), as shown in the [README](../README.md#use-the-libraries-in-a-service). The version is what tells a
consumer that two tags differ incompatibly, so it moves with every breaking change (see
[Breaking changes carry their version bump](#breaking-changes-carry-their-version-bump)). A commit
pin on a release commit is the same as its tag; a commit pin past the last tag is also for validating an unreleased migration. Local development
linking belongs in an explicit uv source and must never place credentials in dependency URLs,
manifests, lockfiles, Docker arguments, or image layers.

## Release process

PEP 621 metadata in the root and `agent-tools/pyproject.toml` files is authoritative. Commitizen
keeps both versions synchronized.

1. Run `just bump-preview` to calculate the next version and changelog without modifying files.
2. Run `just audit` and `just release-dry-run` against the reviewed source. The dry-run recipe
   depends on the complete `check` graph, then records checksums, a CycloneDX SBOM, third-party
   notices, and commit-bound local provenance for its validated build in ignored `dist/` output.
3. Run `just bump` to update local version metadata, the changelog, and the recorded public API
   (`docs/public-api.json`). A breaking change has already done this in its own change.
4. Review and merge the version change.
5. With separate release approval, create the annotated `v$version` tag from the reviewed commit.
6. Build both distributions from that tag and publish through an approved OIDC trusted publisher
   or equivalently narrow identity.

Run `just bump` through mise (`mise exec -- just bump`). Commitizen relocks with the `uv` on `PATH`, and a uv
other than the `.mise.toml` pin rewrites `uv.lock` with its own lock revision, which CI's fleet uv check then
rejects. The recipe refuses a different uv before the bump and checks every lock revision after it.

`just bump` does not commit, tag, push, publish, or release. Registry publication remains disabled
until a separately approved package release enables it. Package publication, Git tags, pushes,
and repository visibility changes always require their own approval.

## Breaking changes carry their version bump

Consumers pin a release tag together with an exact version, so the version is the only
signal a consumer gets that the commit it is moving to is incompatible. If a public name breaks
and the version stays the same, two commits claim one version and disagree: a consumer pinned at
an older 0.1.0 commit that moved to a later one got
`TypeError: search() got an unexpected keyword argument 'redis'`, still asking for `==0.1.0`.
Version 0.2.0 carries the breaking changes made while the version stood at 0.1.0.

So a change that breaks a name in `common.__all__` or `common.agent_tools.__all__` runs
`just bump` in the same change. On 0.x that raises the minor version (`major_version_zero`);
from 1.0 it raises the major version. The bump also rewrites the changelog from the commit
subjects, keeping hand-written `## Unreleased` notes under the new version, and re-records the
public API.

`just public-api-check`, part of `just check`, enforces this. `docs/public-api.json` records the
version and, for every exported name, its kind, the parameters each callable accepts (name, kind,
and whether it has a default), and the public members of each class. The check fails when:

- the code breaks the recorded surface (a name, class member, or keyword argument removed, a
  positional parameter moved, a new required parameter, `*args` or `**kwargs` dropped, a kind or
  value type changed, a function that turned async or the reverse, a dropped base class such as an
  exception's, a changed constant or enum value (tuples and frozensets of plain values included), a
  new method on an exported `Protocol`, a changed `__call__`, `__enter__`/`__exit__`, `__aenter__`/`__aexit__`,
  `__iter__`/`__aiter__` or `__await__`, an exported name that moved to another module while its old
  path stopped reaching it, or a name the recording holds that no longer exists) and the
  version has not taken the bump above;
- the same breaks appear against the recording in the newest release tag reachable from `HEAD`, so
  deleting or hand-editing `docs/public-api.json` does not hide one (`--write` also refuses while the
  file is missing and that tag has one: restore it with `git checkout <tag> -- docs/public-api.json`);
- the recording is out of date for any other reason. A compatible change to the surface, such as
  a new name or a new optional parameter, re-records it with `just public-api-record` and commits
  the result, so the recording always lists everything a commit at that version offered.

The recording also lists the names services import by their module path (`SERVICE_IMPORTS`; see
`docs/runtime.md`).

The check does not compare annotations, return shapes, default values, or behavior beyond the
values of exported constants and enum members. Those remain
the reviewer's call; when one of them breaks a caller, mark the commit `!` and run `just bump`
the same way. Compatible changes record themselves under `## Unreleased` in the changelog and
leave both versions alone.

Every hand-written `### Release notes` entry, under `## Unreleased` and under each version, ends
with the short hash of the commit that made the change, in backticks and parentheses, such as
``(`e5ec7e8`)``. A consumer pinning a commit can then tell which entries it already contains. Entries
marked `**BREAKING:**` come first in their section. `tests/test_changelog_notes.py` enforces both.

`just bump-preview`, also part of `just check`, enforces the commit side
(`scripts/check-breaking-change-bump.py`). It reads the commits since the newest release tag
reachable from `HEAD` and picks the ones Commitizen's rules call breaking: a `!` after the type
or scope, or a `BREAKING CHANGE:` footer. If there are any and the version has not reached the
version that tag takes for them (the next minor on 0.x, the next major from 1.0), it fails and
lists them. So a break the recorded surface cannot see still has to carry its bump, and a commit
that is not breaking must not say it is.

The distribution names are not registered on PyPI or any other index (checked 2026-12-14:
`https://pypi.org/pypi/groovemap-runtime/json` and `.../groovemap-agent-tools/json` both return
404, and `just audit` reports them as "not found on PyPI"). The git source in `[tool.uv.sources]`
is the only thing that makes `groovemap-runtime==<version>` resolvable, including the requirement
`groovemap-agent-tools` carries on the runtime. A consumer that drops the source entry, or installs
with a tool that ignores it, fails to resolve today and is exposed to a same-name upload later.
Claiming the names is a publish step and needs the release owner's approval, like tagging does;
until then the README tells consumers to keep both source entries.

Raising the version does not break a consumer in place: it keeps the commit it pins. A consumer
that moves its commit pin past the bump raises its version requirement in the same change, which
is where it reads the breaking entries in the changelog. Moving the consumers in the compatibility
matrix to a new version is one coordinated wave in those repositories, and tagging and publishing
a version still need their own approval.

Each bump gets its annotated `v$version` tag at merge, on the bump commit as it lands on `main`.
Commitizen finds the previous release by that tag, so until it exists `just bump-preview`, and
with it `just check`, fails with `No tag found to do an incremental changelog`. Right after a
release no commit needs a bump yet; `bump-preview` treats that result (Commitizen exit 3,
`NO_COMMITS_FOUND`, or 21, `NO_COMMITS_TO_BUMP`) as a pass. One more state passes: the version is bumped but not yet tagged, which is where every release sits between its bump landing and its tag. `scripts/bump-preview.py` accepts it only when an earlier release tag is reachable and the newest `bump: version X → <version>` commit in `<last release tag>..HEAD` exists, however it was merged. Every non-merge commit in `HEAD` outside that bump's history (`git log --no-merges <bump>..HEAD`, which includes a fix merged beside the bump) must then leave the version alone: none may raise it by Commitizen's own rule over the whole message (so `type!:` and a `BREAKING CHANGE` footer count, even on a `docs:` commit), and none may be another bump. Merges and `ci:`, `docs:`, `chore:` or `test:` commits pass. It then prints `release v<version> pending tag`. Any other untagged version, a version-raising commit after the bump, or a repository with no release tag at all still gets the Commitizen result unchanged. The release owner alone pushes a tag, as part of an approved release. A pushed `v*` tag starts
`release.yml`, which runs the pinned reusable release workflow. Read the run's result in the Actions tab
before calling a tag released, because a run can end in `startup_failure` or `failure` and leave the tag in place.

The exact version requirement documents intent; uv does not enforce it against a git source.
With `groovemap-runtime` in `[tool.uv.sources]`, uv drops the `==<version>` specifier (and any
`constraint-dependencies` entry for it) and installs whatever version the pinned commit declares.
Checked with uv 0.12.1: a project asking for `==0.1.0` at a 0.2.0 commit resolves and installs
0.2.0 without a warning. The version therefore reaches a consumer through its `uv.lock`, whose
`version` line changes when the pin crosses a bump, and through the installed distribution
metadata, so that diff is the signal to review. Pinning `tag = "v<version>"` also puts the version
in the consumer's own `pyproject.toml`, where a change of tag shows in review. Publishing both
distributions to an index, which is what makes uv enforce `==<version>`, is the release owner's
decision.

Commitizen's changelog starts at `changelog_start_rev`, the commit before the monorepo
extraction. This repository inherited the monorepo's full history, so an unscoped changelog
would credit these two distributions with dashboards, OAuth flows, and other features they never
contained.
