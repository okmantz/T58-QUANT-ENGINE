"""Print a compact table from a results jsonl (round 9)."""
import sys, json, re
sys.path.insert(0, "/mnt/project-files/t58-final-bots/code")
import r9_jobs as J
def name_of(p): m = re.search(r"/([^/]+)\.npz", p); return m.group(1)
def table(path, obj="A", keyf=None, top=None, filt=None):
    rows = [r for r in J.read(path) if "error" not in r and obj in r]
    if filt: rows = [r for r in rows if filt(r)]
    out = []
    for r in rows:
        s = r["summary"][obj]; nf = len(r[obj]["fails"])
        out.append((name_of(r["job"]["path"]), nf, s, r[obj]["fails"], r[obj]["insufficient"]))
    if keyf: out.sort(key=keyf)
    return out[:top] if top else out
if __name__ == "__main__":
    path, obj = sys.argv[1], sys.argv[2]
    f = {"A": lambda x: (x[1], x[2]["T_f"] or 1e9), "B": lambda x: (x[1], -(x[2]["enp_h"] or 0)), "C": lambda x: (x[1], -(x[2]["oos_calmar"] or -9))}[obj]
    for n, nf, s, fl, ins in table(path, obj, f, int(sys.argv[3]) if len(sys.argv) > 3 else None):
        if obj == "A": print(f"{n:22s} nf={nf} T_f={s['T_f'] or 0:7.1f} pp={s['p_pass']:.3f} med={s['median_days_to_pass']} roes={s['roes']:.2f} vf={s['v_f']:.0f} act={s['active_rate']:.2f} oos={s['oos_ratio']}", [x.split()[0] for x in fl])
        if obj == "B": print(f"{n:22s} nf={nf} ENP={s['enp_h']:7.1f} pfp={s['p_fp']:.3f} S90={s['S90']:.3f} med1={s['median_days_to_first_payout']} ruin={s['ruin_closed_form']:.3f} pf={s['pf_net']:.2f} oosENP={s['oos_enp_h']}", [x.split()[0] for x in fl])
        if obj == "C": print(f"{n:22s} nf={nf} cal={s['oos_calmar']:.2f} dsr={s['dsr']:.3f} mdd95={s['mdd95_frac']:.3f} net={s['net_profit']:.0f} pf={s['pf_net']:.2f} pf2={s['pf_net_2x']:.2f} p1y={s['p_profit_1y']:.3f}", [x.split()[0] for x in fl])
