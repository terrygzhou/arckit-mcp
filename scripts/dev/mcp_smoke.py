#!/usr/bin/env python3
"""Staging smoke check for the arckit-mcp stdio server.

Spawns the server, performs the MCP ``initialize`` handshake, lists tools
(health check), and — unless ``--health-only`` — calls
``arckit.check_gates`` for a read-only gate status. Exits 0 only if every
step succeeds and the smoke call returns a ``gate_blocked`` boolean.

Usage:
    python scripts/dev/mcp_smoke.py [--health-only] [--timeout SECONDS]
    python scripts/dev/mcp_smoke.py --bin arckit-mcp   # default
    python scripts/dev/mcp_smoke.py --module           # python -m arckit_mcp
"""
import argparse
import json
import select
import subprocess
import sys


def _read_response(proc, wanted_id, timeout):
    while True:
        ready, _, _ = select.select([proc.stdout], [], [], timeout)
        if not ready:
            raise TimeoutError(f"no response to id={wanted_id} within {timeout}s")
        line = proc.stdout.readline()
        if not line:
            raise EOFError(f"server exited before responding to id={wanted_id}")
        msg = json.loads(line)
        if msg.get("id") == wanted_id:
            return msg


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--health-only", action="store_true",
                    help="initialize + tools/list only; skip the tools/call")
    ap.add_argument("--bin", default="arckit-mcp", help="server binary (default: arckit-mcp)")
    ap.add_argument("--module", action="store_true",
                    help="run as `python -m arckit_mcp` instead of a binary")
    ap.add_argument("--timeout", type=float, default=15.0)
    args = ap.parse_args()

    cmd = [sys.executable, "-m", "arckit_mcp"] if args.module else [args.bin]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                         "clientInfo": {"name": "mcp-smoke", "version": "1"}}})
        init = _read_response(proc, 1, args.timeout)
        if "error" in init:
            raise RuntimeError(f"initialize failed: {init['error']}")
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listing = _read_response(proc, 2, args.timeout)
        if "error" in listing:
            raise RuntimeError(f"tools/list failed: {listing['error']}")
        tools = listing["result"]["tools"]
        names = [t["name"] for t in tools]
        if "arckit.check_gates" not in names:
            raise RuntimeError("arckit.check_gates not in tools/list")

        summary = {"server": init["result"].get("serverInfo", {}),
                   "tool_count": len(tools)}

        if not args.health_only:
            send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                  "params": {"name": "arckit.check_gates",
                             "arguments": {"command": "requirements",
                                           "project_id": "001"}}})
            call = _read_response(proc, 3, args.timeout)
            if "error" in call:
                raise RuntimeError(f"tools/call failed: {call['error']}")
            result = call["result"]
            text = (result.get("content") or [{}])[0].get("text", "")
            payload = json.loads(text) if text else {}
            if not isinstance(payload.get("gate_blocked"), bool):
                raise RuntimeError(f"unexpected check_gates payload: {payload!r}")
            summary["smoke"] = {"tool": "arckit.check_gates",
                                "gate_blocked": payload["gate_blocked"],
                                "gates": len(payload.get("gates", []))}
        print(json.dumps(summary, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001 - smoke script: any failure is a failure
        print(f"mcp_smoke: {exc}", file=sys.stderr)
        return 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    sys.exit(main())
