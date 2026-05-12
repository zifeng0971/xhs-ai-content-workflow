from __future__ import annotations


class StorageProvider:
    def save_file(self, local_path: str, key: str) -> str:
        raise NotImplementedError
