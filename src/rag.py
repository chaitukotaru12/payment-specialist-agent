"""The retrieval part of RAG: find the contract passages that answer a question.

How it works, in three steps:
  1. Chunk  - split every contract into small pieces, one per "## " section.
  2. Index  - count which words appear in which chunk.
  3. Search - score each chunk against the question with BM25 and return the best few.

BM25 is a classic keyword-ranking formula (it is what many search engines started
with). It is used here because you can read every line of it. Production RAG systems
usually swap step 2-3 for "embeddings" (numbers that capture meaning, so "fee" can
match "rate") stored in a vector database, often combined with BM25. The idea is the
same: retrieve a few relevant passages, then hand them to the model to read.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

CONTRACTS = Path(__file__).resolve().parent.parent / "contracts"
STOPWORDS = set("a an and are as at be by for from has in is it of on or that the this to "
                "with will shall any all only not no than per its".split())


@dataclass
class Chunk:
    source: str   # file name, e.g. MSA_Helix_Lab_Services.md
    title: str    # the document's first heading
    section: str  # the "## " heading of this chunk
    text: str     # the chunk itself, including the document header lines

    def cite(self) -> str:
        return f"{self.source} > {self.section}"


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower())
    return [w for w in words if w not in STOPWORDS]


def load_chunks(folder: Path = CONTRACTS) -> list[Chunk]:
    """Step 1: one chunk per '## ' section. Each chunk keeps the document's header
    (vendor, PO, status) so a retrieved clause never loses its context."""
    chunks = []
    for path in sorted(folder.glob("*.md")):
        parts = re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.M)
        header, sections = parts[0].strip(), parts[1:]
        title = header.splitlines()[0].lstrip("# ").strip()
        for sec in sections:
            heading, _, body = sec.partition("\n")
            chunks.append(Chunk(path.name, title, heading.strip(),
                                f"{header}\n\n## {heading.strip()}\n{body.strip()}"))
    return chunks


class ContractIndex:
    """Steps 2 and 3: a small BM25 search index over the chunks."""

    def __init__(self, chunks: list[Chunk], k1: float = 1.5, b: float = 0.75):
        self.chunks, self.k1, self.b = chunks, k1, b
        self.tokens = [tokenize(c.text) for c in chunks]
        self.avg_len = sum(map(len, self.tokens)) / len(self.tokens)
        df = Counter(w for toks in self.tokens for w in set(toks))
        n = len(chunks)
        # Rare words (like "biostatistician" or "PO-4504") count for more than common ones
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}

    def score(self, query_tokens: list[str], i: int) -> float:
        tf, length, total = Counter(self.tokens[i]), len(self.tokens[i]), 0.0
        for w in query_tokens:
            if w in tf:
                f = tf[w]
                total += self.idf[w] * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * length / self.avg_len))
        return total

    def search(self, query: str, k: int = 4) -> list[tuple[float, Chunk]]:
        q = tokenize(query)
        scored = [(self.score(q, i), c) for i, c in enumerate(self.chunks)]
        scored = [s for s in scored if s[0] > 0]
        return sorted(scored, key=lambda s: s[0], reverse=True)[:k]


if __name__ == "__main__":
    import sys
    question = " ".join(sys.argv[1:]) or "Biostatistician added to PO-4504 change order"
    index = ContractIndex(load_chunks())
    print(f"{len(index.chunks)} chunks indexed. Top matches for: {question!r}\n")
    for score, chunk in index.search(question):
        print(f"[{score:5.2f}] {chunk.cite()}")
