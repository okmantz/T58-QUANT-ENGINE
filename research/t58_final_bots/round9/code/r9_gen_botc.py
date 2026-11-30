"""Round 9: trade books for the BOT_C intraday legs not in the factory, from the repo's own strategy files (GitHub main d0ca80f)."""
import sys, time, json
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import r6, book
SRC = "/home/claude/r9repo/strategies/python/"
J = [("LSR_NQ", "LiquiditySweepReclaim_NQ_5m_v1", "NQ"), ("IRA_ES", "IndRuleA_NQ_30m_v1", "ES"),
     ("ORBC15_ES", "ORBCompression_ESNQ_15m_v1", "ES"), ("ORBC15_NQ", "ORBCompression_ESNQ_15m_v1", "NQ"),
     ("IR_NQ_r9", "IndRule_NQ_15m_v1", "NQ")]
for key, stem, inst in J[int(sys.argv[1]):int(sys.argv[2])]:
    t = time.time()
    rows = book.gen(stem, inst, src=SRC + stem + ".py", tag=stem + "_r9repo")
    b = book.points(rows, inst, name=key)
    print(json.dumps({"key": key, "raw": len(rows), "book": len(b["day"]) if b else 0, "secs": time.time() - t}), flush=True)
