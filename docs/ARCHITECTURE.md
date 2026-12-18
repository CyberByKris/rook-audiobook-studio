# Architecture

The public subset separates project discovery, read-only planning, authorization verification, bounded processing, and output validation.

Project manifests identify source assets and rights state. A dry-run plan inventories inputs without processing media. Before production, authorization verification binds the project, source hashes, selected profile, destination, requested operations, and expiration. Processing writes only to a new destination. Validation checks the resulting container, metadata, chapters, audio properties, and recorded evidence.

The engine does not generate its own authorization and does not treat successful encoder completion as proof of an approved result.
