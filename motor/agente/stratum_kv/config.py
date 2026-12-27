"""Hyperparameters for Stratum-KV.

VRAM budget math (Qwen2.5-1.5B-Instruct):
  per token per layer  = 2 (K,V) * 2 kv_heads * 128 head_dim * 2 bytes = 1024 B
  per token all layers = 28 * 1024 B = 28 KiB  (matches spec: 28,672 B)
"""

from __future__ import annotations

from dataclasses import dataclass, field

BYTES_PER_TOKEN = 28 * 2 * 2 * 128 * 2  # 28,672 B/token across all layers


@dataclass
class StratumConfig:
    model_id: str = "Qwen/Qwen2.5-1.5B-Instruct"
    load_in_4bit: bool = False       # BitsAndBytes NF4 for large models
    num_layers: int = 28
    num_kv_heads: int = 2
    head_dim: int = 128
    dtype_name: str = "bfloat16"

    # ---- Estrato 0: fixed VRAM ----
    sinks: int = 8                  # attention-sink anchor tokens (never evicted)
    window: int = 512               # recent local window in FP16/BF16
    scratch_mb: float = 25.0        # scratchpad budget for recovered blocks
    max_vram_kv_mb: float = 50.0    # hard cap; tests assert we stay below

    # ---- Estrato 1: exact-text memory in RAM ----
    chunk_size: int = 256           # B: tokens per historical chunk
    use_quest_summary: bool = True  # min/max K summaries per chunk (RAM only)

    # ---- Estrato 2: hot KV cache in RAM ----
    ram_kv_pool_mb: float = 2048.0
    enable_ram_pool: bool = True
    recompute_pad: int = 256       # left-context tokens prepended when
                                   # recomputing chunk KV (fidelity fix)

    # ---- retrieval ----
    top_k: int = 4                  # chunks injected into scratchpad
    retrieve_query_tokens: int = 128  # last-N prompt tokens used as BM25 query
    retrieval_mode: str = "bm25"    # "bm25" | "dense" | "hybrid" (RRF)
    # fastembed, CPU only; multilingual (384-d, truncates at 128 tokens)
    dense_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    dense_cache_dir: str = ""       # local fastembed cache (offline)
    rrf_k: float = 60.0             # Reciprocal Rank Fusion constant

    # ---- engine ----
    prefill_block: int = 1024      # ingest block; scratch is empty during ingest
    max_new_tokens: int = 64
    min_new_tokens: int = 0         # suppress EOS before this many tokens
    rope_remap: bool = True         # compact positions into [0, L) after seal
    compact_interval: int = 64      # re-compact every N decode tokens (0=never)
    pyramid_mode: str = "uniform"   # "uniform" | "pyramid"
    seed: int = 0

    @property
    def dtype(self):
        import torch
        return {"bfloat16": torch.bfloat16, "float16": torch.float16,
                "float32": torch.float32}[self.dtype_name]

    @property
    def bytes_per_token_all_layers(self) -> int:
        return BYTES_PER_TOKEN

    def scratch_tokens_total(self) -> int:
        """Total scratchpad tokens across ALL layers (VRAM budget basis)."""
        return int(self.scratch_mb * 1024 * 1024 / BYTES_PER_TOKEN)

    def scratch_cap_per_layer(self) -> list[int]:
        """Max injected scratch tokens per layer.

        scratch_tokens_total() counts tokens stored in EVERY layer (uniform
        mode): total scratch VRAM = scratch_tokens_total * num_layers *
        bytes_per_token_layer = scratch_mb. In pyramid mode the per-layer
        caps vary but sum to num_layers * scratch_tokens_total.
        """
        s = self.scratch_tokens_total()
        n = self.num_layers
        if self.pyramid_mode == "pyramid":
            # linear decay around mean s; weights sum to n
            weights = [1.6 - 1.2 * i / max(n - 1, 1) for i in range(n)]
            mean_w = sum(weights) / n
            shares = [s * w / mean_w for w in weights]
        else:
            shares = [float(s)] * n
        return [int(round(x)) for x in shares]

    def vram_kv_bytes_upper_bound(self) -> int:
        """Worst-case KV bytes.

        Two scenarios bound the peak:
          - steady state with full scratchpad: sum_i (S + W + cap_i) * bpt
          - ingest transient: scratch empty, one prefill_block appended:
            num_layers * (S + W + prefill_block) * bpt
        """
        bpt_layer = 2 * self.num_kv_heads * self.head_dim * 2
        caps = self.scratch_cap_per_layer()
        steady = sum(self.sinks + self.window + c for c in caps) * bpt_layer
        ingest = self.num_layers * (self.sinks + self.window + self.prefill_block) * bpt_layer
        return max(steady, ingest)
