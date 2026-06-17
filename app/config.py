"""Configuration loaded from environment variables."""

import os
from dotenv import load_dotenv

load_dotenv()

BEARER_TOKEN = os.environ.get("AWS_BEARER_TOKEN_BEDROCK", "").strip()
BEDROCK_REGION = os.environ.get("BEDROCK_REGION", "us-west-2")

# Claude Sonnet 4.6 - main reasoning, diagrams, chat
MAIN_MODEL_ID = os.environ.get("MAIN_MODEL_ID", "anthropic.claude-sonnet-4-6")

# Claude Haiku 4.5 - fast/cheap vision for bulk page indexing
VISION_MODEL_ID = os.environ.get("VISION_MODEL_ID", "anthropic.claude-haiku-4-5")

def bedrock_url(model_id):
    return f"https://bedrock-runtime.{BEDROCK_REGION}.amazonaws.com/model/{model_id}/converse"

STORAGE_PATH = os.path.expanduser(os.environ.get("STORAGE_PATH", "~/Suprabot_Storage"))
SECRET_KEY = os.environ.get("SECRET_KEY", "change-me")

DEPARTMENTS = ["AI", "Electronics", "Mechanical", "General"]
