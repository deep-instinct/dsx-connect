"""Inventory cursor integrity is independent of repository authentication."""
import os
from pathlib import Path
import secrets
import tempfile


def inventory_cursor_key(config) -> str:
    explicit = getattr(config, "inventory_cursor_secret", None)
    if explicit and explicit.get_secret_value():
        return explicit.get_secret_value()
    directory = Path(os.getenv("DSXCONNECTOR_DATA_DIR", "data"))
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "inventory-cursor.key"
    if not path.exists():
        # Publish a complete file atomically; concurrent workers use the winner.
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(secrets.token_hex(32))
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
        finally:
            temporary.unlink()
    value = path.read_text().strip()
    if not value:
        raise ValueError("inventory_cursor_key_empty")
    return value
