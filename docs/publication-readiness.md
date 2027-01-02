# Publication readiness

**Public-library cutover: complete.** The repository is public, consumers use credential-free
immutable sources, and the former private-library credentials have been removed through the
separately approved infrastructure change.

The repository can produce a deterministic, commit-bound readiness attestation without publishing
anything. The attestation combines the reviewed package contracts, immutable shared automation,
release artifacts, ten-consumer no-credential matrix, licenses, security checks, active GrooveMap
identity, and the complete Git object graph reachable from the candidate revision.

```mermaid
flowchart TD
    Candidate[Clean candidate commit] --> Check[just check]
    Check --> Contracts[Package and API contracts]
    Check --> History[Reachable object graph and secret scans]
    Check --> Consumers[Ten-consumer no-credential matrix]
    Candidate --> Audit[just audit]
    Check --> DryRun[just release-dry-run]
    DryRun --> Artifacts[Wheels, source archives, checksums, SBOM, notices, provenance]
    Contracts --> Attest[dist/publication-readiness.json]
    History --> Attest
    Consumers --> Attest
    Audit --> Attest
    Artifacts --> Attest
    Attest --> Cutover[Public-library cutover complete]
    Attest --> Gate{Separate release approval}
    Gate --> Release[Version, tag, trusted publisher, and package publication]
```

Run the complete local rehearsal only from a clean reviewed commit:

```bash
just publication-readiness
```

The ignored `dist/publication-readiness.json` records the exact commit and tree, every reachable
object's type, public-contract and workflow digests, release artifact checksums, SBOM and notices
counts, and the exact consumer evidence revision. It contains no timestamp, so the same commit and
artifacts produce byte-identical evidence.

`gitleaks git` scans the candidate's reachable history and `gitleaks dir` scans the current tree.
The readiness check independently enumerates every object reachable from the candidate commit and
rejects raw planning paths, secret directories, environment files, and private-key file names.
The sanitized source-repository name in `docs/extraction.md` is provenance, not active branding or
private planning material.

## Current approval boundary

Local readiness does not authorize any remote mutation. Public visibility, anonymous-fetch
verification, and removal of the temporary private-library credentials are completed historical
steps. The consumer matrix retains their pre-cutover evidence and does not claim to be live
infrastructure state.

The remaining external gates are separate approval of each new annotated tag, and of the trusted publisher and
package registry publication, which have not happened. Tags already pushed are listed by
`git ls-remote --tags origin`. The version itself moves in the reviewed change that needs it: see
[Breaking changes carry their version bump](compatibility-and-releases.md#breaking-changes-carry-their-version-bump).

The readiness command never commits, tags, pushes, publishes, changes visibility, or removes a
credential. Generated evidence remains ignored under `dist/`.
