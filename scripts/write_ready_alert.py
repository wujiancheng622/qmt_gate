"""Alert by email when a trading gateway silently stops accepting orders (run every 2 minutes by Task Scheduler).

python write_ready_alert.py            # one check; mails once per incident and once on recovery
python write_ready_alert.py --test     # send a test mail now

A gateway is "not writable" when /health is unreachable, connected=false or write_ready=false, or when its shared
ledger is blocked. A core disarms writes after any failed financial call and only re-arms on reconnect (midnight or
a QMT restart), so without this check Policy's orders are refused for the rest of the day with nobody noticing.
Checked only on weekdays 09:25-11:31 and 12:58-15:10 (past the close, so a lock-out near 15:00 still mails); an incident must last 3 minutes before it mails.
During continuous trading it also mails when the terminal's whole-market snapshot goes stale (2026-11-09: the real
terminal's SH/SZ whole push stopped for ~20 minutes while its charts kept ticking; peer-price orders were refused).
The same run also mails new dividend/bonus-share events that need a look (receivables awaiting approval, manual cases).
The SMTP settings are read at run time from Policy's .env (SMTP_SENDER / SMTP_PASSWORD / SMTP_RECEIVER) and are
never printed or logged.
"""
import argparse
import json
import smtplib
import sqlite3
import time
import urllib.request
from datetime import datetime
from decimal import Decimal
from email.header import Header
from email.mime.text import MIMEText
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "runtime" / "alert" / "write_ready_state.json"
LOG = ROOT / "runtime" / "alert" / "write_ready_alert.log"
POLICY_ENV = Path("D:/src/policy/.env")
GATEWAYS = {
    "8001": ("模拟盘 8001", ROOT / "data" / "shared_account.sqlite3"),
    "8003": ("实盘 8003", ROOT / "data" / "real_rw" / "shared_account.sqlite3"),
}
PERSIST_SECONDS = 180
QUOTE_PROBE = "510300.SH"          # trades every few seconds all session
STALE_QUOTE_SECONDS = 120          # the age at which the gateway refuses peer-price orders


def log(message: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}\n")


def send_mail(subject: str, body: str) -> None:
    env = dotenv_values(POLICY_ENV)
    sender, password, receiver = env.get("SMTP_SENDER"), env.get("SMTP_PASSWORD"), env.get("SMTP_RECEIVER")
    if not (sender and password and receiver):
        raise RuntimeError("SMTP settings missing in Policy .env")
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"], msg["To"] = sender, receiver
    with smtplib.SMTP_SSL(env.get("SMTP_SERVER") or "smtp.qq.com", int(env.get("SMTP_PORT") or 465), timeout=15) as s:
        s.login(sender, password)
        s.sendmail(sender, [receiver], msg.as_string())


def in_watch_window(now: datetime) -> bool:
    hm = now.hour * 100 + now.minute
    return now.weekday() < 5 and (925 <= hm <= 1131 or 1258 <= hm <= 1510)


def in_continuous_session(now: datetime) -> bool:
    hm = now.hour * 100 + now.minute
    return now.weekday() < 5 and (931 <= hm <= 1128 or 1301 <= hm <= 1455)


def stale_quote(port: str, now: datetime) -> str | None:
    """A reason when today's snapshot of QUOTE_PROBE stopped moving; a holiday's old snapshot is not one."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/tick?stock_code={QUOTE_PROBE}", timeout=10) as r:
            tick = json.load(r)
        stamp = tick["time"] / 1000 if tick["time"] > 10**11 else tick["time"]
    except Exception as exc:
        return f"quote snapshot unreadable: {type(exc).__name__}"
    when = datetime.fromtimestamp(stamp)
    if when.date() != now.date() or (now - when).total_seconds() <= STALE_QUOTE_SECONDS:
        return None
    return f"quote snapshot stale: {QUOTE_PROBE} last {when:%H:%M:%S}, {(now - when).total_seconds():.0f}s old"


def check(port: str, ledger: Path, now: datetime | None = None) -> str | None:
    """None when writable, else a short reason."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=8) as r:
            h = json.load(r)
    except Exception as exc:
        return f"health unreachable: {type(exc).__name__}"
    if h.get("status") != "ok" or not h.get("connected"):
        return f"not connected (status={h.get('status')})"
    if not h.get("write_ready"):
        return f"write_ready=false: {h.get('write_block_reason') or 'unknown'}"
    if ledger.exists():
        db = sqlite3.connect(f"file:{ledger.as_posix()}?mode=ro", uri=True)
        try:
            blocked, trading = db.execute("SELECT blocked, trading_enabled FROM control").fetchone()
        finally:
            db.close()
        if blocked:
            return "shared ledger is BLOCKED (broker and ledger disagree; manual reconciliation needed)"
        if not trading:
            return "shared ledger trading_enabled=0"
    if now is not None and in_continuous_session(now):
        return stale_quote(port, now)
    return None


def corporate_action_notice(state: dict, now: datetime) -> None:
    """Mail once per new or changed open/manual dividend or bonus-share event (docs/upgrade/corporate_actions_design.md).

    The first run of each day also asks each gateway to look up QMT's ex-rights factors, so a gateway no strategy
    reads (8003 today) still records its events. Receivables wait for the user's approval in the Claude session."""
    today = now.strftime("%Y%m%d")
    if state.get("ca_scan_day") != today:
        for port in GATEWAYS:
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/corporate-actions/scan", method="POST", data=b"")
                urllib.request.urlopen(req, timeout=120).close()
            except Exception as exc:
                log(f"{port} corporate-action scan failed: {type(exc).__name__}")
        state["ca_scan_day"] = today
    seen = state.setdefault("ca_notified", [])
    lines = []
    for port, (label, ledger) in GATEWAYS.items():
        if not ledger.exists():
            continue
        db = sqlite3.connect(f"file:{ledger.as_posix()}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        try:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='corporate_actions'").fetchone():
                continue
            rows = [dict(r) for r in db.execute("SELECT * FROM corporate_actions WHERE state IN ('OPEN','MANUAL') ORDER BY ex_date")]
            for row in rows:
                if row["owner"] == "__SHARED__":
                    row["allocations"] = [dict(a) for a in db.execute(
                        "SELECT strategy_id,entitled_qty,cash_cents FROM corporate_action_allocations WHERE event_id=?",
                        (row["event_id"],))]
        finally:
            db.close()
        for e in rows:
            key = f"{port}:{e['event_id']}:{e['state']}:{e['cash_state']}:{e['shares_booked']}:{len(e['note'])}"
            if key in seen:
                continue
            seen.append(key)
            what = []
            if e["cash_cents"]:
                what.append(f"现金 {e['entitled_qty']}股×{e['cash_per_share']}元 = {e['cash_cents'] / 100:.2f}元（{e['cash_state']}）")
            if Decimal(e["shares_expected"]) > 0 and e["shares_booked"] is None:
                what.append(f"送转股应得 {e['shares_expected']} 股，尚未到账")
            for a in e.get("allocations", []):
                what.append(f"{a['strategy_id']}：登记日 {a['entitled_qty']}份，应收 {a['cash_cents']/100:.2f}元")
            ask = ""
            if e["state"] == "OPEN" and e["cash_state"] == "RECEIVABLE":
                ask = f"\n  请核对后确认入账 {e['event_id']}（{label}）"
                if e["owner"] == "__SHARED__":
                    ask += "，并提供实际到账总额"
            elif e["state"] == "MANUAL":
                ask = "\n  这个事件需要人工决定，请在 Claude 窗口里处理。"
            owner_label = "共享策略" if e["owner"] == "__SHARED__" else e["owner"]
            lines.append(f"- {label} {e['event_id']} 归属 {owner_label}，登记日 {e['record_date']}\n  "
                         + "；".join(what) + (f"\n  备注：{e['note']}" if e["note"] else "") + ask)
    del seen[:-500]
    if lines:
        send_mail(f"[qmt_gate] 分红送转：{len(lines)} 项需要你看一眼",
                  "网关根据 QMT 除权因子和登记日持股算出以下事件：\n\n" + "\n\n".join(lines)
                  + "\n\n说明：实盘股票分红在除息日自动入账（不会出现在这封邮件里，次日现金差值报告核对）；"
                    "ETF 分红和模拟盘的分红一律等你同意后再入账。送转股到账时网关会自动核对数量入账，对不上只锁这一只股票。")
        log(f"corporate-action notice mailed: {len(lines)} item(s)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--ports", default="8001,8003")
    args = ap.parse_args()
    if args.test:
        send_mail("[qmt_gate] 告警测试", "这是一封测试邮件：写入失效告警通道工作正常。")
        log("test mail sent")
        print("test mail sent")
        return
    now = datetime.now()
    if not in_watch_window(now):
        return
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    for port in [p.strip() for p in args.ports.split(",") if p.strip()]:
        label, ledger = GATEWAYS[port]
        reason = check(port, ledger, now)
        s = state.get(port, {})
        if reason is None:
            if s.get("alerted"):
                send_mail(f"[qmt_gate] 已恢复：{label} 可以下单",
                          f"{now:%H:%M:%S} {label} 恢复正常（connected、write_ready、账本、行情快照均正常）。")
                log(f"{port} recovered; mail sent")
            state[port] = {}
            continue
        if not s.get("since"):
            s = {"since": time.time(), "reason": reason}
            log(f"{port} not writable: {reason}")
        s["reason"] = reason
        if not s.get("alerted") and time.time() - s["since"] >= PERSIST_SECONDS:
            began = datetime.fromtimestamp(s["since"]).strftime("%H:%M:%S")
            send_mail(f"[qmt_gate] 告警：{label} 不能下单",
                      f"{label} 从 {began} 起不能下单。\n原因：{reason}\n\n"
                      "影响：这期间该网关上所有策略（Policy、etf_r5 等）的新委托都会被拒绝。\n"
                      "处理：先看 /health 的 write_block_reason；核心写入被关闭时需要人工确认无未知委托后重启网关；"
                      "账本被锁时需要先核对柜台与账本。恢复后会再发一封邮件。"
                      + ("\n\n原因是 not connected 时，QMT 里的 QMT_GATE_REAL_RW / 模拟策略多半已被 QMT 自己停掉"
                         "（券商断线后 QMT 约 4 秒就会停策略，不会自己拉起）。请在 QMT 的“模型交易”里看策略状态；"
                         "若是“停止”，需要完整退出并重开 QMT（不用删策略），仍不行再点一次运行。"
                         "若弹出“防外接”提示，说明券商域名被 Clash 解析成了 198.18.x.x 假地址，"
                         "请检查 Clash 的 fake-ip-filter 里是否有 +.gjzq.com.cn。"
                         if reason.startswith("not connected") else "")
                      + ("\n\n原因是 quote snapshot 时，是 QMT 的沪深全推行情停了（终端看图可能仍在跳）：网关会拒绝按最新价"
                         "下单，其他照常。请在 QMT 的“行情源”窗口点“测速”；仍不恢复就在当前“已连接”的行情主站那一行"
                         "勾上“不优选”，让它换主站。"
                         if reason.startswith("quote snapshot") else ""))
            s["alerted"] = True
            log(f"{port} alert mail sent: {reason}")
        state[port] = s
    try:
        corporate_action_notice(state, now)
    except Exception as exc:
        log(f"corporate-action notice failed: {type(exc).__name__}: {exc}")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"alert check failed: {type(exc).__name__}: {exc}")
        raise
