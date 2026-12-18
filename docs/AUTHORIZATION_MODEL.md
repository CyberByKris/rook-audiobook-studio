# Authorization model

Production authorization is a separate owner-supplied JSON document whose exact bytes are bound by SHA-256. Verification checks identity, project, profile, source hashes, output location, requested operations, issuance, expiration, and replay state before processing begins.

Missing, expired, altered, mismatched, escaped, or replayed requests fail closed. Existing output paths are not overwritten. A dry-run plan is not authorization to produce media.
