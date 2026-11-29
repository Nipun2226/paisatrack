from __future__ import annotations

import csv
import io
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

APP_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("PAISATRACK_DB", str(APP_DIR / "data" / "paisatrack.db")))

app = FastAPI(title="PaisaTrack", version="1.0.0", description="Local-first personal finance tracker")


@contextmanager
def get_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_db() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL CHECK(kind IN ('income', 'expense')),
            amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
            category TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            happened_on TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_transactions_date ON transactions(happened_on);
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            month TEXT NOT NULL,
            category TEXT NOT NULL,
            amount_paise INTEGER NOT NULL CHECK(amount_paise >= 0),
            UNIQUE(month, category)
        );
        """)


@app.on_event("startup")
def startup() -> None:
    init_db()


def ensure_month(value: str) -> str:
    try:
        datetime.strptime(value, "%Y-%m")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Month must use YYYY-MM format") from exc
    return value


class TransactionIn(BaseModel):
    kind: Literal["income", "expense"]
    amount_paise: int = Field(gt=0, le=10**12)
    category: str = Field(min_length=1, max_length=60)
    note: str = Field(default="", max_length=240)
    happened_on: date


class BudgetIn(BaseModel):
    month: str
    category: str = Field(min_length=1, max_length=60)
    amount_paise: int = Field(ge=0, le=10**12)


def transaction_dict(row: sqlite3.Row) -> dict:
    return dict(row)


@app.get("/", response_class=HTMLResponse)
def home():
    return HTML


@app.get("/api/health")
def health():
    return {"status": "ok", "app": "PaisaTrack"}


@app.get("/api/transactions")
def list_transactions(month: str | None = None):
    with get_db() as conn:
        if month:
            ensure_month(month)
            rows = conn.execute(
                "SELECT * FROM transactions WHERE substr(happened_on,1,7)=? ORDER BY happened_on DESC,id DESC",
                (month,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM transactions ORDER BY happened_on DESC,id DESC").fetchall()
    return [transaction_dict(row) for row in rows]


@app.post("/api/transactions", status_code=201)
def create_transaction(payload: TransactionIn):
    category = payload.category.strip()
    if not category:
        raise HTTPException(status_code=422, detail="Category cannot be blank")
    with get_db() as conn:
        cur = conn.execute(
            "INSERT INTO transactions(kind,amount_paise,category,note,happened_on) VALUES(?,?,?,?,?)",
            (payload.kind, payload.amount_paise, category, payload.note.strip(), payload.happened_on.isoformat()),
        )
        row = conn.execute("SELECT * FROM transactions WHERE id=?", (cur.lastrowid,)).fetchone()
    return transaction_dict(row)


@app.delete("/api/transactions/{transaction_id}", status_code=204)
def delete_transaction(transaction_id: int):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM transactions WHERE id=?", (transaction_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Transaction not found")
    return Response(status_code=204)


@app.get("/api/summary")
def summary(month: str = Query(default_factory=lambda: date.today().strftime("%Y-%m"))):
    ensure_month(month)
    with get_db() as conn:
        sums = conn.execute("""
            SELECT
              COALESCE(SUM(CASE WHEN kind='income' THEN amount_paise ELSE 0 END),0) income,
              COALESCE(SUM(CASE WHEN kind='expense' THEN amount_paise ELSE 0 END),0) expenses,
              COUNT(*) transaction_count
            FROM transactions WHERE substr(happened_on,1,7)=?
        """, (month,)).fetchone()
    income, expenses = sums["income"], sums["expenses"]
    return {"month": month, "income_paise": income, "expenses_paise": expenses,
            "balance_paise": income - expenses, "transaction_count": sums["transaction_count"]}


@app.get("/api/budgets")
def list_budgets(month: str = Query(default_factory=lambda: date.today().strftime("%Y-%m"))):
    ensure_month(month)
    with get_db() as conn:
        rows = conn.execute("""
            SELECT b.month,b.category,b.amount_paise,
              COALESCE(SUM(t.amount_paise),0) spent_paise
            FROM budgets b LEFT JOIN transactions t
              ON t.category=b.category AND t.kind='expense' AND substr(t.happened_on,1,7)=b.month
            WHERE b.month=? GROUP BY b.id ORDER BY b.category
        """, (month,)).fetchall()
    return [dict(row) | {"remaining_paise": row["amount_paise"] - row["spent_paise"],
                         "progress": round(row["spent_paise"] / row["amount_paise"] * 100, 1)
                         if row["amount_paise"] else 0} for row in rows]


@app.put("/api/budgets")
def upsert_budget(payload: BudgetIn):
    ensure_month(payload.month)
    category = payload.category.strip()
    if not category:
        raise HTTPException(status_code=422, detail="Category cannot be blank")
    with get_db() as conn:
        conn.execute("""
            INSERT INTO budgets(month,category,amount_paise) VALUES(?,?,?)
            ON CONFLICT(month,category) DO UPDATE SET amount_paise=excluded.amount_paise
        """, (payload.month, category, payload.amount_paise))
    return {"month": payload.month, "category": category, "amount_paise": payload.amount_paise}


@app.get("/api/export.csv")
def export_csv(month: str | None = None):
    with get_db() as conn:
        if month:
            ensure_month(month)
            rows = conn.execute(
                "SELECT id,kind,amount_paise,category,note,happened_on FROM transactions WHERE substr(happened_on,1,7)=? ORDER BY happened_on DESC",
                (month,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id,kind,amount_paise,category,note,happened_on FROM transactions ORDER BY happened_on DESC"
            ).fetchall()
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(["id", "kind", "amount_paise", "category", "note", "happened_on"])
    writer.writerows([tuple(row) for row in rows])
    filename = f"paisatrack-{month or 'all'}.csv"
    return Response(stream.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PaisaTrack — Personal Finance</title>
<style>
:root{font-family:Inter,ui-sans-serif,system-ui,sans-serif;color:#17211c;background:#f4f6f2}
*{box-sizing:border-box}body{margin:0}header{background:#153b2a;color:white;padding:26px max(22px,calc((100% - 1080px)/2))}
h1{margin:0;font-size:26px}header p{margin:6px 0 0;color:#d6e6db}
main{max-width:1080px;margin:28px auto;padding:0 20px}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.card,form{background:white;border:1px solid #e2e9e2;border-radius:14px;padding:18px;box-shadow:0 3px 12px #1b35200a}
.metric small{color:#66756c}.metric strong{display:block;font-size:27px;margin-top:8px}.income{color:#167348}.expense{color:#b34c3f}
.layout{display:grid;grid-template-columns:1fr 1.5fr;gap:16px;margin-top:18px}
h2{font-size:17px;margin:0 0 15px}label{display:block;font-size:13px;color:#53645a;margin:12px 0 5px}
input,select{width:100%;padding:10px;border:1px solid #d7e0d8;border-radius:8px;font:inherit;background:white}
button,.export{border:0;border-radius:8px;padding:11px 14px;background:#216443;color:white;font-weight:650;cursor:pointer;margin-top:14px}
button:hover,.export:hover{background:#184d32}.toolbar{display:flex;gap:10px;align-items:center;justify-content:space-between;margin-bottom:12px}
.toolbar input{max-width:160px}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:11px 8px;border-bottom:1px solid #edf0ed;white-space:nowrap}th{color:#647269;font-weight:600}
.delete{background:#f6e9e7;color:#a13e34;padding:6px 9px;margin:0}.budget{margin:12px 0}.bar{height:8px;border-radius:8px;background:#e9eee9;overflow:hidden;margin-top:7px}.bar span{display:block;height:100%;background:#2b8a59}
.muted{color:#738078;font-size:13px}.empty{text-align:center;padding:28px;color:#738078}
@media(max-width:760px){.grid{grid-template-columns:1fr}.layout{grid-template-columns:1fr}header{padding:22px}.toolbar{align-items:flex-start}}
</style></head><body>
<header><h1>🌿 PaisaTrack</h1><p>Your money, clearly. Private by design.</p></header>
<main>
<div class="toolbar"><div><strong id="month-title">Monthly overview</strong><div class="muted">Track the flow, make better decisions.</div></div>
<input id="month" type="month"></div>
<section class="grid">
<div class="card metric"><small>Income</small><strong class="income" id="income">₹0</strong></div>
<div class="card metric"><small>Expenses</small><strong class="expense" id="expenses">₹0</strong></div>
<div class="card metric"><small>Net balance</small><strong id="balance">₹0</strong></div>
</section>
<div class="layout">
<form id="transaction-form"><h2>Add transaction</h2>
<label>Type</label><select id="kind"><option value="expense">Expense</option><option value="income">Income</option></select>
<label>Amount (₹)</label><input id="amount" type="number" min="0.01" step="0.01" required placeholder="e.g. 450">
<label>Category</label><input id="category" maxlength="60" required placeholder="Food, Rent, Salary…">
<label>Date</label><input id="happened_on" type="date" required>
<label>Note (optional)</label><input id="note" maxlength="240" placeholder="What was it for?">
<button type="submit">Save transaction</button><p class="muted" id="form-message"></p>
<hr style="border:0;border-top:1px solid #edf0ed;margin:18px 0">
<h2>Monthly category budget</h2><label>Category</label><input id="budget-category" placeholder="e.g. Groceries">
<label>Budget amount (₹)</label><input id="budget-amount" type="number" min="0" step="0.01" placeholder="e.g. 8000">
<button type="button" id="save-budget">Save budget</button>
<div id="budgets"></div></form>
<section class="card"><div class="toolbar"><h2>Transactions</h2><a class="export" id="export" href="#">Export CSV</a></div>
<div class="table-wrap"><table><thead><tr><th>Date</th><th>Category</th><th>Type</th><th>Amount</th><th></th></tr></thead>
<tbody id="transactions"></tbody></table><div class="empty" id="empty">No transactions for this month yet.</div></div></section>
</div></main>
<script>
const $=id=>document.getElementById(id), today=new Date();
const currentMonth=()=>today.toISOString().slice(0,7);
$('month').value=currentMonth();$('happened_on').value=today.toISOString().slice(0,10);
const money=paise=>new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR',maximumFractionDigits:2}).format(paise/100);
const month=()=>$('month').value;
async function request(url,options){const r=await fetch(url,options);if(!r.ok){let e='Request failed';try{e=(await r.json()).detail||e}catch{}throw Error(e)}return r.status===204?null:r.json()}
async function refresh(){
 const m=month();$('month-title').textContent=new Date(m+'-01T00:00:00').toLocaleDateString('en-IN',{month:'long',year:'numeric'});
 const [s,ts,bs]=await Promise.all([request('/api/summary?month='+m),request('/api/transactions?month='+m),request('/api/budgets?month='+m)]);
 $('income').textContent=money(s.income_paise);$('expenses').textContent=money(s.expenses_paise);$('balance').textContent=money(s.balance_paise);
 $('transactions').innerHTML=ts.map(t=>`<tr><td>${t.happened_on}</td><td>${escapeHtml(t.category)}</td><td>${t.kind}</td><td class="${t.kind}">${money(t.amount_paise)}</td><td><button class="delete" data-id="${t.id}">Delete</button></td></tr>`).join('');
 $('empty').style.display=ts.length?'none':'block';$('export').href='/api/export.csv?month='+m;
 $('budgets').innerHTML=bs.map(b=>`<div class="budget"><strong>${escapeHtml(b.category)}</strong><div class="muted">${money(b.spent_paise)} / ${money(b.amount_paise)} · ${b.progress}%</div><div class="bar"><span style="width:${Math.min(100,b.progress)}%"></span></div></div>`).join('')||'<p class="muted">No budgets set for this month.</p>';
}
function escapeHtml(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
$('month').addEventListener('change',refresh);
$('transaction-form').addEventListener('submit',async e=>{e.preventDefault();try{
 const amount=Math.round(Number($('amount').value)*100);if(!Number.isSafeInteger(amount)||amount<=0)throw Error('Enter a valid amount.');
 await request('/api/transactions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:$('kind').value,amount_paise:amount,category:$('category').value,note:$('note').value,happened_on:$('happened_on').value})});
 $('amount').value='';$('note').value='';$('form-message').textContent='Transaction saved.';await refresh();
 }catch(err){$('form-message').textContent=err.message}});
$('save-budget').addEventListener('click',async()=>{try{
 const amount=Math.round(Number($('budget-amount').value)*100);if(!Number.isSafeInteger(amount)||amount<0)throw Error('Enter a valid budget amount.');
 await request('/api/budgets',{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({month:month(),category:$('budget-category').value,amount_paise:amount})});
 $('budget-category').value='';$('budget-amount').value='';await refresh();
 }catch(err){alert(err.message)}});
$('transactions').addEventListener('click',async e=>{if(e.target.matches('[data-id]')){try{await request('/api/transactions/'+e.target.dataset.id,{method:'DELETE'});await refresh()}catch(err){alert(err.message)}}});
refresh().catch(err=>console.error(err));
</script></body></html>"""
