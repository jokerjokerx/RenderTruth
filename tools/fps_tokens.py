"""Locations of repeated on-screen frame IDs, independent of the media decoder."""
from itertools import groupby


def repeat_token_runs(tokens):
    """Maximal runs of equal, readable IDs; frame bounds are zero-based/inclusive."""
    runs = []
    start = 0
    for token, group in groupby(tokens):
        length = sum(1 for _ in group)
        if token is not None and length >= 2:
            runs.append({"token": token, "start_frame": start, "end_frame": start + length - 1,
                         "repeat_pairs": length - 1})
        start += length
    return runs
