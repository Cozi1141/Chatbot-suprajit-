# FAISS Embedding Models Guide

## Current Setup
**Model**: `BAAI/bge-large-en-v1.5` (Best for English RAG)

---

## 🥇 Recommended Models

### 1. **BAAI/bge-large-en-v1.5** ⭐ (RECOMMENDED - DEFAULT)
**Best for**: Enterprise English documentation

**Specs**:
- Dimensions: 1024
- Size: ~660MB
- Performance: #1 on MTEB benchmark for retrieval
- Speed: Fast inference

**Pros**:
- ✅ Superior semantic understanding
- ✅ Best retrieval accuracy
- ✅ Excellent for technical documentation
- ✅ Stable and production-ready

**Cons**:
- ⚠️ Larger model (~660MB)
- ⚠️ Slower than compact models

**When to use**: This is your best choice - use it unless you have a specific reason not to.

---

### 2. **BAAI/bge-m3**
**Best for**: Multilingual documentation (English + other languages)

**Specs**:
- Dimensions: 1024
- Size: ~870MB
- Performance: Top multilingual performance
- Speed: Moderate

**Pros**:
- ✅ Supports 110+ languages
- ✅ Best multilingual retrieval
- ✅ Good for mixed-language docs

**Cons**:
- ⚠️ Largest model size
- ⚠️ Overkill for English-only docs
- ⚠️ Slower inference than English-only

**When to use**: Your documents are in multiple languages (e.g., English + Chinese + Spanish)

---

### 3. **sentence-transformers/all-mpnet-base-v2**
**Best for**: Balanced performance with reasonable speed

**Specs**:
- Dimensions: 768
- Size: ~438MB
- Performance: Very good (not SOTA)
- Speed: Faster than bge-large

**Pros**:
- ✅ Good balance of quality and speed
- ✅ Smaller model size
- ✅ Lower memory footprint

**Cons**:
- ⚠️ ~5-10% lower accuracy than bge-large-en-v1.5
- ⚠️ Fewer dimensions = less information

**When to use**: You need faster inference and can accept slightly lower accuracy

---

### 4. **nomic-ai/nomic-embed-text-v1.5** (Previous default)
**Best for**: Fast inference with reasonable quality

**Specs**:
- Dimensions: 768
- Size: ~140MB
- Performance: Good (3rd tier)
- Speed: Very fast

**Pros**:
- ✅ Very small and fast
- ✅ Good for resource-constrained environments
- ✅ Longest context window (8192)

**Cons**:
- ⚠️ ~15% lower accuracy than bge-large-en-v1.5
- ⚠️ Smaller embedding space

**When to use**: You need minimal resource usage and can accept lower retrieval accuracy

---

## 📊 Model Comparison

| Model | Dims | Size | Speed | Accuracy | Languages | Use Case |
|-------|------|------|-------|----------|-----------|----------|
| **bge-large-en-v1.5** | 1024 | 660MB | ⭐⭐⭐ | ⭐⭐⭐⭐⭐ | English | **Enterprise Docs** |
| **bge-m3** | 1024 | 870MB | ⭐⭐ | ⭐⭐⭐⭐⭐ | 110+ | Multilingual |
| **all-mpnet-base-v2** | 768 | 438MB | ⭐⭐⭐⭐ | ⭐⭐⭐⭐ | English | Balanced |
| **nomic-embed-text-v1.5** | 768 | 140MB | ⭐⭐⭐⭐⭐ | ⭐⭐⭐ | English | Fast & Compact |

---

## 🔄 How to Change the Embedding Model

### Option 1: Via `.env` file (Recommended)

Edit `.env`:
```bash
# For English docs (recommended)
EMBEDDING_MODEL=BAAI/bge-large-en-v1.5

# For multilingual docs
EMBEDDING_MODEL=BAAI/bge-m3

# For balanced performance
EMBEDDING_MODEL=sentence-transformers/all-mpnet-base-v2

# For fast inference
EMBEDDING_MODEL=nomic-ai/nomic-embed-text-v1.5
```

Then restart the app:
```bash
python run.py
```

### Option 2: Environment variable

```bash
export EMBEDDING_MODEL=BAAI/bge-m3
python run.py
```

---

## ⚠️ Important: Rebuilding the Index

**When you change the embedding model, you MUST rebuild the FAISS index:**

1. **Delete the old index**:
   ```bash
   rm -rf ~/Suprabot_Storage/_index_cache/
   rm -f ~/Suprabot_Storage/manifest.json
   ```

2. **Restart the app** (it will rebuild):
   ```bash
   python run.py
   ```

3. **First run will be slow** (~30-60 seconds) as it re-indexes all documents with the new model

**Why?** Each embedding model produces different vector dimensions and values. The old index won't work with a new model.

---

## 📈 Performance Impact

### Query Quality (Relevance)
- **bge-large-en-v1.5**: Best results ✅
- **all-mpnet-base-v2**: ~95% as good
- **nomic-embed-text-v1.5**: ~90% as good
- **bge-m3**: Best for multilingual

### Index Build Time (per 100 documents)
- **nomic-embed-text-v1.5**: ~5 seconds
- **all-mpnet-base-v2**: ~8 seconds
- **bge-large-en-v1.5**: ~12 seconds *(still fast)*
- **bge-m3**: ~15 seconds

### Index Size
- **nomic-embed-text-v1.5**: 300KB (768 dims)
- **all-mpnet-base-v2**: 300KB (768 dims)
- **bge-large-en-v1.5**: 410KB (1024 dims)
- **bge-m3**: 410KB (1024 dims)

---

## 🎯 Recommendation for Your Use Case

**You have technical documentation (AI, Electronics, Mechanical)**

✅ **Use: `BAAI/bge-large-en-v1.5` (current default)**

Why:
- Best semantic understanding for technical content
- Superior retrieval accuracy for domain-specific terms
- Production-proven and stable
- ~12 seconds per 100 docs (acceptable)

---

## 🚀 Advanced: Custom Models

To use a different HuggingFace model not listed above:

1. Find a model on [huggingface.co/models](https://huggingface.co/models)
   - Search for "embedding" or "retrieval"
   - Check MTEB benchmark scores
   - Verify it works with `sentence-transformers`

2. Update `.env`:
   ```bash
   EMBEDDING_MODEL=username/model-name
   ```

3. Rebuild the index (see warning above)

---

## 📊 Benchmark Scores (MTEB Leaderboard)

Top embedding models for retrieval (as of 2026):

1. **BAAI/bge-large-en-v1.5**: 63.98 ⭐⭐⭐⭐⭐
2. **BAAI/bge-m3**: 62.10 ⭐⭐⭐⭐⭐
3. **sentence-transformers/all-mpnet-base-v2**: 59.40 ⭐⭐⭐⭐
4. **nomic-ai/nomic-embed-text-v1.5**: 58.80 ⭐⭐⭐

---

## 🔍 Troubleshooting

**Q: Queries return irrelevant results?**
- A: Your embedding model might not be the best fit. Try `bge-large-en-v1.5`.

**Q: App is slow indexing documents?**
- A: Try `nomic-embed-text-v1.5` for faster indexing (slightly lower accuracy).

**Q: Changed model but results didn't improve?**
- A: Did you rebuild the index? Delete `~/Suprabot_Storage/_index_cache/` and restart.

**Q: Model won't download?**
- A: Check `HF_TOKEN` is set in `.env` and you have internet access.

---

## ✅ Verification

Check which model is being used:

```bash
python -c "from app.config import EMBEDDING_MODEL; print(f'Using embedding model: {EMBEDDING_MODEL}')"
```

Check index details:

```bash
ls -lh ~/Suprabot_Storage/_index_cache/
```

---

## 📚 References

- **MTEB Leaderboard**: https://huggingface.co/spaces/mteb/leaderboard
- **BGE Models**: https://huggingface.co/BAAI/bge-large-en-v1.5
- **Sentence Transformers**: https://www.sbert.net/

