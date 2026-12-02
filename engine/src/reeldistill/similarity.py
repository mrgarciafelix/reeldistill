"""Lightweight text similarity (TF-IDF with numpy) and union-find, used for pre-clustering and repost detection."""

from __future__ import annotations

import math
import re
from collections import Counter

import numpy as np

_STOP = set("""
a an the and or but if then else of to in on for with without by at from as is are was were be been being it its this that these those
you your we our they their he she his her i me my do does did not no yes can could should would will just than so very more most less
el la los las un una unos unas y o pero si de del al en con sin por para es son fue ser está están lo le les se su sus tu tus mi mis
que como más menos muy ya no sí cuando donde porque también
""".split())

_TOKEN = re.compile(r"[a-z0-9_]+(?:[.#+][a-z0-9_]+)*", re.I)


def _stem(word: str) -> str:
    for suffix in ("ing", "es", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> list[str]:
    toks = [t.lower() for t in _TOKEN.findall(text or "")]
    toks = [_stem(t) for t in toks if t not in _STOP and len(t) > 1]
    bigrams = [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
    return toks + bigrams


def tfidf_matrix(docs: list[str]) -> np.ndarray:
    """Row-normalised TF-IDF matrix (n_docs × vocab). Fine for a few thousand short texts."""
    tokenised = [tokens(d) for d in docs]
    df: Counter = Counter()
    for toks in tokenised:
        df.update(set(toks))
    vocab = {t: i for i, t in enumerate(sorted(t for t, c in df.items() if c >= 1))}
    n = len(docs)
    mat = np.zeros((n, max(1, len(vocab))), dtype=np.float32)
    for row, toks in enumerate(tokenised):
        counts = Counter(toks)
        for tok, c in counts.items():
            j = vocab.get(tok)
            if j is None:
                continue
            idf = math.log((1 + n) / (1 + df[tok])) + 1.0
            mat[row, j] = (1 + math.log(c)) * idf
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return mat / norms


def cosine_matrix(docs: list[str]) -> np.ndarray:
    if not docs:
        return np.zeros((0, 0), dtype=np.float32)
    m = tfidf_matrix(docs)
    return m @ m.T


class UnionFind:
    def __init__(self, n: int):
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)

    def groups(self) -> list[list[int]]:
        out: dict[int, list[int]] = {}
        for i in range(len(self.parent)):
            out.setdefault(self.find(i), []).append(i)
        return list(out.values())


def clusters(docs: list[str], threshold: float) -> list[list[int]]:
    """Connected components of the similarity graph (cosine ≥ threshold)."""
    n = len(docs)
    if n == 0:
        return []
    sim = cosine_matrix(docs)
    uf = UnionFind(n)
    idx = np.argwhere(np.triu(sim, k=1) >= threshold)
    for a, b in idx:
        uf.union(int(a), int(b))
    return uf.groups()


def pack(groups: list[list[int]], size: int) -> list[list[int]]:
    """Pack clusters into chunks of ≤ size items, keeping each cluster together when it fits (first-fit decreasing)."""
    size = max(1, size)
    chunks: list[list[int]] = []
    for g in sorted(groups, key=len, reverse=True):
        if len(g) > size:
            for i in range(0, len(g), size):
                chunks.append(list(g[i : i + size]))
            continue
        for ch in chunks:
            if len(ch) + len(g) <= size:
                ch.extend(g)
                break
        else:
            chunks.append(list(g))
    return chunks
