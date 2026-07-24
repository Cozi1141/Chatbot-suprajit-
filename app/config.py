"""Configuration loaded from environment variables."""

import os
from dotenv import load_dotenv

load_dotenv()

# Hugging Face configuration
HF_TOKEN = os.environ.get("HF_TOKEN", "")
HF_HOME = os.path.expanduser(os.environ.get("HF_HOME", "~/.cache/huggingface"))
if HF_TOKEN:
    os.environ["HF_TOKEN"] = HF_TOKEN
os.environ["HF_HOME"] = HF_HOME

BEARER_TOKEN = os.environ.get("AWS_BEARER_TOKEN_BEDROCK", "").strip()
BEDROCK_REGION = os.environ.get("BEDROCK_REGION", "us-west-2")

# Claude Sonnet 4.6 - main reasoning, diagrams, chat
MAIN_MODEL_ID = os.environ.get("MAIN_MODEL_ID", "us.anthropic.claude-sonnet-4-6-v1:0")

# Claude Haiku 4.5 - fast/cheap vision for bulk page indexing
VISION_MODEL_ID = os.environ.get("VISION_MODEL_ID", "us.anthropic.claude-haiku-4-5-v1:0")

def bedrock_url(model_id):
    from urllib.parse import quote
    return f"https://bedrock-runtime.{BEDROCK_REGION}.amazonaws.com/model/{quote(model_id, safe='')}/converse"

# Embedding model for FAISS vector index
# Options:
#   "BAAI/bge-large-en-v1.5" - Best for English RAG (1024 dims, SOTA)
#   "BAAI/bge-m3" - Best for multilingual (best for mixed language docs)
#   "sentence-transformers/all-mpnet-base-v2" - Good balance (768 dims)
#   "nomic-ai/nomic-embed-text-v1.5" - Fast & compact (768 dims)
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "BAAI/bge-large-en-v1.5")

STORAGE_PATH = os.path.expanduser(os.environ.get("STORAGE_PATH", "~/Suprabot_Storage"))
SECRET_KEY = os.environ.get("SECRET_KEY", "change-me")

# Legacy - kept for migration but no longer used for categorization
DEPARTMENTS = ["AI", "Electronics", "Mechanical", "General"]

# All documents go into a single flat "Documents" folder
DOCUMENTS_DIR = "Documents"
