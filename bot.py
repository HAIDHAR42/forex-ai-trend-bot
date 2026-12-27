
import json
import os
from datetime import datetime, timezone

CONFIG_FILE = "config.json"
DATA_FILE = "paper_data.json"


def load_config():
    with open(CONFIG_FILE, "r") as file:
        return json.load(file)


def load_data(config):
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as file:
            return json.load(file)

    return {
        "balance": config["starting_balance_usd"],
        "positions": [],
        "trades": [],
        "last_update": None
    }


def save_data(data):
    data["last_update"] = datetime.now(
        timezone.utc
    ).isoformat()

    with open(DATA_FILE, "w") as file:
        json.dump(data, file, indent=4)


def analyze_trend(closes, config):
    fast = config["ema_fast"]
    slow = config["ema_slow"]

    if len(closes) < slow + 5:
        return "INSUFFICIENT_DATA"

    def ema(values, period):
        multiplier = 2 / (period + 1)
        result = sum(values[:period]) / period

        for price in values[period:]:
            result = (
                price * multiplier
                + result * (1 - multiplier)
            )

        return result

    fast_ema = ema(closes, fast)
    slow_ema = ema(closes, slow)

    if fast_ema > slow_ema:
        return "BULLISH"

    if fast_ema < slow_ema:
        return "BEARISH"

    return "SIDEWAYS"


def analyze_signal(closes, config):
    trend = analyze_trend(closes, config)

    if trend == "INSUFFICIENT_DATA":
        return {
            "trend": trend,
            "signal": "HOLD"
        }

    if trend == "BULLISH":
        signal = "BUY"
    elif trend == "BEARISH":
        signal = "SELL"
    else:
        signal = "HOLD"

    return {
        "trend": trend,
        "signal": signal
    }


def main():
    config = load_config()
    data = load_data(config)

    print("FOREX AI TREND BOT")
    print("Mode: PAPER TRADING ONLY")
    print("Markets:", config["symbols"])
    print("Balance:", data["balance"])

    save_data(data)


if __name__ == "__main__":
    main()
