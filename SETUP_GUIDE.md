# SUPRABOT Setup Guide - HF Token & Model Caching

## ✅ What Was Configured

Your project now has secure token and model caching set up:

### 1. **`.env` File** (Updated)
- Added `HF_TOKEN` - Your Hugging Face token for faster downloads
- Added `HF_HOME` - Local cache directory for models (~/.cache/huggingface)
- These are loaded automatically when the app starts

### 2. **`app/config.py`** (Updated)
- Now loads HF_TOKEN and HF_HOME from `.env`
- Sets environment variables so all libraries respect the cache location

### 3. **`.env.example`** (Updated)
- Template for new developers - shows what env vars are needed
- Keep this committed to git, `.env` is in `.gitignore`

### 4. **`.gitignore`** (Already Protected)
- `.env` is already ignored - your token won't accidentally be committed

---

## 🚀 How It Works Now

When you run the app:

```bash
python run.py
```

The flow is:
1. `app/config.py` loads `.env` via `load_dotenv()`
2. HF_TOKEN is set in environment
3. HF_HOME is set to ~/.cache/huggingface
4. **First run**: Models download to cache (with higher rate limits thanks to token)
5. **Second+ runs**: Models load from cache (instant, no re-downloading)

---

## ✨ Benefits

- ✅ **Models cached locally** - Never re-download the same model
- ✅ **Secure token storage** - Token is in `.env` (ignored by git)
- ✅ **Higher rate limits** - HF_TOKEN enables faster, more reliable downloads
- ✅ **Persistent embeddings** - FAISS index is cached in `Storage/` folder
- ✅ **Team-safe** - `.env.example` shows other devs what env vars to set

---

## 📝 For Other Team Members

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```

2. Get their own HF token from https://huggingface.co/settings/tokens

3. Replace `your_huggingface_token_here` with their actual token in `.env`

4. Run normally - models will cache automatically!

---

## 🔒 Security Checklist

- ✅ HF_TOKEN is in `.env` (not in code)
- ✅ `.env` is in `.gitignore` (won't be committed)
- ✅ Token is read from environment (not hardcoded anywhere)
- ✅ Cache directory is local (~/.cache) - not in repo

---

## 📊 Cache Locations

Model embeddings cache:
```
~/.cache/huggingface/hub/
  └── models--nomic-ai--nomic-embed-text-v1.5/
      └── snapshots/...
```

FAISS index cache:
```
~/Suprabot_Storage/
  └── _index_cache/
      └── faiss_index.faiss
```

---

## ⚡ Performance

- **First run**: ~30-60 seconds (downloading + indexing)
- **Subsequent runs**: 2-5 seconds (from cache)

If you see "Incremental update" messages, that's the smart caching working!

---

## 🆘 Troubleshooting

**Q: "No HF token found" warning?**
- A: You skipped setting HF_TOKEN in `.env`. Add it and restart.

**Q: Models re-downloading each time?**
- A: Check `HF_HOME` is set correctly: `echo $HF_HOME`
- Or clear the cache and re-download: `rm -rf ~/.cache/huggingface`

**Q: Still slow on second run?**
- A: FAISS index caching is separate. Ensure `Storage/` folder exists and is writable.

---

## ✅ Verification

To verify everything is working:

```bash
# Check env vars are loaded
python -c "from app.config import HF_TOKEN, HF_HOME; print(f'HF_TOKEN: {HF_TOKEN[:10]}...\\nHF_HOME: {HF_HOME}')"

# Check cache is populated (after first run)
ls ~/.cache/huggingface/hub/

# Check FAISS cache exists (after first run)
ls ~/Suprabot_Storage/_index_cache/
```

---

## 📚 Next Steps

1. Run the app: `python run.py`
2. Models will download and cache
3. Index will cache (check "Incremental update" messages)
4. Future runs will be instant! ⚡

