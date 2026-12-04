"""Tiny HTTP CONNECT proxy that logs each target, to check which traffic a client sends through HTTPS_PROXY.
Usage: python3 connect_proxy.py <port> <logfile>"""
import asyncio
import socket
import sys

PORT, LOG = int(sys.argv[1]), sys.argv[2]


async def pipe(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except Exception:
        pass
    finally:
        w.close()


async def handle(r, w):
    line = (await r.readline()).decode(errors="replace").strip()
    while (await r.readline()) not in (b"\r\n", b""):
        pass
    with open(LOG, "a") as f:
        f.write(line + "\n")
    parts = line.split()
    if len(parts) < 2 or parts[0] != "CONNECT":
        w.write(b"HTTP/1.1 405 no\r\n\r\n")
        w.close()
        return
    host, port = parts[1].rsplit(":", 1)
    ur, uw = await asyncio.open_connection(host, int(port), family=socket.AF_INET)
    w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
    await w.drain()
    await asyncio.gather(pipe(r, uw), pipe(ur, w))


async def main():
    srv = await asyncio.start_server(handle, "127.0.0.1", PORT)
    async with srv:
        await srv.serve_forever()

asyncio.run(main())
