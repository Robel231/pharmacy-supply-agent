#!/usr/bin/env bash
# Prepare the database, then run every backend process; if one exits, the container
# exits and the platform restarts it.
set -euo pipefail

python -m app.dbsetup --skip-test-db
alembic upgrade head

# Seed only an empty database, so a redeploy keeps the demo's state.
if [ "$(python - <<'PY'
from sqlalchemy import create_engine, text
from app.config import get_settings
with create_engine(get_settings().migration_database_url).connect() as c:
    print(c.execute(text("select count(*) from tenants")).scalar())
PY
)" = "0" ]; then
  python -m app.seed --seed "${SEED:-42}"
  python -m app.demo.recall_prep
fi

uvicorn app.main:app --host 0.0.0.0 --port 8077 --proxy-headers --forwarded-allow-ips='*' &
python -m app.worker --schedule &
python -m app.worker &  # a second one, so supplier replies do not wait behind a running plan
python -m app.simulator --interval 10 --delay 20 &
if [ -n "${TELEGRAM_BOT_TOKEN:-}" ]; then
  python -m app.telegram &
fi

wait -n
exit 1
