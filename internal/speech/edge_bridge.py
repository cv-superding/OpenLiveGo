import asyncio
import base64
import json
import sys

import edge_tts

async def main():
    request = json.load(sys.stdin)
    voice = request["voice"]
    rate = request["rate"]
    proxy = request.get("proxy") or None
    communicate = edge_tts.Communicate(request["text"], voice, rate=rate, proxy=proxy)
    out = bytearray()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            data = chunk["data"]
            if len(out) + len(data) > 4_000_000:
                sys.exit(65)  # Signal the audio limit to edgeOutput without writing stdout.
            out.extend(data)
    sys.stdout.buffer.write(bytes(out))

asyncio.run(main())
