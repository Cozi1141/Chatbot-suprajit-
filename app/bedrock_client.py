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
    """Generate an image using local Stable Diffusion or PIL rendering.

    Args:
        prompt: Detailed description of the image to generate
        seed: Random seed for reproducibility

    Returns:
        Path to saved generated image
    """
    # Try local Stable Diffusion first
    try:
        from diffusers import DiffusionPipeline
        import torch

        print("Loading Stable Diffusion model...")
        pipe = DiffusionPipeline.from_pretrained(
            "stabilityai/stable-diffusion-3-medium",
            torch_dtype=torch.float16,
            use_safetensors=True,
            device_map="auto"
        )

        print(f"Generating image: {prompt[:50]}...")
        image = pipe(
            prompt=prompt,
            height=1024,
            width=1024,
            num_inference_steps=50,
            guidance_scale=10.0,
            generator=torch.Generator().manual_seed(seed)
        ).images[0]

        # Save image
        os.makedirs(os.path.join(STORAGE_PATH, "Generated_Diagrams"), exist_ok=True)
        import time
        timestamp = int(time.time() * 1000)
        output_path = os.path.join(STORAGE_PATH, "Generated_Diagrams", f"generated_{timestamp}.png")
        image.save(output_path)

        return output_path

    except Exception as e:
        print(f"Stable Diffusion failed: {e}")
        # Fallback to PIL-based image generation
        return _generate_image_pil(prompt)


def _generate_image_pil(prompt: str) -> str:
    """Fallback: Generate a professional technical document image using PIL."""
    from PIL import Image, ImageDraw, ImageFont
    import textwrap

    try:
        # Create a professional white background
        width, height = 1024, 1024
        img = Image.new('RGB', (width, height), color=(240, 245, 250))
        draw = ImageDraw.Draw(img)

        # Try to load fonts
        try:
            title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 48)
            header_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 32)
            text_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
            small_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
        except:
            title_font = header_font = text_font = small_font = ImageFont.load_default()

        y_pos = 60

        # Parse prompt to extract title and content
        lines = prompt.split('\n')
        title = lines[0][:60] if lines else "Generated Technical Document"

        # Draw title
        draw.rectangle([(40, 30), (width-40, 100)], fill=(31, 113, 244), outline=(31, 113, 244))
        draw.text((60, 45), title, font=title_font, fill=(255, 255, 255))
        y_pos = 120

        # Draw content sections
        content_lines = prompt.split('.')
        for line in content_lines[:5]:
            line = line.strip()
            if line:
                wrapped_lines = textwrap.wrap(line, width=60)
                for wrapped_line in wrapped_lines[:2]:
                    if y_pos > height - 100:
                        break
                    draw.text((60, y_pos), "• " + wrapped_line, font=text_font, fill=(32, 33, 36))
                    y_pos += 40

        # Add decorative elements
        draw.rectangle([(40, height-80), (width-40, height-40)], outline=(200, 200, 200), width=2)
        draw.text((60, height-70), "Auto-Generated Technical Document • AWS Bedrock", font=small_font, fill=(128, 128, 128))

        # Save image
        os.makedirs(os.path.join(STORAGE_PATH, "Generated_Diagrams"), exist_ok=True)
        import time
        timestamp = int(time.time() * 1000)
        output_path = os.path.join(STORAGE_PATH, "Generated_Diagrams", f"generated_{timestamp}.png")
        img.save(output_path)

        print(f"✅ Generated image using PIL: {output_path}")
        return output_path

    except Exception as e:
        print(f"PIL generation error: {e}")
        return None
