"""Every product's searchable name, in memory.

A search looks for its most specific word in 100,000 names. From the database that took 0.4 to 2.5 seconds (the disk's
cache rarely still holds them on a busy laptop or a small server); here it takes a hundredth of a second and about 15 MB.
The names are kept as one long text per batch: the whole catalogue first, then whatever was seen since, a small batch at
a time. A row found here is always read again from the database before it is used.
"""
from __future__ import annotations

import threading
import time
from array import array
from bisect import bisect_left, bisect_right

BATCH = 4000


class Batch:
    __slots__ = ("text", "starts", "rowids", "seen")

    def __init__(self) -> None:
        self.text, self.starts, self.rowids, self.seen = b"", array("I"), array("q"), array("q")


class Names:
    def __init__(self) -> None:
        self.batches: list[Batch] = []
        self.upto = 0                 # everything seen before this moment is here
        self.first = 0                # rows in the first full reading
        self.mark = ""                # the last merge that is in here
        self.edge: set = set()        # the last seconds' rows: they are read again every time
        self.lock = threading.Lock()

    def __len__(self) -> int:
        return sum(len(b.rowids) for b in self.batches)

    def add(self, rows) -> int:
        """rows: (rowid, name, last seen), any number of them."""
        batch, parts, at, now = Batch(), [], 0, int(time.time())
        for rowid, name, seen in rows:
            raw = (name or "").encode() + b"\n"
            batch.starts.append(at)
            batch.rowids.append(rowid)
            batch.seen.append(seen)
            parts.append(raw)
            at += len(raw)
            self.upto = max(self.upto, min(seen, now))
            if len(parts) >= BATCH:              # small pieces of text, joined now and then: no second copy of it all
                parts = [b"".join(parts)]
                if len(batch.starts) % (BATCH * 8) == 0:
                    batch.text += parts.pop()
        batch.text += b"".join(parts)
        if batch.rowids:
            self.batches.append(batch)
        return len(batch.rowids)

    def add_new(self, rows) -> None:
        """What the crawl saw since the last look (and the last seconds before it, once more)."""
        edge = {tuple(r) for r in rows}
        if fresh := edge - self.edge:
            self.add(sorted(fresh, key=lambda r: r[2]))
            if len(self.batches) > 40:                 # one batch for all of today's little ones
                whole, first = Batch(), self.batches[0]
                for b in self.batches[1:]:
                    whole.starts.extend(at + len(whole.text) for at in b.starts)
                    whole.rowids.extend(b.rowids)
                    whole.seen.extend(b.seen)
                    whole.text += b.text
                self.batches = [first, whole]
        self.edge = edge

    def texts(self, since: float, rows: int = 2000):
        """The names seen since, some thousands at a time (whoever reads them lets the others have a turn between)."""
        for b in list(self.batches):
            n, i = len(b.starts), 0
            if b is self.batches[0]:                   # in the order they were seen
                i = bisect_left(b.seen, since)
            while i < n:
                end = b.starts[i + rows] if i + rows < n else len(b.text)
                yield b.text[b.starts[i]:end].decode()
                i += rows

    def holding(self, words: list[str], since: float) -> list[int]:
        """The rows whose name holds any of these words (as part of a word too) and that were seen since."""
        found: dict[int, None] = {}
        for b in self.batches:
            text, starts, n = b.text, b.starts, len(b.starts)
            for word in words:
                w = word.encode()
                at = text.find(w)
                while at >= 0:
                    i = bisect_right(starts, at) - 1
                    if b.seen[i] >= since:
                        found[b.rowids[i]] = None
                    if i + 1 >= n:
                        break
                    at = text.find(w, starts[i + 1])
        return list(found)

    def beginning(self, words, since: float) -> list[tuple[int, str]]:
        """(row, name) of every name with a word that begins like one of these: `matching` for plain words, many times faster."""
        found: dict[int, str] = {}
        for b in self.batches:
            text, starts, n = b.text, b.starts, len(b.starts)
            for word in words:
                w, at = word.encode(), 0
                while (at := text.find(w, at)) >= 0:
                    if at and 97 <= text[at - 1] <= 122:           # inside another word
                        at += 1
                        continue
                    i = bisect_right(starts, at) - 1
                    end = starts[i + 1] if i + 1 < n else len(text)
                    if b.seen[i] >= since and b.rowids[i] not in found:
                        found[b.rowids[i]] = text[starts[i]:end - 1].decode()
                    if i + 1 >= n:
                        break
                    at = end
        return list(found.items())

    def matching(self, rx, since: float) -> list[tuple[int, str]]:
        """(row, name) of every name a pattern (over bytes) is found in."""
        found: dict[int, str] = {}
        for b in self.batches:
            text, starts, n, at = b.text, b.starts, len(b.starts), 0
            while m := rx.search(text, at):
                i = bisect_right(starts, m.start()) - 1
                end = starts[i + 1] if i + 1 < n else len(text)
                if b.seen[i] >= since:
                    found[b.rowids[i]] = text[starts[i]:end - 1].decode()
                if i + 1 >= n:
                    break
                at = end
        return list(found.items())
