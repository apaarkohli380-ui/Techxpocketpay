"""cli.py - terminal demo.  python cli.py --demo   (add --offline to skip all LLMs)"""
import argparse
import os
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--demo", action="store_true", help="re-seed and run every scenario")
parser.add_argument("--offline", action="store_true", help="skip network LLMs (keyword analyzer only)")
parser.add_argument("--verbose", action="store_true", help="print every trace step")
args = parser.parse_args()
if args.offline:
    os.environ["PP_FORCE_OFFLINE"] = "1"

from src import agent, seed  # noqa: E402

COL = {"AI": "\033[95m", "CODE": "\033[92m", "HUMAN": "\033[93m", "end": "\033[0m"}
STATE_COL = {"CLEARED": "\033[92m", "PENDING_CONFIRMATION": "\033[93m", "ESCALATED": "\033[91m", "CANCELLED": "\033[90m"}

if not args.demo:
    parser.print_help()
    sys.exit(0)

seed.seed()
ok = 0
for s in seed.scenario_dicts():
    r = agent.run_txn(s["id"])
    if s["human_action"] and r["case"]["state"] == "PENDING_CONFIRMATION":
        r = agent.human_action(r["case"]["case_id"], s["human_action"])
    st = r["case"]["state"]
    ok += st == s["expected_state"]
    print(f"\n{s['id']} {s['title']}  ->  {STATE_COL.get(st, '')}{st}{COL['end']}  "
          f"({'PASS' if st == s['expected_state'] else 'FAIL, expected ' + s['expected_state']})")
    print(f"   why: {r['case']['decision_reason']}")
    if args.verbose:
        for e in r["log"]:
            print(f"   {COL[e['kind']]}[{e['kind']:5}]{COL['end']} {e['title']}: {e['detail'][:110]}")
print(f"\n{ok}/{len(seed.SCENARIOS)} scenarios reached the expected state.")
