"""Alert by email when a trading gateway silently stops accepting orders (run every 2 minutes by Task Scheduler).

python write_ready_alert.py            # one check; mails once per incident and once on recovery
python write_ready_alert.py --test     # send a test mail now

A gateway is "not writable" when /health is unreachable, connected=false or write_ready=false, or when its shared
ledger is blocked. A core disarms writes after any failed financial call and only re-arms on reconnect (midnight or
a QMT restart), so without this check Policy's orders are refused for the rest of the day with nobody noticing.
Checked only on weekdays 09:25-11:31 and 12:58-15:10 (past the close, so a lock-out near 15:00 still mails); an incident must last 3 minutes before it mails.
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


def check(port: str, ledger: Path) -> str | None:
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
    return None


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
        reason = check(port, ledger)
        s = state.get(port, {})
        if reason is None:
            if s.get("alerted"):
                send_mail(f"[qmt_gate] 已恢复：{label} 可以下单", f"{now:%H:%M:%S} {label} 恢复正常（connected、write_ready、账本均正常）。")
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
                      "账本被锁时需要先核对柜台与账本。恢复后会再发一封邮件。")
            s["alerted"] = True
            log(f"{port} alert mail sent: {reason}")
        state[port] = s
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        log(f"alert check failed: {type(exc).__name__}: {exc}")
        raise
