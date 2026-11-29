# PaisaTrack

A privacy-first personal finance tracker that runs locally. Track income and expenses, set monthly category budgets, review cash flow, and export transactions to CSV. Built with FastAPI and SQLite.

## Features

- Record income and expenses in INR
- Categorize transactions and filter by month
- Monthly income, expense, and net-balance summary
- Category budgets with spending progress
- Download transactions as CSV
- Responsive browser interface and JSON API
- Local SQLite database; no account or cloud service required

## Quick start

Requires Python 3.10+.

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000.

The database is created automatically at `data/paisatrack.db`. Set `PAISATRACK_DB` to choose another path.

## API

- `GET /api/summary?month=YYYY-MM`
- `GET /api/transactions?month=YYYY-MM`
- `POST /api/transactions`
- `DELETE /api/transactions/{transaction_id}`
- `GET /api/budgets?month=YYYY-MM`
- `PUT /api/budgets`
- `GET /api/export.csv?month=YYYY-MM`

Amounts are represented as integer paise in storage and API input/output to avoid floating-point currency errors.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```

## Privacy

PaisaTrack stores data locally in SQLite. Do not expose the server to an untrusted network without adding authentication and transport security. Back up the database file to preserve your data.

## License

MIT. See [LICENSE](LICENSE).
