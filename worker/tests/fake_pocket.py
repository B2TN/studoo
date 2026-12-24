"""Faux Pocket TTS : même protocole que pocket_server.py, sans modèle. Une phrase = 1 ms de son par lettre.

Le texte de la phrase commande la panne : « FIGE » (ne répond plus), « MEURT » (le processus s'arrête), « REFUSE » (erreur).
"""
import array
import json
import os
import sys
import time

out = sys.stdout.buffer


def reply(head, data=b""):
    out.write(json.dumps(head).encode() + b"\n" + data)
    out.flush()


reply({"rate": 24000, "env": sorted(os.environ), "pid": os.getpid()})
for line in sys.stdin.buffer:
    req = json.loads(line)
    if "FIGE" in req["text"]:
        time.sleep(60)
    if "MEURT" in req["text"]:
        os._exit(1)
    if "REFUSE" in req["text"]:
        reply({"error": "ValueError"})
        continue
    samples = array.array("f", [0.1] * (24 * len(req["text"])))
    reply({"samples": len(samples)}, samples.tobytes())
