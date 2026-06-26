"""AWS Bedrock API client - Claude Sonnet for reasoning, Claude Haiku for vision, Stable Diffusion for image generation."""

import json
import base64
import asyncio
import httpx
import os

from app.config import BEARER_TOKEN, MAIN_MODEL_ID, VISION_MODEL_ID, bedrock_url, STORAGE_PATH


async def _call_model(
    model_id: str,
    messages: list[dict],
    system_prompt: str | None = None,
    max_tokens: int = 1024,
    temperature: float = 0.3,
) -> str:
    """Generic Bedrock converse call."""
    if not BEARER_TOKEN:
        raise RuntimeError("AWS_BEARER_TOKEN_BEDROCK is not set in .env")

    normalized = []
    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if isinstance(content, list):
            normalized.append({"role": role, "content": content})
        else:
            normalized.append({"role": role, "content": [{"text": str(content)}]})

    body = {
        "messages": normalized,
        "inferenceConfig": {
            "maxTokens": max_tokens,
            "temperature": temperature,
        },
    }
    if system_prompt:
        body["system"] = [{"text": system_prompt}]

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {BEARER_TOKEN}",
    }

    url = bedrock_url(model_id)
    max_retries = 3

    for attempt in range(max_retries):
        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                response = await client.post(url, headers=headers, content=json.dumps(body).encode())
                response.raise_for_status()
                data = response.json()
                return (
                    data.get("output", {})
                    .get("message", {})
                    .get("content", [{}])[0]
                    .get("text", "")
                )
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status in (429, 500, 502, 503) and attempt < max_retries - 1:
                await asyncio.sleep((attempt + 1) * 2)
                continue
            raise RuntimeError(f"Bedrock error {status} ({model_id}): {e.response.text}")
        except (httpx.ConnectTimeout, httpx.ReadTimeout):
            if attempt < max_retries - 1:
                await asyncio.sleep((attempt + 1) * 2)
                continue
            raise RuntimeError(f"Bedrock timeout ({model_id}) after {max_retries} attempts")


# --- Main Model (Claude Sonnet 4.6) ---

async def call_main(messages, system_prompt=None, max_tokens=1024, temperature=0.3):
    """Call Claude Sonnet for reasoning, chat, and diagram generation."""
    return await _call_model(MAIN_MODEL_ID, messages, system_prompt, max_tokens, temperature)


def call_main_sync(messages, system_prompt=None, max_tokens=1024, temperature=0.3):
    """Synchronous wrapper."""
    return asyncio.run(call_main(messages, system_prompt, max_tokens, temperature))


# --- Vision Model (Claude Haiku 4.5) ---

async def call_vision(image_bytes: bytes, prompt: str, max_tokens: int = 400):
    """Call Claude Haiku with an image for fast, cheap vision analysis."""
    image_b64 = base64.b64encode(image_bytes).decode("utf-8")

    messages = [{
        "role": "user",
        "content": [
            {"text": prompt},
            {"image": {"format": "png", "source": {"bytes": image_b64}}},
        ],
    }]

    return await _call_model(VISION_MODEL_ID, messages, max_tokens=max_tokens, temperature=0.1)


def call_vision_sync(image_bytes: bytes, prompt: str, max_tokens: int = 400):
    """Synchronous wrapper for vision."""
    return asyncio.run(call_vision(image_bytes, prompt, max_tokens))


def generate_image(prompt: str, seed: int = 0) -> str:
    """Generate an image using AWS Bedrock (Stable Diffusion or Titan Image Generator).

    Args:
        prompt: Detailed description of the image to generate
        seed: Random seed for reproducibility

    Returns:
        Path to saved generated image
    """
    if not BEARER_TOKEN:
        raise RuntimeError("AWS_BEARER_TOKEN_BEDROCK is not set in .env")

    print(f"\n🎨 Generating image via AWS Bedrock...")
    print(f"📝 Prompt: {prompt[:80]}...")

    # Use Stable Diffusion 3 on Bedrock (best quality)
    model_id = "stability.stable-diffusion-3-large-v1:0"

    from urllib.parse import quote
    url = f"https://bedrock-runtime.us-west-2.amazonaws.com/model/{quote(model_id, safe='')}/invoke"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {BEARER_TOKEN}",
    }

    # Prepare request body for Bedrock
    body = {
        "prompt": prompt,
        "cfg_scale": 7.5,
        "seed": seed,
        "steps": 50,
        "width": 1024,
        "height": 1024,
    }

    try:
        print("⏳ Calling AWS Bedrock for image generation...")
        response = httpx.post(url, json=body, headers=headers, timeout=180)

        if response.status_code != 200:
            print(f"❌ Bedrock error: {response.status_code}")
            print(f"Response: {response.text[:200]}")
            return None

        result = response.json()

        # Extract base64 image from response
        if "images" in result and len(result["images"]) > 0:
            image_base64 = result["images"][0]

            # Decode base64 to bytes
            image_bytes = base64.b64decode(image_base64)

            # Save image
            os.makedirs(os.path.join(STORAGE_PATH, "Generated_Diagrams"), exist_ok=True)
            import time
            timestamp = int(time.time() * 1000)
            output_path = os.path.join(STORAGE_PATH, "Generated_Diagrams", f"generated_{timestamp}.png")

            with open(output_path, "wb") as f:
                f.write(image_bytes)

            print(f"✅ Image generated successfully via Bedrock!")
            print(f"📁 Saved to: {output_path}")
            return output_path
        else:
            print(f"❌ No image in response: {result}")
            return None

    except Exception as e:
        print(f"❌ Bedrock image generation error: {e}")
        return None


