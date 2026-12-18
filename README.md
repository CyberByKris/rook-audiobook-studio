# ROOK Audiobook Studio Public Review Candidate

ROOK Audiobook Studio is a local-first audiobook production engine built around explicit authorization, immutable source handling, reproducible manifests, rights metadata, and output validation.

> Status: sanitized source review candidate. Production projects, audio, authorization records, and customer/author material are excluded.

## Why this exists

Audiobook production combines destructive-risk file operations, rights-sensitive source material, multiple output profiles, and exact delivery requirements. This engine makes authorization and validation explicit rather than treating a successful encoder exit as proof of an approved release.

## Architecture

```mermaid
flowchart LR
    P[Project manifest] --> V[Read-only preflight]
    A[Owner authorization + SHA-256] --> G[Fail-closed guard]
    V --> G
    G --> E[Bounded audio engine]
    E --> O[New output only]
    O --> Q[Container, metadata, timing and peak validation]
    Q --> M[Reproducibility and evidence manifests]
```

## Security and trust model

- Production requires an owner-supplied authorization document bound by SHA-256.
- Source hashes, output location, profile, processing parameters, and metadata are validated before execution.
- Authorization replay, expiry, tampering, path escape, undeclared operations, and existing-output overwrite fail closed.
- Rights status remains explicit; unknown rights are not silently upgraded.
- Tests use synthetic fixtures and do not require private audiobook material.

## Key capabilities

- Dry-run planning without audio processing.
- Profile-driven WAV, MP3, M4B, and retailer validation.
- Chapter, artwork, metadata, timing, peak, and packet-level checks.
- Single-use authorization and reproducibility evidence.
- Conservative failure behavior that preserves source and existing outputs.

## Implemented governance controls

- Execution requires an authorization file and separately supplied SHA-256 fingerprint.
- Authorization is bound to the project, engine/profile versions, source hashes, output destination, permitted operations, processing parameters, metadata, duration ceiling, and expiration.
- Source, optional artwork, authorization, and completed output integrity are checked with SHA-256 where required by the workflow.
- Existing output collisions, path escape, expired or altered authorization, source drift, and authorization replay fail closed.
- Validation records container, stream, duration, metadata, peak, packet, and profile-policy results. A failed production attempt writes diagnostic evidence and never marks its output approved.
- Reproducibility and audit records describe inputs, authorization, processing, validation, and output hashes; they do not grant media rights.

## Technology

- Python 3.11+
- Standard-library authorization and manifest handling
- FFmpeg/FFprobe integration for supported production operations
- `unittest` suite using synthetic fixtures

## Getting started

```bash
python3 -m unittest discover -v
python3 -m rook_audiobook.cli profiles
```

## Tests

The sanitized public subset contains 20 tests covering authorization, replay/tamper resistance, output collisions, rights state, profiles, metadata, container policy, and synthetic end-to-end production.

## Limitations

- No graphical user interface.
- External encoders are required for production media operations.
- Rights verification remains an owner responsibility.
- The project makes no claim of commercial rights for AI-generated narration, third-party voice models, manuscripts, music, or artwork.
- This candidate contains no production projects, recordings, books, artwork, authorization records, or project-specific production extensions.
- Copyright is retained. No general reuse license is granted; see `COPYRIGHT.md`.

## Related work

The authorization boundary is consistent with the separation of reasoning, authority, execution, and evidence described by the [RADAR Framework](https://github.com/CyberByKris/radar-framework).

## Author

Kris Boehm
CyberByKris
