"""Counting TCP proxy: forwards to the S3 endpoint verbatim and tallies both directions.

Verbatim matters — SigV4 signs the Host header, so anything that rewrites it makes the
server recompute a different signature. Path-style addressing means the URL host is the
endpoint itself, so a raw byte forward is enough.
"""
import asyncio, os, sys
from urllib.parse import urlparse

_UP = urlparse(os.environ["S3HV_ENDPOINT"])      # e.g. http://<s3-host>; same variable as chromapi/config.py
UP_HOST, UP_PORT = _UP.hostname, _UP.port or (443 if _UP.scheme == "https" else 80)
counters = {"req": 0, "down": 0, "up": 0}


async def pump(reader, writer, key):
    try:
        while chunk := await reader.read(65536):
            counters[key] += len(chunk)
            writer.write(chunk)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle(cr, cw):
    counters["req"] += 1
    try:
        sr, sw = await asyncio.open_connection(UP_HOST, UP_PORT)
    except Exception:
        cw.close(); return
    await asyncio.gather(pump(cr, sw, "up"), pump(sr, cw, "down"))


async def control(reader, writer):
    """`reset` zeroes the counters, `read` returns them — one line each."""
    line = (await reader.readline()).decode().strip()
    if line == "reset":
        counters.update(req=0, down=0, up=0)
    writer.write(("%d %d %d\n" % (counters["req"], counters["down"], counters["up"])).encode())
    await writer.drain()
    writer.close()


async def main():
    data_port, ctl_port = int(sys.argv[1]), int(sys.argv[2])
    s1 = await asyncio.start_server(handle, "127.0.0.1", data_port)
    s2 = await asyncio.start_server(control, "127.0.0.1", ctl_port)
    print("proxy up: data=%d control=%d" % (data_port, ctl_port), flush=True)
    async with s1, s2:
        await asyncio.gather(s1.serve_forever(), s2.serve_forever())


asyncio.run(main())
