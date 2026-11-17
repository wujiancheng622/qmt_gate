import importlib
import json
from pathlib import Path

import pytest

from test_shared_mode_migration import old_db
from qmt_bridge.app.services.shared_account import SharedAccountLedger


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    return importlib.import_module("shared_mode_tool")


def test_migration_preview_never_changes_source(tool, old_db):
    path=Path(old_db.execute("PRAGMA database_list").fetchone()[2])
    before=path.read_bytes()
    tool.main(["migrate","--ledger",str(path)])
    assert path.read_bytes()==before
    tool.main(["migrate","--ledger",str(path),"--yes"])
    assert old_db.execute("PRAGMA user_version").fetchone()[0]==1
    assert list(path.parent.glob("ca_backups/*.sqlite3"))
    tool.main(["migrate","--ledger",str(path),"--yes"])


def test_unknown_history_is_not_given_a_fake_cost(tool, old_db, tmp_path):
    path=Path(old_db.execute("PRAGMA database_list").fetchone()[2])
    tool.main(["migrate","--ledger",str(path),"--yes"])
    output=tmp_path/"candidate"/"costs.json"
    before=path.read_bytes()
    tool.main(["costs","--ledger",str(path),"--strategy","v12","--out",str(output)])
    result=json.loads(output.read_text(encoding="utf-8"))
    assert result["positions"][0]["quantity"]==2000
    assert result["positions"][0]["cost_cents"] is None
    assert path.read_bytes()==before


def test_enable_preview_and_apply_keep_quantities_cash_and_old_zero_cleanup(tool, old_db, tmp_path, monkeypatch):
    path=Path(old_db.execute("PRAGMA database_list").fetchone()[2])
    tool.main(["migrate","--ledger",str(path),"--yes"])
    native=[dict(stock_code="510300.SH",volume=2000,can_use_volume=1000,account_id="test-account")]
    monkeypatch.setattr(tool,"positions",lambda port:native)
    costs=tmp_path/"costs.json"
    costs.write_text(json.dumps({"strategy_id":"v12","positions":[
        dict(security="510300.SH",quantity=2000,cost_cents=600000,source="synthetic verified baseline")
    ]}),encoding="utf-8")
    args=["enable","--ledger",str(path),"--strategy","v12","--codes","510300.SH","--costs",str(costs)]
    before=path.read_bytes()
    tool.main(args)
    assert path.read_bytes()==before
    tool.main(args+["--yes"])
    book=SharedAccountLedger(path,"test-account")
    view=book.view("v12")
    assert view["position_mode"]=="shared"
    assert [(p["security"],p["quantity"]) for p in view["positions"]]==[("510300.SH",2000)]
    assert view["accounting_cash"]=="20000"
    assert old_db.execute("SELECT owner FROM instruments WHERE security='510500.SH'").fetchone()[0]=="UNASSIGNED"
