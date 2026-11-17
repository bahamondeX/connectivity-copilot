"""HTTP parser socket reads bounded by an absolute monotonic deadline."""

import io
import time


def deadline_timeout(stream, deadline):
    remaining = deadline - time.perf_counter()
    if remaining <= 0:
        raise TimeoutError("Total deadline")
    stream.settimeout(min(5, remaining))


class DeadlineReader(io.RawIOBase):
    """Recheck the absolute deadline on every recv, including HTTP headers.

    A socket inactivity timeout alone allows a slow peer to keep read(n) or
    readline() alive indefinitely by sending a byte before each timeout.
    """

    def __init__(self, stream, deadline):
        self.stream, self.deadline = stream, deadline

    def readable(self):
        return True

    def readinto(self, buffer):
        deadline_timeout(self.stream, self.deadline)
        return self.stream.recv_into(buffer)


class DeadlineSocket:
    def __init__(self, stream, deadline):
        self.stream, self.deadline = stream, deadline

    def makefile(self, mode):
        if mode != "rb":
            raise ValueError("Read-only HTTP parser required")
        return io.BufferedReader(DeadlineReader(self.stream, self.deadline))
