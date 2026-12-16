# Contributing

Bug reports, feature requests and design discussion are welcome through GitHub Issues. Report a
suspected vulnerability privately, as [SECURITY.md](SECURITY.md) describes, never in a public issue.

## Set up and check a change

Install [mise](https://mise.jdx.dev/), then run:

```sh
mise install
just setup
just check
```

`just setup` installs the locked workspace with every supported extra. `just check` is the gate
CI runs: formatting, lint, types, tests, the public API and vocabulary checks, the build and the
publication-hygiene check. Run it before proposing a change and keep it green.

## Conventions

- Keep `groovemap-runtime` dependency-light. Optional service integrations belong in named extras.
- Keep `groovemap-agent-tools` framework-neutral and at the runtime package's version.
- Do not add service configuration, OAuth, deployment policy, credentials or generated authentication files.
- Use conventional commit messages. A user-visible change adds a note under `## Unreleased` in
  [CHANGELOG.md](CHANGELOG.md) that ends with the commit hash in backticks.
- Publishing, tagging and releasing need maintainer approval. The recipe surface and the release
  rehearsal are in [maintaining the libraries](docs/maintaining.md).
