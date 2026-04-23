import openai
import os
from dotenv import load_dotenv
import sys
# sys.stdout.reconfigure(encoding='utf-8')
load_dotenv()

api_key = os.environ.get("OPENAI_API_KEY", "").strip()
if not api_key:
    api_key = input("Enter your OpenAI API key: ").strip()

try:
    client = openai.OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": "Say hello in 5 words."}],
        max_tokens=20,
    )
    print(" API key is valid!")
    print("Response:", response.choices[0].message.content)
except openai.AuthenticationError:
    print(" Invalid API key.")
except openai.RateLimitError:
    print(" API key is valid but quota is exceeded.")
except openai.PermissionDeniedError:
    print("  API key is valid but lacks permissions.")
except Exception as e:
    print(f" Unexpected error: {e}")