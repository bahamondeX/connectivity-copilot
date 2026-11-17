"""No network or sleeps: model a peer sending bytes below the inactivity timeout."""

import http.client
from unittest.mock import patch

import pytest

from copilot.http_deadline import DeadlineSocket


class Trickle:
    def __init__(self, chunks, clock):
        self.chunks = iter(chunks)
        self.clock = clock
        self.timeouts = []

    def settimeout(self, seconds):
        self.timeouts.append(seconds)

    def recv_into(self, buffer):
        self.clock[0] += 1
        chunk = next(self.chunks, b"")
        buffer[: len(chunk)] = chunk
        return len(chunk)


def test_trickle_headers_cannot_extend_absolute_deadline():
    now = [0]
    stream = Trickle([bytes([v]) for v in b"HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\nx"], now)
    with patch("copilot.http_deadline.time.perf_counter", side_effect=lambda: now[0]):
        response = http.client.HTTPResponse(DeadlineSocket(stream, 3))
        with pytest.raises(TimeoutError, match="Total deadline"):
            response.begin()
        response.close()
    assert now[0] == 3
    assert stream.timeouts == [3, 2, 1]


def test_trickle_body_read_checks_deadline_inside_buffered_read():
    now = [0]
    stream = Trickle([b"HTTP/1.1 200 OK\r\nContent-Length: 65536\r\n\r\n", *([b"x"] * 10)], now)
    with patch("copilot.http_deadline.time.perf_counter", side_effect=lambda: now[0]):
        response = http.client.HTTPResponse(DeadlineSocket(stream, 4))
        response.begin()
        with pytest.raises(TimeoutError, match="Total deadline"):
            response.read(65536)
        response.close()
    assert now[0] == 4


def test_regular_response_unchanged_and_socket_not_owned_by_reader():
    now = [0]
    stream = Trickle([b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc"], now)
    with patch("copilot.http_deadline.time.perf_counter", side_effect=lambda: now[0]):
        response = http.client.HTTPResponse(DeadlineSocket(stream, 25))
        response.begin()
        assert response.status == 200
        assert response.read() == b"abc"
        response.close()
    assert now[0] == 1
