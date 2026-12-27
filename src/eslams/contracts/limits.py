"""Bounds for values carried as integers by public JSON consumers."""

MAX_WIRE_INTEGER = 2**53 - 1
MAX_TIMER_MS = 2**31 - 1
MAX_SHARDS = 1024
MAX_SEATS = 1024


def bounded_integer(value: object, minimum: int, maximum: int) -> bool:
    return type(value) is int and minimum <= value <= maximum
