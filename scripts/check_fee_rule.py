"""Check the candidate fee rule against every settled trade in the user's screenshots (27 distinct trades)."""
from decimal import Decimal as D, ROUND_HALF_UP

# (security, name, date, side, price, qty, amount_shown, commission, transfer_fee, stamp_tax)
TRADES = [
    ("000100", "TCL科技", "2026-05-26", "B", "4.65", 100, "465.00", "5.00", "0.00", "0.00"),
    ("000100", "TCL科技", "2026-09-24", "S", "4.90", 400, "1960.00", "5.00", "0.00", "0.98"),
    ("000725", "京东方A", "2026-04-21", "B", "4.33", 200, "866.00", "5.00", "0.00", "0.00"),
    ("000725", "京东方A", "2026-05-27", "S", "5.87", 200, "1174.00", "5.00", "0.00", "0.59"),
    ("301295", "美硕科技", "2026-03-03", "B", "32.45", 1300, "42185.00", "5.00", "0.00", "0.00"),
    ("600732", "爱旭股份", "2026-03-03", "B", "14.88", 2900, "43152.00", "5.00", "0.43", "0.00"),
    ("600732", "爱旭股份", "2026-03-16", "S", "14.89", 2900, "43181.00", "5.00", "0.43", "21.59"),
    ("300274", "阳光电源", "2026-01-14", "B", "159.52", 200, "31904.00", "5.00", "0.00", "0.00"),
    ("300274", "阳光电源", "2026-02-24", "S", "152.45", 600, "91470.00", "7.81", "0.00", "45.73"),
    ("513050", "中概互联ETF", "2026-02-13", "B", "1.3710", 14600, "20016.60", "5.00", "0.00", "0.00"),
    ("513050", "中概互联ETF", "2026-03-04", "S", "1.2300", 69900, "85977.00", "5.00", "0.00", "0.00"),
    ("513300", "纳指ETF", "2026-01-12", "B", "2.3290", 3100, "7219.90", "5.00", "0.00", "0.00"),
    ("513300", "纳指ETF", "2026-03-03", "S", "2.1920", 39400, "86364.80", "5.00", "0.00", "0.00"),
    ("300476", "胜宏科技", "2026-01-23", "B", "264.70", 100, "26470.00", "5.00", "0.00", "0.00"),
    ("300476", "胜宏科技", "2026-02-24", "S", "261.15", 300, "78345.00", "6.69", "0.00", "39.18"),
    ("603259", "药明康德", "2025-12-09", "B", "94.23", 600, "56538.00", "5.65", "0.56", "0.00"),
    ("603259", "药明康德", "2026-02-24", "S", "102.83", 600, "61698.00", "5.27", "0.62", "30.85"),
    ("601398", "工商银行", "2025-12-04", "B", "8.05", 100, "805.00", "5.00", "0.01", "0.00"),
    ("601398", "工商银行", "2025-12-08", "S", "8.01", 100, "801.00", "5.00", "0.01", "0.40"),
    # supplementary records (2026-10-20, second archive)
    ("510300", "沪深300ETF", "2025-12-04", "B", "4.6510", 100, "465.10", "5.00", "0.00", "0.00"),
    ("510300", "沪深300ETF", "2025-12-05", "S", "4.6610", 100, "466.10", "5.00", "0.00", "0.00"),
    ("002563", "森马服饰", "2025-12-04", "B", "5.76", 100, "576.00", "5.00", "0.00", "0.00"),
    ("002563", "森马服饰", "2025-12-08", "S", "5.75", 100, "575.00", "5.00", "0.00", "0.29"),
    ("688009", "中国通号", "2026-04-20", "B", "5.39", 200, "1078.00", "5.00", "0.01", "0.00"),
    ("688009", "中国通号", "2026-04-27", "B", "5.23", 300, "1569.00", "5.00", "0.02", "0.00"),
    ("300059", "东方财富", "2026-04-30", "B", "20.85", 100, "2085.00", "5.00", "0.00", "0.00"),
    ("300059", "(name hidden, Shenzhen stock)", "2026-06-04", "S", "18.58", 300, "5574.00", "5.00", "0.00", "2.79"),
]

STOCK_RATE = D("0.0000854")      # fitted: nominal 0.85 (per ten thousand), no waiver of the 5 yuan minimum
ETF_RATE = D("0.00005")          # all on-exchange funds (ETF/LOF/REITs): 0.5 per ten thousand, stated by the user
MIN_COMMISSION = D("5.00")
TRANSFER_RATE = D("0.00001")     # 0.001%, Shanghai stocks only
STAMP_RATE = D("0.0005")         # 0.05%, stock sells only


def cents(x):
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def kind(code):
    if code.startswith(("50", "51", "52", "56", "58", "15", "16", "18")):
        return "ETF"
    return "STOCK"


def shanghai(code):
    return code.startswith(("5", "6", "9"))


def fees(code, side, amount):
    k = kind(code)
    commission = max(MIN_COMMISSION, cents(amount * (STOCK_RATE if k == "STOCK" else ETF_RATE)))
    transfer = max(D("0.01"), cents(amount * TRANSFER_RATE)) if (k == "STOCK" and shanghai(code)) else D("0.00")
    stamp = cents(amount * STAMP_RATE) if (k == "STOCK" and side == "S") else D("0.00")
    return commission, transfer, stamp


if __name__ == "__main__":
    ok = off = 0
    print(f"{'code':7}{'name':10}{'date':11}{'S':2}{'amount':>10} | commission rule/shown | transfer rule/shown | stamp rule/shown | verdict")
    for code, name, date, side, price, qty, amt, comm, tf, st in TRADES:
        amount = D(price) * qty
        assert cents(amount) == D(amt), (code, amount, amt)          # amount shown = price x qty
        c, t, s = fees(code, side, amount)
        diffs = [abs(c - D(comm)), abs(t - D(tf)), abs(s - D(st))]
        verdict = "exact" if all(d == 0 for d in diffs) else ("within 0.01" if all(d <= D("0.01") for d in diffs) else "MISMATCH")
        ok += verdict != "MISMATCH"; off += verdict == "MISMATCH"
        print(f"{code:7}{name:10}{date:11}{side:2}{amt:>10} | {c}/{comm:>5} | {t}/{tf} | {s}/{st} | {verdict}")
    print(f"\n{ok}/{len(TRADES)} trades reproduced (exact or within 0.01 yuan); mismatches: {off}")
