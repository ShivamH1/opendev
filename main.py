from openai.types.chat import chat_completion
from client.llm_client import LLMClient
import asyncio


async def main():
    client = LLMClient()
    messages = [{"role": "user", "content": "Hi what's up"}]
    async for event in client.chat_completion(messages=messages, stream=False):
        print(event)
    print("Done")


asyncio.run(main())
