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
    """Generate a real image using Stable Diffusion XL (like DALL-E/ChatGPT).

    Args:
        prompt: Detailed description of the image to generate
        seed: Random seed for reproducibility

    Returns:
        Path to saved generated image
    """
    try:
        from diffusers import StableDiffusionXLPipeline
        import torch

        print(f"\n🎨 Generating image from prompt...")
        print(f"📝 Prompt: {prompt[:100]}...")

        # Load Stable Diffusion XL (best quality)
        print("Loading Stable Diffusion XL model (this may take a moment on first run)...")

        device = "cuda" if torch.cuda.is_available() else "cpu"
        print(f"Using device: {device}")

        pipe = StableDiffusionXLPipeline.from_pretrained(
            "stabilityai/stable-diffusion-xl-base-1.0",
            torch_dtype=torch.float32 if device == "cpu" else torch.float16,
            use_safetensors=True,
        )

        if device == "cuda":
            pipe = pipe.to("cuda")
        else:
            # Enable CPU optimization
            pipe.enable_attention_slicing()

        print("✨ Running inference (30-50 steps)...")

        # Generate image
        image = pipe(
            prompt=prompt,
            height=768,
            width=768,
            num_inference_steps=30,
            guidance_scale=7.5,
            generator=torch.Generator(device=device).manual_seed(seed)
        ).images[0]

        # Save image
        os.makedirs(os.path.join(STORAGE_PATH, "Generated_Diagrams"), exist_ok=True)
        import time
        timestamp = int(time.time() * 1000)
        output_path = os.path.join(STORAGE_PATH, "Generated_Diagrams", f"generated_{timestamp}.png")
        image.save(output_path)

        print(f"✅ Image generated successfully!")
        print(f"📁 Saved to: {output_path}")
        return output_path

    except RuntimeError as e:
        if "CUDA" in str(e) or "GPU" in str(e):
            print(f"⚠️  GPU error, trying CPU mode...")
            return _generate_image_cpu(prompt, seed)
        else:
            print(f"❌ Generation error: {e}")
            return None
    except Exception as e:
        print(f"❌ Stable Diffusion error: {e}")
        print("Trying CPU-based generation...")
        return _generate_image_cpu(prompt, seed)


def _generate_image_cpu(prompt: str, seed: int = 0) -> str:
    """Generate image on CPU using Stable Diffusion."""
    try:
        from diffusers import StableDiffusionPipeline
        import torch

        print("Loading Stable Diffusion (base model for CPU)...")
        pipe = StableDiffusionPipeline.from_pretrained(
            "runwayml/stable-diffusion-v1-5",
            torch_dtype=torch.float32,
            safety_checker=None,  # Disable for faster generation on CPU
            requires_safety_checker=False,
        )

        pipe.enable_attention_slicing()  # CPU optimization

        print(f"🎨 Generating image (CPU mode, ~2-3 minutes)...")

        image = pipe(
            prompt=prompt,
            height=512,
            width=512,
            num_inference_steps=20,  # Fewer steps for CPU
            guidance_scale=7.5,
            generator=torch.Generator().manual_seed(seed)
        ).images[0]

        # Save image
        os.makedirs(os.path.join(STORAGE_PATH, "Generated_Diagrams"), exist_ok=True)
        import time
        timestamp = int(time.time() * 1000)
        output_path = os.path.join(STORAGE_PATH, "Generated_Diagrams", f"generated_{timestamp}.png")
        image.save(output_path)

        print(f"✅ Image generated successfully on CPU!")
        print(f"📁 Saved to: {output_path}")
        return output_path

    except Exception as e:
        print(f"❌ CPU generation failed: {e}")
        return None


