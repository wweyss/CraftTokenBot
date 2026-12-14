"""A provider download that lives on disk, never fully in RAM (large video / audio). Moved into private storage by `adopt`."""
import os


class Spooled:
    def __init__(self, path, size):
        self.path, self.size = path, int(size)

    def __len__(self):
        return self.size

    def __bool__(self):
        return self.size > 0

    def head(self, n=16):
        with open(self.path, "rb") as handle:
            return handle.read(n)

    def read(self):
        """Whole file in memory: only for the Telegram upload path, which needs bytes."""
        with open(self.path, "rb") as handle:
            return handle.read()

    def cleanup(self):
        try:
            os.remove(self.path)
        except OSError:
            pass
