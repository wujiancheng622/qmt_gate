"""Explicitly add shared-account replay columns without touching economic facts."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "src"))
from qmt_bridge.app.services.shared_account import SharedAccountLedger  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database",required=True,type=Path)
    parser.add_argument("--account",required=True)
    args = parser.parse_args()
    ledger = SharedAccountLedger(args.database,args.account)
    intents = ledger.upgrade_event_schema()
    print(json.dumps({"upgraded":True,"backfill_intents":intents}))


if __name__ == "__main__":
    main()
