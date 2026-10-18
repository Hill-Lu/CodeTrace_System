"""Release identity. The public key is injected by the release build, never a private key."""
VERSION = "1.0.3"
SCHEMA_VERSION = 1
# Explicit local compatibility rules. Do not infer compatibility from a remote manifest.
COMPATIBLE_SCHEMA_VERSIONS = (0, 1)
UPDATER_PROTOCOL = 1
UPDATE_ORIGIN = "https://updates.uniquelu.cn"
# Empty in source checkouts: configure with tools/release.py keygen before publication.
UPDATE_PUBLIC_KEY = ""
