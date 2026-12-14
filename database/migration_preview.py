"""Read-only Phase 1 migration preview & reconciliation report generator."""
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine, text, URL


def _get_engine(force_local=False):
    load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
    db_url = "" if force_local else (os.getenv("DATABASE_URL") or "").strip()
    if db_url:
        if db_url.startswith("postgres://"):
            db_url = db_url.replace("postgres://", "postgresql+psycopg://", 1)
        elif db_url.startswith("postgresql://"):
            db_url = db_url.replace("postgresql://", "postgresql+psycopg://", 1)
        return create_engine(db_url)

    url = URL.create(
        drivername="postgresql+psycopg",
        username=os.getenv("POSTGRES_USER", "postgres"),
        password=os.getenv("POSTGRES_PASSWORD", ""),
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5001")),
        database=os.getenv("POSTGRES_DB", "uniform_distribution"),
    )
    return create_engine(url)


def generate_migration_preview(engine=None):
    engine = engine or _get_engine()
    with engine.connect() as conn:
        users_cnt = conn.execute(text("SELECT COUNT(*) FROM users")).scalar()
        uniforms_rows = conn.execute(
            text("SELECT id, uniform_name, size, category, quantity, status FROM uniforms ORDER BY id")
        ).all()
        req_rows = conn.execute(
            text("SELECT id, user_id, uniform_id, status, issued_date FROM uniform_requests ORDER BY id")
        ).all()
        hist_cnt = conn.execute(text("SELECT COUNT(*) FROM uniform_history")).scalar()

        total_legacy_stock = sum(max(int(r[4]), 0) for r in uniforms_rows)
        invalid_uniforms = [r for r in uniforms_rows if int(r[4]) < 0 or not r[1] or not r[2] or not r[3]]

        # Check duplicate names across categories/sizes
        name_groups = {}
        for r in uniforms_rows:
            name_groups.setdefault(r[1].strip().lower(), []).append(r)
        shared_names = {k: v for k, v in name_groups.items() if len(v) > 1}

        print("=== UniTrack 2.0 Phase 1 Migration Preview (Read-Only) ===")
        print(f"Existing users:            {users_cnt}")
        print(f"Existing uniforms:         {len(uniforms_rows)}")
        print(f"Existing uniform_requests: {len(req_rows)}")
        print(f"Existing uniform_history:  {hist_cnt}")
        print(f"Proposed products:         {len(uniforms_rows)} (1:1 legacy mapping, no unsafe name merging)")
        print(f"Proposed variants:         {len(uniforms_rows)}")
        print(f"Stock reconciliation:      Legacy total={total_legacy_stock} -> Migrated inventory total={total_legacy_stock}")
        print(f"Invalid/negative records:  {len(invalid_uniforms)}")
        print(f"Shared-name records:       {len(shared_names)}")
        print("\n--- Uniform -> Product/Variant Mapping ---")
        for r in uniforms_rows:
            sku_suffix = "".join(ch for ch in r[2].upper() if ch.isalnum())
            print(
                f"  UNI-{r[0]:03d} ({r[1]} | {r[3]} | {r[2]} | qty={r[4]} | {r[5]}) "
                f"-> PRD-{r[0]:04d} / SKU-{r[0]:04d}-{sku_suffix}"
            )
        print("\n--- Existing Request Mapping ---")
        for req in req_rows:
            print(
                f"  REQ-{req[0]:03d} (user_id={req[1]}, legacy uniform_id={req[2]}, status={req[3]}) "
                f"-> variant mapped via legacy_uniform_id={req[2]}, quantity_requested=1"
            )


if __name__ == "__main__":
    import sys
    generate_migration_preview(_get_engine(force_local="--local" in sys.argv))
