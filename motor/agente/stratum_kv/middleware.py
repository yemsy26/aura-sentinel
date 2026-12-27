"""Stratum-KV middleware: model-agnostic session + LM Studio connector.

PyTorch-free layer (numpy + fastembed only) over the Estrato-1 index
(exact-text chunks + BM25 + CPU embeddings + RRF, plus iterative multi-hop
retrieval). Designed for coding agents: ingest once, then either `recall()`
blocks as a tool result (keeps the agent's history and prefix cache intact) or
`compile_messages()` a standalone OpenAI-style request.
"""

from __future__ import annotations

import copy
import json
import os
import re
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Callable, Optional

# numpy is imported where it is used: bm25 mode must run without it.
from .config import StratumConfig
from .memory_store import Chunk, MemoryStore

_SESSION_FORMAT = "stratum-session-v2"
_SESSION_FILE = "session.json"
_VECTORS_RE = re.compile(r"vectors-[0-9a-f]{32}\.npy")
_MSG_OVERHEAD = 8  # chat-template framing, tokens per message
_WORD_RE = re.compile(r"\S+\s*|\s+")  # lossless: "".join(findall(s)) == s
_EST_RE = re.compile(
    r"(?P<word>[A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f]+)"
    r"|(?P<gap>[ \t]{2,}| (?=\d))|(?P<nl>\n+)|(?P<num>[\d_]+)"
    r"|(?P<punct>[^\w\s]+)|(?P<ws>\s)|(?P<other>.)")
_DEF_LINE_RE = re.compile(r"\b(?:def|class)\s+\w+")


def _default_count_tokens(text: str) -> int:
    """Conservative token estimate without a tokenizer.

    Latin letter runs cost ~1 token per 3.75 chars; digits/underscores and
    newlines cost 1 per char; punctuation runs cost ~1 per 1.5 chars; a
    lone space costs ~0 (it merges into the neighbouring token). It stays
    conservative — on Python code the real/estimated ratio measured with the
    Qwen2.5 tokenizer stays below 1.0 — but it no longer wastes half the
    budget. It is still an estimate: for an exact limit pass the model's own
    counter, e.g. with `tokenizers`:

        tok = Tokenizer.from_file("tokenizer.json")
        StratumSession(count_tokens=lambda s: len(
            tok.encode(s, add_special_tokens=False).ids))
    """
    n = 0
    for m in _EST_RE.finditer(text):
        s = m.group()
        g = m.lastgroup
        if g == "word":
            n += (4 * len(s) + 14) // 15
        elif g == "gap":
            n += 1
        elif g == "nl" or g == "num":
            n += len(s)
        elif g == "punct":
            if s.isascii():
                n += (2 * len(s) + 2) // 3
            else:
                n += len(s.encode("utf-8", "surrogatepass")) - 1
        elif g == "other":
            n += len(s.encode("utf-8", "surrogatepass")) - 1
    return n


def _split_long(piece: str, max_tokens: int,
                count: Callable[[str], int]) -> list[str]:
    if len(piece) <= 1 or count(piece) <= max_tokens:
        return [piece]
    mid = len(piece) // 2
    return (_split_long(piece[:mid], max_tokens, count)
            + _split_long(piece[mid:], max_tokens, count))


def _split_text(text: str, max_tokens: int,
                count: Callable[[str], int]) -> list[str]:
    """Lossless chunking: "".join(result) == text. Breaks at line ends when
    possible, then at words, then inside a very long token."""
    pieces: list[str] = []
    for line in text.splitlines(keepends=True):
        if count(line) <= max_tokens:
            pieces.append(line)
        else:
            for word in _WORD_RE.findall(line):
                pieces.extend(_split_long(word, max_tokens, count))
    chunks: list[str] = []
    cur = ""
    for piece in pieces:
        if cur and count(cur + piece) > max_tokens:
            chunks.append(cur)
            cur = piece
        else:
            cur += piece
    if cur:
        chunks.append(cur)
    return chunks


def _join(chunks: list[Chunk]) -> str:
    """Concatenate position-sorted chunks: neighbours from one document are
    glued back exactly, anything else starts on a new line."""
    out: list[str] = []
    prev = None
    for c in chunks:
        if prev is not None and prev.end_pos != c.start_pos \
                and not prev.text.endswith("\n"):
            out.append("\n")
        out.append(c.text)
        prev = c
    return "".join(out)


class StratumSession:
    """Stateful ingest + retrieve session over exact text.

    Chunk text is stored byte-for-byte as ingested; normalization happens only
    on the temporary copy the BM25 tokenizer sees.
    """

    def __init__(self, chunk_tokens: int = 128, window_tokens: int = 512,
                 retrieval_mode: str = "bm25", rrf_k: float = 60.0,
                 dense_cache_dir: Optional[str] = None,
                 count_tokens: Optional[Callable[[str], int]] = None,
                 embedder=None):
        if chunk_tokens < 1:
            raise ValueError("chunk_tokens must be >= 1")
        if retrieval_mode not in ("bm25", "dense", "hybrid"):
            raise ValueError(f"unknown retrieval_mode: {retrieval_mode!r}")
        self.chunk_tokens = chunk_tokens
        self.window_tokens = window_tokens
        self.retrieval_mode = retrieval_mode
        self.count_tokens = count_tokens or _default_count_tokens
        self.last_compile: Optional[dict] = None
        self._word_pos = 0
        self._loaded_model: Optional[str] = None

        self.store = MemoryStore(chunk_size=chunk_tokens, decode_ids="".join,
                                 embedder=embedder, rrf_k=rrf_k)
        if embedder is None and retrieval_mode != "bm25":
            self.store.embedder = _make_embedder(dense_cache_dir)
            if self.store.embedder is None:
                raise ImportError(
                    f"retrieval_mode={retrieval_mode!r} needs fastembed "
                    "(pip install fastembed) or an explicit embedder; "
                    "use retrieval_mode='bm25' otherwise")

    # ------------------------------------------------------------- ingest

    def ingest(self, text: str, source_id: Optional[str] = None,
               metadata: Optional[dict] = None) -> int:
        """Chunk `text` into the store. Returns the number of chunks added.

        With a `source_id` (e.g. a file path), every chunk previously ingested
        under it is removed first, so an edited file never returns stale text.
        """
        if isinstance(source_id, dict):
            raise TypeError("second argument is source_id; use metadata=...")
        source_id = None if source_id is None else str(source_id)
        if metadata is not None:
            # private copy, and fail here rather than later in save()
            metadata = json.loads(json.dumps(metadata))
        parts = _split_text(text, self.chunk_tokens, self.count_tokens)
        # remove + insert is ONE atomic operation: a concurrent recall()
        # never sees the source half-deleted.
        with self.store.lock:
            self.store.remove_source(source_id)
            off = 0
            for part in parts:
                words = _WORD_RE.findall(part)
                # 1-based line span of this chunk in the original text
                start_line = text.count("\n", 0, off) + 1
                nl = part.count("\n")
                end_line = start_line + nl - (1 if part.endswith("\n") else 0)
                self.store.add_chunk(words, start_pos=self._word_pos,
                                     source_id=source_id, metadata=metadata,
                                     start_line=start_line,
                                     end_line=end_line)
                self._word_pos += len(words)
                off += len(part)
            self._word_pos += 1  # gap: marks the document boundary
        return len(parts)

    def delete(self, source_id: str) -> int:
        """Forget a source. Returns the number of chunks removed."""
        with self.store.lock:
            return self.store.remove_source(str(source_id))

    @property
    def n_chunks(self) -> int:
        return len(self.store)

    def _tail(self, budget: int) -> str:
        """Most recently ingested text, at most `budget` tokens."""
        out: list[str] = []
        used = 0
        later = None
        with self.store.lock:
            chunks = list(reversed(self.store.chunks))
        for ch in chunks:
            words = list(ch.token_ids)
            if later is not None and ch.end_pos != later.start_pos \
                    and not ch.text.endswith("\n"):
                words.append("\n")
            for word in reversed(words):
                used += self.count_tokens(word)
                if used > budget:
                    return "".join(reversed(out))
                out.append(word)
            later = ch
        return "".join(reversed(out))

    @property
    def window_text(self) -> str:
        return self._tail(self.window_tokens)

    # ----------------------------------------------------------- retrieve

    def _retrieve(self, query: str, multihop: bool, top_k: int = 8,
                  pool: Optional[int] = None) -> list[tuple[Chunk, float]]:
        """Candidates in priority order with a 0..1 score. Callers apply the
        token budget. `pool` widens the candidate list beyond `top_k` (used
        as neighbour-expansion anchors, not as hits)."""
        if multihop:
            scores: dict[int, float] = {}
            chunks, _ = self.store.retrieve_multihop(
                query, max_hops=2, top_k_per_hop=top_k, token_budget=10 ** 12,
                mode=self.retrieval_mode, scores_out=scores)
            return [(c, scores.get(c.chunk_id, 0.0)) for c in chunks]
        found = self.store.search_scored(query, top_k=pool or top_k,
                                         mode=self.retrieval_mode)
        best = max((s for _, s in found), default=0.0)
        return [(c, max(s, 0.0) / best if best > 0 else 0.0)
                for c, s in found]

    @staticmethod
    def _block(ch: Chunk, score: float) -> dict:
        return {"text": ch.text, "source_id": ch.source_id, "score": score,
                "metadata": copy.deepcopy(ch.metadata) or {},
                "start_line": ch.start_line, "end_line": ch.end_line}

    def recall(self, query: str, max_tokens: int = 2048,
               multihop: bool = False, top_k: int = 8) -> list[dict]:
        """Relevant blocks for a `recordar(query)` tool result.

        Returns [{"text", "source_id", "score", "metadata", "start_line",
        "end_line"}] in priority order. After the direct hits, neighbouring
        chunks of the same `source_id` are appended (ring order by distance)
        while `max_tokens` lasts, so a retrieved function arrives complete
        with its surrounding lines instead of a mid-function slice. The
        summed `count_tokens` of the texts is <= `max_tokens`; a block that
        does not fit is skipped, never cut. Builds no messages, so the
        caller's history and prefix cache are untouched.
        """
        with self.store.lock:
            out: list[dict] = []
            used = 0
            seen_ids: set[int] = set()
            hits: list[tuple[Chunk, float]] = []
            anchors: list[tuple[Chunk, float]] = []
            skip_mids: set[int] = set()
            for ch, score in self._retrieve(query, multihop, top_k,
                                            pool=top_k + 12):
                anchors.append((ch, score))
                if len(hits) >= top_k:
                    continue
                # Weak tail hits (score << best) still anchor neighbour
                # expansion but do not spend hit budget on their own block.
                if len(hits) >= 3 and score < 0.1:
                    skip_mids.add(ch.chunk_id)
                    continue
                n = self.count_tokens(ch.text)
                if used + n > max_tokens:
                    continue
                used += n
                seen_ids.add(ch.chunk_id)
                hits.append((ch, score))
                out.append(self._block(ch, score))

            def emit(j: int, score: float) -> bool:
                nonlocal used
                if j in seen_ids:
                    return False
                nb = self.store.chunks[j]
                n = self.count_tokens(nb.text)
                if used + n > max_tokens:
                    return False
                used += n
                seen_ids.add(j)
                out.append(self._block(nb, score))
                return True

            # Lower-ranked anchors that start a definition still deserve
            # their own block: emit those mids before spending the rest of
            # the budget on neighbours, so a relevant chunk ranked just
            # below top_k is not starved. Non-definition anchors are left
            # to the neighbour pass to keep the budget for context.
            hoisted = 0
            for ch, score in anchors[top_k:top_k + 12]:
                if hoisted >= 4:
                    break
                if ch.chunk_id not in seen_ids \
                        and _DEF_LINE_RE.search(ch.text) \
                        and emit(ch.chunk_id, score):
                    hoisted += 1
            # Neighbour expansion, best anchors first: each anchor walks its
            # contiguous run (same source_id, abutting positions = same
            # document) outward in both directions until the budget ends.
            chunks = self.store.chunks

            def run_bounds(mid: int):
                src = chunks[mid].source_id
                lo = mid
                while lo - 1 >= 0 and chunks[lo - 1].source_id == src \
                        and chunks[lo].start_pos == chunks[lo - 1].end_pos:
                    lo -= 1
                hi = mid
                while hi + 1 < len(chunks) \
                        and chunks[hi + 1].source_id == src \
                        and chunks[hi + 1].start_pos == chunks[hi].end_pos:
                    hi += 1
                return lo, hi

            # Definition-bearing anchors first: their neighbourhoods are
            # what completes a retrieved function; caller-only chunks rank
            # lower for expansion even if they scored well as hits.
            exp_anchors = sorted(
                anchors,
                key=lambda ac: 0 if _DEF_LINE_RE.search(ac[0].text) else 1)
            for ch, score in exp_anchors:
                mid = ch.chunk_id
                lo, hi = run_bounds(mid)
                if mid not in seen_ids and mid not in skip_mids:
                    emit(mid, score)
                for step in (1, -1):
                    j = mid + step
                    while lo <= j <= hi:
                        if j in seen_ids:
                            j += step
                            continue
                        if not emit(j, score):
                            break
                        j += step
            return out

    # ------------------------------------------------------------ compile

    def compile_messages(self, user_query: str,
                         system_prompt: str = "",
                         max_context_tokens: int = 2048,
                         multihop: bool = True) -> list[dict]:
        """Build a standalone OpenAI-style request:
        [system, user(<retrieved context> + <recent window> + query)].

        The whole request (system prompt, wrappers and per-message framing
        included) stays within `max_context_tokens` as measured by
        `count_tokens`; less relevant chunks are dropped first. Raises
        ValueError if the system prompt and query alone do not fit. It carries
        no history or tool calls: agents should use `recall()`.
        """
        t0 = time.perf_counter()
        picked: list[Chunk] = []
        window = ""

        def build(chunks: list[Chunk], win: str) -> str:
            content = ""
            if chunks:
                ordered = sorted(chunks, key=lambda c: c.start_pos)
                content += ("<retrieved_context>\n" + _join(ordered)
                            + "\n</retrieved_context>\n\n")
            if win:
                content += f"<recent_context>\n{win}\n</recent_context>\n\n"
            return content + user_query

        def total(content: str) -> int:
            n = self.count_tokens(content) + _MSG_OVERHEAD
            if system_prompt:
                n += self.count_tokens(system_prompt) + _MSG_OVERHEAD
            return n

        floor = total(user_query)
        if floor > max_context_tokens:
            raise ValueError(
                f"system prompt + query need {floor} tokens, over "
                f"max_context_tokens={max_context_tokens}")
        window = self._tail(min(self.window_tokens,
                                (max_context_tokens - floor) // 4))
        if total(build([], window)) > max_context_tokens:
            window = ""
        for ch, _ in self._retrieve(user_query, multihop):
            if total(build(picked + [ch], window)) <= max_context_tokens:
                picked.append(ch)

        picked.sort(key=lambda c: c.start_pos)
        content = build(picked, window)
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": content})
        est = total(content)
        self.last_compile = {
            "n_chunks": len(picked),
            "chunk_ids": [c.chunk_id for c in picked],
            "est_context_tokens": self.count_tokens(_join(picked)),
            "est_total_tokens": est,
            "max_context_tokens": max_context_tokens,
            "multihop": multihop,
            "compile_ms": (time.perf_counter() - t0) * 1000,
            "within_budget": est <= max_context_tokens,
        }
        return messages

    # ---------------------------------------------------------- persistence

    def _embed_model(self) -> Optional[str]:
        if self.store.embedder is None:
            return self._loaded_model
        return getattr(self.store.embedder, "model_name", None)

    def save(self, path: str | Path):
        """Write `path/session.json` (texts, metadata) and
        `path/vectors-<id>.npy` (fp16). No pickle."""
        path = Path(path)
        if path.exists() and not path.is_dir():
            raise ValueError(f"{path} is a file; save() writes a directory")
        self.store.flush_embeddings()
        with self.store.lock:
            snapshot = [(c.text, c.start_pos, c.source_id, c.metadata,
                         c.start_line, c.end_line, c.vec)
                        for c in self.store.chunks]
        path.mkdir(parents=True, exist_ok=True)
        chunks, vecs = [], []
        for text, start, sid, meta, sline, eline, vec in snapshot:
            row = None
            if vec is not None:
                row = len(vecs)
                vecs.append(vec)
            chunks.append({"text": text, "start": start, "source_id": sid,
                           "metadata": meta, "row": row,
                           "start_line": sline, "end_line": eline})
        vec_name = None
        if vecs:
            import numpy as np
            vec_name = f"vectors-{uuid.uuid4().hex}.npy"
            np.save(path / vec_name, np.stack(vecs), allow_pickle=False)
        payload = {
            "format": _SESSION_FORMAT,
            "chunk_tokens": self.chunk_tokens,
            "window_tokens": self.window_tokens,
            "retrieval_mode": self.retrieval_mode,
            "rrf_k": self.store.rrf_k,
            "word_pos": self._word_pos,
            "embed_model": self._embed_model(),
            "vectors": vec_name,
            "chunks": chunks,
        }
        tmp = path / (_SESSION_FILE + ".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp, path / _SESSION_FILE)  # single commit point
        for old in path.glob("vectors-*.npy"):
            if old.name != vec_name and _VECTORS_RE.fullmatch(old.name):
                old.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: str | Path,
             dense_cache_dir: Optional[str] = None,
             embedder=None, **kwargs) -> "StratumSession":
        path = Path(path)
        if path.is_file():
            raise ValueError(
                f"{path} is a file: old pickle sessions are not loaded because "
                "they can execute code. Re-ingest the documents.")
        p = json.loads((path / _SESSION_FILE).read_text(encoding="utf-8"))
        if p.get("format") != _SESSION_FORMAT:
            raise ValueError(f"unknown session format: {p.get('format')!r}")
        params = {k: p[k] for k in ("chunk_tokens", "window_tokens",
                                    "retrieval_mode", "rrf_k")}
        params.update(kwargs)
        sess = cls(dense_cache_dir=dense_cache_dir, embedder=embedder,
                   **params)

        mat = None
        name = p["vectors"]
        if name is not None:
            if not _VECTORS_RE.fullmatch(name):
                raise ValueError(f"unexpected vectors file name: {name!r}")
            import numpy as np
            mat = np.load(path / name, allow_pickle=False)
            rows = [c["row"] for c in p["chunks"] if c["row"] is not None]
            if mat.ndim != 2 or mat.dtype != np.float16 \
                    or rows != list(range(len(mat))):
                raise ValueError("vectors file does not match the chunks")
        sess._loaded_model = p["embed_model"]
        if sess.store.embedder is not None and \
                getattr(sess.store.embedder, "model_name", None) \
                != p["embed_model"]:
            mat = None  # made by another model: re-embed lazily

        for c in p["chunks"]:
            vec = None
            if mat is not None and c["row"] is not None:
                vec = mat[c["row"]].copy()
            sess.store.add_chunk(_WORD_RE.findall(c["text"]),
                                 start_pos=c["start"],
                                 source_id=c["source_id"],
                                 metadata=c["metadata"], vec=vec,
                                 start_line=c.get("start_line"),
                                 end_line=c.get("end_line"))
        sess._word_pos = p["word_pos"]
        return sess


def _make_embedder(dense_cache_dir: Optional[str]):
    """Lazy fastembed CPU embedder (same default model as the engine path)."""
    try:
        from fastembed import TextEmbedding
    except ImportError:
        return None
    kw = {"providers": ["CPUExecutionProvider"]}
    if dense_cache_dir:
        kw["cache_dir"] = str(dense_cache_dir)
    return TextEmbedding(model_name=StratumConfig.dense_model, **kw)


class LMStudioClient:
    """Minimal OpenAI-compatible chat client (LM Studio default
    http://localhost:1234/v1)."""

    def __init__(self, base_url: str = "http://localhost:1234/v1",
                 model: Optional[str] = None, timeout: float = 120.0,
                 api_key: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.api_key = api_key

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {self.api_key}"}
                        if self.api_key else {})},
            method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.loads(r.read().decode())

    def list_models(self) -> list[str]:
        with urllib.request.urlopen(self.base_url + "/models",
                                    timeout=self.timeout) as r:
            return [m["id"] for m in json.loads(r.read().decode())["data"]]

    def available(self) -> bool:
        try:
            self.list_models()
            return True
        except Exception:
            return False

    def chat(self, messages: list[dict], model: Optional[str] = None,
             temperature: float = 0.0, max_tokens: int = 256, **kw) -> str:
        payload = {"model": model or self.model or "local-model",
                   "messages": messages, "temperature": temperature,
                   "max_tokens": max_tokens, **kw}
        resp = self._post("/chat/completions", payload)
        return resp["choices"][0]["message"]["content"]
