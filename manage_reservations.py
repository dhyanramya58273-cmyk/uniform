import argparse
import sys

from app import create_app
from services.reconciliation_service import get_legacy_approved_requests_report, run_reconciliation_checks
from services.reservation_service import expire_due_reservations


def main():
    parser = argparse.ArgumentParser(description="UniTrack 2.0 Reservation Expiration & Inventory Reconciliation CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    exp = sub.add_parser("expire", help="Expire due stock reservations")
    exp.add_argument("--dry-run", action="store_true", help="Preview due reservations without modifying records")
    exp.add_argument("--batch-size", type=int, default=50, help="Batch size per run")

    sub.add_parser("reconcile", help="Run read-only inventory & reservation reconciliation checks")
    sub.add_parser("legacy-report", help="Report pre-Phase-5 Approved requests without stock reservations")

    args = parser.parse_args()
    app = create_app()
    with app.app_context():
        if args.command == "expire":
            res = expire_due_reservations(batch_size=args.batch_size, dry_run=args.dry_run)
            if args.dry_run:
                print(f"[DRY-RUN] Due reservations: {res['due_count']}")
                for item in res["items"]:
                    print(" ", item)
            else:
                print(f"Expired {res['expired_count']} reservation(s): {res['expired_ids']}")
            return 0

        if args.command == "reconcile":
            rep = run_reconciliation_checks()
            print(f"Reconciliation healthy={rep['healthy']}, discrepancies={rep['discrepancy_count']}")
            for d in rep["discrepancies"]:
                print(f"  [{d['check']}] {d['entity']}: {d['detail']}")
            return 0 if rep["healthy"] else 1

        if args.command == "legacy-report":
            items = get_legacy_approved_requests_report()
            print(f"Legacy Approved requests without reservation: {len(items)}")
            for it in items:
                print(" ", it)
            return 0


if __name__ == "__main__":
    sys.exit(main())
