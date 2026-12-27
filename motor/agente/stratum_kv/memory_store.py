"""Estrato 1: exact-text historical memory + BM25 index.

Evicted tokens are stored as exact text chunks (never quantized). The index is a
BM25 inverted index — exact lexical recall for UUIDs, variable names and
literals. Optional Quest-style per-layer K min/max summaries (computed before
eviction, RAM only) are attached to each chunk for future hybrid reranking.
"""

from __future__ import annotations

import bisect
import math
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Optional

if TYPE_CHECKING:  # dense paths import it locally: bm25 mode must run without it
    import numpy as np

# Unicode words; hyphenated identifiers (ORD-9, NB-7741) stay whole.
_TOKEN_RE = re.compile(r"\w+(?:-\w+)*")
# Raw \w+ runs (original case) for identifier-part expansion at index time.
_WORD_RAW_RE = re.compile(r"\w+")
# camelCase / PascalCase boundaries: parseHTTPHeader -> parse|HTTP|Header
_CAMEL_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
# BM25 bonus when >=2 query terms are parts of one identifier in a chunk.
_ID_GROUP_BONUS = 6.0
# Latin/Greek/Cyrillic diacritics only; kana and Indic marks carry meaning.
_ACCENT_RE = re.compile("[\u0300-\u036f]")
# Spanish + English function words, written without accents like the tokens.
_FUNCTION_WORDS = frozenset(
    "a an and are as at be been being but by can could did do does for from "
    "had has have he her his how i if in is it its may me might must my no not "
    "of on or our shall she should so than that the their then there these "
    "they this those to was we were what when where which who whom why will "
    "with would you your "
    "al como con cual cuales cuando cuanta cuantas cuanto cuantos de del desde "
    "donde e el ella ellas ellos en entre eres es esa esas ese eso esos esta "
    "estan estas este esto estos estoy fue fui ha han has hasta hay la las le "
    "les lo los mas me mi mis muy ni nos o para pero por porque que quien "
    "quienes se ser si sin sobre son soy su sus tambien te tu tus u un una "
    "unas unos y ya yo".split())


def tokenize(text: str) -> list[str]:
    """Lowercase, accent-free index terms (`Cámara` -> `camara`). Normalizes a
    temporary copy only, never the stored text."""
    folded = _ACCENT_RE.sub("", unicodedata.normalize("NFD", text.lower()))
    return _TOKEN_RE.findall(unicodedata.normalize("NFC", folded))


@dataclass
class Chunk:
    chunk_id: int
    token_ids: list[int]
    text: str
    start_pos: int
    end_pos: int
    bm25_tf: dict[str, int] = field(default_factory=dict)
    len_tokens: int = 0
    k_summary: Optional[list] = None  # per-layer (min_vec, max_vec), fp16, RAM only
    source_id: Optional[str] = None
    metadata: Optional[dict] = None
    vec: Optional[np.ndarray] = None  # fp16, L2-normalized; travels with its chunk
    start_line: Optional[int] = None  # 1-based, first line of the source
    end_line: Optional[int] = None    # 1-based, last line touched
    id_groups: tuple = ()             # frozensets of identifier parts
    id_union: frozenset = frozenset() # union of id_groups (cheap pre-filter)


class MemoryStore:
    """Store of exact-text chunks with a BM25 inverted index.

    Invariant: `chunks[i].chunk_id == i`; removal re-indexes the survivors.
    """

    def __init__(self, chunk_size: int = 256,
                 decode_ids: Optional[Callable[[list[int]], str]] = None,
                 embedder=None, rrf_k: float = 60.0):
        self.chunk_size = chunk_size
        self.decode_ids = decode_ids or (lambda ids: " ".join(map(str, ids)))
        self.embedder = embedder          # fastembed TextEmbedding (CPU) or None
        self.rrf_k = rrf_k
        self.chunks: list[Chunk] = []
        self._by_range: dict[tuple[int, int], int] = {}
        self._range_starts: list[int] = []   # sorted chunk start positions
        self._df: dict[str, int] = {}
        self._postings: dict[str, dict[int, int]] = {}
        self._sources: set[str] = set()  # makes "new source" O(1) in upserts
        self._lock = threading.RLock()   # re-entrant: compound ops nest
        self._sum_len = 0                # running sum of chunk len_tokens
        self._avgdl = 1.0                # cached; updated on every mutation
        # dense index (CPU RAM only, zero VRAM)
        self._pending: list[Chunk] = []               # chunks without a vector
        self._dense_mat: Optional[np.ndarray] = None  # cache, one row per vector
        self._dense_rows: list[Chunk] = []            # chunk behind each row
        self.embed_batch_size = 256
        self.embed_seconds = 0.0
        self.n_embedded = 0

    # ---------------- ingestion ----------------

    @property
    def lock(self) -> threading.RLock:
        """Public handle so callers (middleware ingest/save/recall) can make
        multi-step operations atomic against concurrent readers/writers."""
        return self._lock

    @staticmethod
    def _index_terms(text: str) -> list[str]:
        """BM25 terms: the normal token stream PLUS the parts of compound
        identifiers (`remove_source` -> remove, source; `parseHTTPHeader` ->
        parse, http, header). The full identifier stays indexed too, so an
        exact-identifier query still hits."""
        terms = tokenize(text)
        for w in _WORD_RAW_RE.findall(text):
            parts = [p for c in w.split("_") for p in _CAMEL_RE.split(c) if p]
            if len(parts) > 1:
                for p in parts:
                    terms.extend(tokenize(p))
        return terms

    @staticmethod
    def _identifier_groups(text: str) -> tuple:
        """Part-sets of compound identifiers: `from_data` -> {from, data},
        `_to_nx` -> {to, nx}, `parseHTTPHeader` -> {parse, http, header}.
        Used for the co-occurrence bonus in bm25_search."""
        groups = []
        for w in _WORD_RAW_RE.findall(text):
            parts = [p for c in w.split("_") for p in _CAMEL_RE.split(c) if p]
            folded = frozenset(t for p in parts for t in tokenize(p))
            if len(folded) >= 2:
                groups.append(folded)
        return tuple(groups)

    def add_chunk(self, token_ids: list[int], start_pos: int,
                  k_summary=None, source_id: Optional[str] = None,
                  metadata: Optional[dict] = None,
                  vec: Optional[np.ndarray] = None,
                  start_line: Optional[int] = None,
                  end_line: Optional[int] = None) -> Chunk:
        """Insert one chunk. `start_pos` = stream position of its first token."""
        with self._lock:
            text = self.decode_ids(list(token_ids))
            tf: dict[str, int] = {}
            for t in self._index_terms(text):
                tf[t] = tf.get(t, 0) + 1
            groups = self._identifier_groups(text)
            union = frozenset().union(*groups) if groups else frozenset()
            ch = Chunk(chunk_id=-1, token_ids=list(token_ids), text=text,
                       start_pos=start_pos, end_pos=start_pos + len(token_ids),
                       bm25_tf=tf, len_tokens=len(token_ids), k_summary=k_summary,
                       source_id=source_id, metadata=metadata, vec=vec,
                       start_line=start_line, end_line=end_line,
                       id_groups=groups, id_union=union)
            self._index(ch)
            if self.embedder is not None and \
                    len(self._pending) >= self.embed_batch_size:
                self._flush_embeddings()
            return ch

    def _index(self, ch: Chunk) -> None:
        ch.chunk_id = len(self.chunks)
        self.chunks.append(ch)
        self._sum_len += ch.len_tokens
        self._avgdl = self._sum_len / len(self.chunks)
        self._by_range[(ch.start_pos, ch.end_pos)] = ch.chunk_id
        bisect.insort(self._range_starts, ch.start_pos)
        for term, f in ch.bm25_tf.items():
            self._df[term] = self._df.get(term, 0) + 1
            self._postings.setdefault(term, {})[ch.chunk_id] = f
        if ch.vec is None:
            self._pending.append(ch)
        if ch.source_id is not None:
            self._sources.add(ch.source_id)
        self._dense_mat = None

    def remove_source(self, source_id: str) -> int:
        """Drop every chunk of `source_id` from text, BM25 and dense index."""
        if source_id not in self._sources:  # also covers None
            return 0
        with self._lock:
            keep = [c for c in self.chunks if c.source_id != source_id]
            removed = len(self.chunks) - len(keep)
            if removed:
                self.chunks, self._pending, self._dense_rows = [], [], []
                self._by_range, self._range_starts = {}, []
                self._df, self._postings = {}, {}
                self._sources = set()
                self._dense_mat = None
                self._sum_len, self._avgdl = 0, 1.0
                for ch in keep:
                    self._index(ch)
            return removed

    def has_range(self, start_pos: int, end_pos: int) -> bool:
        with self._lock:
            return (start_pos, end_pos) in self._by_range

    def covered(self, start_pos: int, end_pos: int,
                overlap: float = 0.5) -> bool:
        """True if [start,end) is >=`overlap` covered by existing chunks.
        Chunks are appended in stream order -> ranges are sorted & disjoint."""
        with self._lock:
            want = end_pos - start_pos
            if want <= 0:
                return True
            i = bisect.bisect_right(self._range_starts, start_pos) - 1
            hit = 0
            # check the chunk containing/preceding start_pos and following ones
            j = max(i, 0)
            while j < len(self.chunks):
                ch = self.chunks[j]
                if ch.start_pos >= end_pos:
                    break
                hit += max(0, min(ch.end_pos, end_pos)
                           - max(ch.start_pos, start_pos))
                if hit >= overlap * want:
                    return True
                j += 1
            return False

    def chunk_at(self, pos: int) -> Optional[Chunk]:
        """Chunk containing stream position `pos` (or None)."""
        with self._lock:
            i = bisect.bisect_right(self._range_starts, pos) - 1
            if i < 0:
                return None
            ch = self.chunks[i]
            return ch if ch.start_pos <= pos < ch.end_pos else None

    def chunks_overlapping(self, a: int, b: int) -> list[Chunk]:
        """All chunks intersecting stream range [a, b)."""
        with self._lock:
            i = max(0, bisect.bisect_right(self._range_starts, a) - 1)
            out = []
            while i < len(self.chunks):
                ch = self.chunks[i]
                if ch.start_pos >= b:
                    break
                if ch.end_pos > a:
                    out.append(ch)
                i += 1
            return out

    # ---------------- query ----------------

    def bm25_search(self, query: str, top_k: int = 8,
                    k1: float = 1.5, b: float = 0.75,
                    keep_function_words: bool = False
                    ) -> list[tuple[Chunk, float]]:
        with self._lock:
            q_terms = set(tokenize(query))
            q_raw = set(tokenize(query))  # unfiltered: identifier parts
            # A match on "de"/"the" alone is noise that the RRF fusion ranks
            # as a real hit; keep function words only if nothing else remains.
            if not keep_function_words:
                q_terms = (q_terms - _FUNCTION_WORDS) or q_terms
            if not q_terms or not self.chunks:
                return []
            n = len(self.chunks)
            avgdl = self._avgdl
            scores: dict[int, float] = {}
            for term in q_terms:
                postings = self._postings.get(term)
                if not postings:
                    continue
                df = self._df.get(term, 0)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                for cid, tf in postings.items():
                    dl = max(self.chunks[cid].len_tokens, 1)
                    denom = tf + k1 * (1 - b + b * dl / max(avgdl, 1e-9))
                    scores[cid] = scores.get(cid, 0.0) \
                        + idf * tf * (k1 + 1) / denom
            # Identifier co-occurrence bonus: query terms that are parts of
            # the SAME compound identifier in a chunk ("from data" ->
            # `from_data`, "to nx" -> `_to_nx`) lift that chunk. Uses the
            # unfiltered query terms so function-word parts (from/to) count.
            if q_raw:
                for cid in list(scores):
                    ch = self.chunks[cid]
                    if len(ch.id_union & q_raw) < 2:
                        continue
                    if any(len(g & q_raw) >= 2 for g in ch.id_groups):
                        scores[cid] += _ID_GROUP_BONUS
            ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:top_k]
            return [(self.chunks[cid], s) for cid, s in ranked]

    # ---------------- dense (CPU) index ----------------

    def _flush_embeddings(self):
        """Embed pending chunk texts in batches (fastembed batch_size)."""
        if not self._pending or self.embedder is None:
            return
        import numpy as np
        t0 = time.perf_counter()
        vecs = list(self.embedder.embed([c.text for c in self._pending],
                                        batch_size=self.embed_batch_size))
        if len(vecs) != len(self._pending):
            raise RuntimeError("embedder returned a different number of vectors")
        for ch, v in zip(self._pending, vecs):
            vec = np.array(v, dtype=np.float32)
            n = float(np.linalg.norm(vec))
            if n > 0:
                vec /= n
            ch.vec = vec.astype(np.float16)
        self._dense_mat = None
        self.embed_seconds += time.perf_counter() - t0
        self.n_embedded += len(vecs)
        self._pending = []

    def flush_embeddings(self):
        with self._lock:
            self._flush_embeddings()

    def _dense_matrix(self) -> Optional[np.ndarray]:
        with self._lock:
            self._flush_embeddings()
            if self._dense_mat is None:
                self._dense_rows = [c for c in self.chunks
                                    if c.vec is not None]
                if not self._dense_rows:
                    return None
                import numpy as np
                self._dense_mat = np.stack([c.vec for c in self._dense_rows])
            return self._dense_mat

    def dense_search(self, query: str, top_k: int = 8) -> list[tuple[Chunk, float]]:
        """Cosine similarity over CPU embeddings. Zero VRAM."""
        with self._lock:
            if self.embedder is None or not self.chunks:
                return []
            mat = self._dense_matrix()
            if mat is None:
                return []
            import numpy as np
            qv = np.asarray(list(self.embedder.embed([query]))[0],
                            dtype=np.float32)
            n = float(np.linalg.norm(qv))
            if n > 0:
                qv /= n
            sims = mat.astype(np.float32) @ qv  # fp16 storage -> fp32 matmul
            k = min(top_k, len(sims))
            idx = np.argpartition(-sims, k - 1)[:k]
            idx = idx[np.argsort(-sims[idx])]
            return [(self._dense_rows[int(i)], float(sims[i])) for i in idx]

    def hybrid_search(self, query: str, top_k: int = 8,
                      pool: int = 32) -> list[Chunk]:
        """RRF fusion: score(c) = 1/(k+rank_bm25) + 1/(k+rank_dense)."""
        return [c for c, _ in self._hybrid_scored(query, top_k, pool)]

    def _hybrid_scored(self, query: str, top_k: int,
                       pool: int = 32) -> list[tuple[Chunk, float]]:
        with self._lock:
            bm = self.bm25_search(query, top_k=pool)
            de = self.dense_search(query, top_k=pool)
            rrf: dict[int, float] = {}
            for rank, (ch, _) in enumerate(bm):
                rrf[ch.chunk_id] = rrf.get(ch.chunk_id, 0.0) \
                    + 1.0 / (self.rrf_k + rank)
            for rank, (ch, _) in enumerate(de):
                rrf[ch.chunk_id] = rrf.get(ch.chunk_id, 0.0) \
                    + 1.0 / (self.rrf_k + rank)
            order = sorted(rrf.items(), key=lambda kv: -kv[1])[:top_k]
            return [(self.chunks[cid], s) for cid, s in order]

    # ---------------- multi-hop retrieval ----------------

    # bridge terms also skip the words of the question template
    _STOPWORDS = _FUNCTION_WORDS | frozenset(
        "answer value variable question only nothing else "
        "valor respuesta pregunta solo".split())

    def _bridge_terms(self, chunks: list[Chunk], query: str,
                      k: int = 8) -> list[str]:
        """High-specificity terms present in `chunks` but absent from `query`.
        Scores rare terms (low df) higher; identifiers/codes/digits get a
        bonus. No LLM call."""
        q_terms = set(tokenize(query))
        n = max(len(self.chunks), 1)
        cand: dict[str, float] = {}
        for ch in chunks:
            for term, tf in ch.bm25_tf.items():
                if term in q_terms or term in self._STOPWORDS or len(term) < 3:
                    continue
                df = self._df.get(term, 0)
                # df==1 terms can only re-match chunks already retrieved —
                # they are dead ends for expansion. df>=2 terms are the
                # actual bridges to unfound chunks.
                if df < 2:
                    continue
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                score = idf * min(tf, 3)
                # bonus for identifiers: VAR_123, NB-7741, CRD-9F2X, paths
                if (any(c.isdigit() for c in term) or "_" in term or "-" in term
                        or "/" in term):
                    score *= 1.6
                cand[term] = max(cand.get(term, 0.0), score)
        return [t for t, _ in sorted(cand.items(), key=lambda kv: -kv[1])[:k]]

    def retrieve_multihop(self, query: str, max_hops: int = 2,
                          top_k_per_hop: int = 3, token_budget: int = 1024,
                          mode: str = "hybrid", expand_mode: str = "bm25",
                          bridge_terms_k: int = 8,
                          scores_out: Optional[dict[int, float]] = None
                          ) -> tuple[list[Chunk], int]:
        """Iterative retrieval for chained dependencies (A -> B -> C).

        Hop 1: `mode` search on `query`. Expansion hops use `expand_mode`
        (default bm25): bridge terms are exact identifiers, where lexical
        match beats dense similarity and avoids RRF noise. Returns
        (ordered unique chunks fitting `token_budget`, n_searches).

        If `scores_out` is given it receives chunk_id -> score in [0, 1],
        relative to the best hit of the search that found the chunk and divided
        by (hop + 1). Raw RRF and BM25 scales are not comparable."""
        with self._lock:
            seen: dict[int, Chunk] = {}
            order: list[int] = []
            bridge_q = query
            n_searches = 0
            for hop in range(max(1, max_hops)):
                hop_mode = mode if hop == 0 else expand_mode
                scored = self.search_scored(bridge_q, top_k=top_k_per_hop,
                                            mode=hop_mode)
                found = [c for c, _ in scored]
                n_searches += 1
                if scores_out is not None and scored:
                    best = max(s for _, s in scored)
                    for c, s in scored:
                        rel = max(s, 0.0) / best if best > 0 else 0.0
                        scores_out.setdefault(c.chunk_id, rel / (hop + 1))
                new = [c for c in found if c.chunk_id not in seen]
                for c in new:
                    seen[c.chunk_id] = c
                    order.append(c.chunk_id)
                if hop + 1 >= max_hops or not new:
                    break
                terms = self._bridge_terms(list(seen.values()), query,
                                           k=bridge_terms_k)
                if not terms:
                    break
                bridge_q = " ".join(terms[:bridge_terms_k])
            # pack into token budget preserving retrieval order (hop-1 first)
            picked: list[Chunk] = []
            used = 0
            for cid in order:
                ch = seen[cid]
                if used + ch.len_tokens <= token_budget or not picked:
                    picked.append(ch)
                    used += ch.len_tokens
            return picked, n_searches

    def search_scored(self, query: str, top_k: int = 8,
                      mode: str = "bm25") -> list[tuple[Chunk, float]]:
        if mode == "dense":
            return self.dense_search(query, top_k=top_k)
        if mode == "hybrid":
            return self._hybrid_scored(query, top_k)
        return self.bm25_search(query, top_k=top_k)

    def search(self, query: str, top_k: int = 8,
               mode: str = "bm25") -> list[Chunk]:
        """Chunks for the KV engine (`recall` uses `search_scored` instead).

        In bm25 mode, free slots up to `top_k` are filled, after the content
        matches, with chunks that share only function words: a small generator
        confuses look-alike facts when it sees nothing but competing matches."""
        with self._lock:
            found = [c for c, _ in
                     self.search_scored(query, top_k=top_k, mode=mode)]
            if mode == "bm25" and len(found) < top_k:
                have = {c.chunk_id for c in found}
                weak = self.bm25_search(query, top_k=top_k + len(have),
                                        keep_function_words=True)
                found += [c for c, _ in weak
                          if c.chunk_id not in have][:top_k - len(found)]
            return found

    @property
    def dense_index_bytes(self) -> int:
        with self._lock:
            queued = self._pending if self.embedder is not None else []
            return (sum(c.vec.nbytes for c in self.chunks
                        if c.vec is not None)
                    + (self._dense_mat.nbytes
                       if self._dense_mat is not None else 0)
                    + sum(len(c.text) * 4 for c in queued))

    # ---------------- stats ----------------

    @property
    def nbytes_text(self) -> int:
        with self._lock:
            return sum(len(c.text) for c in self.chunks)

    def __len__(self) -> int:
        with self._lock:
            return len(self.chunks)
