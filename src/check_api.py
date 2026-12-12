"""
check_api.py
Quick check that the Anthropic API key in .env works.
Run: python src/check_api.py
"""

import os
from pathlib import Path

from anthropic import Anthropic
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_DIR / ".env")

if not os.getenv("ANTHROPIC_API_KEY"):
    raise SystemExit("ANTHROPIC_API_KEY is not set in .env")

client = Anthropic()  # reads ANTHROPIC_API_KEY from the environment
response = client.messages.create(
    model="claude-haiku-5-5",
    max_tokens=20,
    messages=[{"role": "user", "content": "Reply with exactly: API key works"}],
)

print(response.content[0].text)
print(f"Tokens used: input {response.usage.input_tokens}, output {response.usage.output_tokens}")