
import json
import os
import time
import requests
from datetime import datetime, timezone

CONFIG_FILE = "config.json"
DATA_FILE = "paper_data.json"

API_URL = "https://api.twelvedata.com/time_series"

# API RATE LIMIT PROTECTION
REQUEST_INTERVAL = 8.2
MAX_RETRIES = 2
last_api_request_time = 0.0


def now():
    return datetime.now(timezone.utc).isoformat()


def add_activity(data, message, category="INFO"):
    data.setdefault("activity", [])
    data["activity"].append({
        "time": now(),
        "category": category,
        "message": message
    })
    data["activity"] = data["activity"][-100:]


def wait_for_api_slot():
    global last_api_request_time

    elapsed = time.monotonic() - last_api_request_time
    remaining = REQUEST_INTERVAL - elapsed

    if remaining > 0:
        time.sleep(remaining)

    last_api_request_time = time.monotonic()


def load_config():
    with open(CONFIG_FILE, "r") as file:
        return json.load(file)


def load_data(config):
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r") as file:
            data = json.load(file)
    else:
        data = {
            "balance": config["starting_balance_usd"],
            "positions": [],
            "trades": [],
            "last_update": None
        }

    data.setdefault("balance", config["starting_balance_usd"])
    data.setdefault("positions", [])
    data.setdefault("trades", [])
    data.setdefault("markets", [])
    data.setdefault("activity", [])
    data.setdefault("equity_history", [])

    return data


def save_data(data):
    data["last_update"] = now()

    with open(DATA_FILE, "w") as file:
        json.dump(data, file, indent=4)


def format_symbol(symbol):
    if "/" in symbol:
        return symbol

    return symbol[:-3] + "/" + symbol[-3:]


def fetch_candles(symbol, interval, api_key):
    params = {
        "symbol": format_symbol(symbol),
        "interval": interval,
        "outputsize": 250,
        "timezone": "UTC",
        "apikey": api_key
    }

    for attempt in range(MAX_RETRIES + 1):
        wait_for_api_slot()

        response = requests.get(
            API_URL,
            params=params,
            timeout=30
        )

        if response.status_code == 429:
            if attempt < MAX_RETRIES:
                delay = 20 * (attempt + 1)
                print("API RATE LIMIT:", symbol, "Waiting", delay)
                time.sleep(delay)
                continue

            response.raise_for_status()

        response.raise_for_status()
        result = response.json()

        if (
            isinstance(result, dict)
            and str(result.get("code")) == "429"
        ):
            if attempt < MAX_RETRIES:
                delay = 20 * (attempt + 1)
                print("API RATE LIMIT:", symbol, "Waiting", delay)
                time.sleep(delay)
                continue

        if "values" not in result:
            raise ValueError(
                result.get("message", "No market data returned")
            )

        candles = []

        for item in reversed(result["values"]):
            candles.append({
                "datetime": item["datetime"],
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"])
            })

        return candles

    raise ValueError("Market data unavailable: " + symbol)


def calculate_ema(values, period):
    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


def calculate_rsi(values, period=14):
    if len(values) < period + 1:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(change, 0) for change in changes]
    losses = [max(-change, 0) for change in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_atr(candles, period=14):
    if len(candles) < period + 1:
        return None

    true_ranges = []

    for i in range(1, len(candles)):
        current = candles[i]
        previous = candles[i - 1]

        tr = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"])
        )

        true_ranges.append(tr)

    atr = sum(true_ranges[:period]) / period

    for value in true_ranges[period:]:
        atr = (
            atr * (period - 1) + value
        ) / period

    return atr


def analyze_trend(candles, config):
    closes = [candle["close"] for candle in candles]

    fast = calculate_ema(closes, config["ema_fast"])
    slow = calculate_ema(closes, config["ema_slow"])

    if fast is None or slow is None:
        return "INSUFFICIENT_DATA"

    if fast > slow:
        return "BULLISH"

    if fast < slow:
        return "BEARISH"

    return "SIDEWAYS"


def analyze_market(symbol, config, api_key):
    h1 = fetch_candles(symbol, "1h", api_key)
    m15 = fetch_candles(symbol, "15min", api_key)

    h1_trend = analyze_trend(h1, config)
    m15_trend = analyze_trend(m15, config)

    closes = [candle["close"] for candle in m15]

    rsi = calculate_rsi(
        closes, config["rsi_period"]
    )

    atr = calculate_atr(m15, 14)
    price = closes[-1]

    if rsi is None or atr is None:
        signal = "HOLD"

    elif (
        h1_trend == "BULLISH"
        and m15_trend == "BULLISH"
        and rsi >= config["minimum_rsi_buy"]
    ):
        signal = "BUY"

    elif (
        h1_trend == "BEARISH"
        and m15_trend == "BEARISH"
        and rsi <= config["maximum_rsi_sell"]
    ):
        signal = "SELL"

    else:
        signal = "HOLD"

    return {
        "symbol": symbol,
        "price": price,
        "h1_trend": h1_trend,
        "m15_trend": m15_trend,
        "rsi": rsi,
        "atr": atr,
        "signal": signal,
        "candles": m15[-60:]
    }


def quote_to_usd(symbol, pnl, market_prices):
    """
    Converts quote-currency P/L into USD.
    Supports the configured USD-quoted pairs and USDXXX pairs.
    """
    if symbol.endswith("USD"):
        return pnl

    if symbol.startswith("USD"):
        conversion_price = market_prices.get(symbol)

        if conversion_price and conversion_price > 0:
            return pnl / conversion_price

    return None


def close_position(data, position, price, reason, market_prices):
    direction = position["direction"]

    raw_pnl = (
        (price - position["entry_price"])
        * position["quantity"]
        * direction
    )

    pnl_usd = quote_to_usd(
        position["symbol"],
        raw_pnl,
        market_prices
    )

    if pnl_usd is None:
        add_activity(
            data,
            "Could not safely convert P/L to USD for "
            + position["symbol"],
            "WARNING"
        )
        return

    data["balance"] += pnl_usd

    data["trades"].append({
        "symbol": position["symbol"],
        "action": "SELL" if direction == 1 else "BUY",
        "entry_price": position["entry_price"],
        "exit_price": price,
        "quantity": position["quantity"],
        "profit": round(pnl_usd, 4),
        "profit_currency": "USD",
        "reason": reason,
        "time": now()
    })

    data["positions"].remove(position)

    add_activity(
        data,
        position["symbol"] + " position closed: "
        + reason + ", P/L $" + str(round(pnl_usd, 2)),
        "TRADE"
    )

    print(
        "POSITION CLOSED:",
        position["symbol"],
        reason,
        "USD P/L:",
        round(pnl_usd, 2)
    )


def manage_positions(data, market_results):
    prices = {
        item["symbol"]: item["price"]
        for item in market_results
    }

    for position in data["positions"][:]:
        symbol = position["symbol"]

        if symbol not in prices:
            continue

        price = prices[symbol]
        direction = position["direction"]

        if direction == 1:
            if price <= position["stop_loss"]:
                close_position(
                    data, position,
                    position["stop_loss"],
                    "STOP LOSS", prices
                )

            elif price >= position["take_profit"]:
                close_position(
                    data, position,
                    position["take_profit"],
                    "TAKE PROFIT", prices
                )

        else:
            if price >= position["stop_loss"]:
                close_position(
                    data, position,
                    position["stop_loss"],
                    "STOP LOSS", prices
                )

            elif price <= position["take_profit"]:
                close_position(
                    data, position,
                    position["take_profit"],
                    "TAKE PROFIT", prices
                )


def open_position(data, result, config):
    if not config.get("paper_trading_only", False):
        raise RuntimeError(
            "Real trading is disabled by this bot."
        )

    symbol = result["symbol"]

    if any(
        p["symbol"] == symbol
        for p in data["positions"]
    ):
        return

    if len(data["positions"]) >= config["max_open_positions"]:
        return

    signal = result["signal"]

    if signal not in ("BUY", "SELL"):
        return

    price = result["price"]
    atr = result["atr"]

    if price <= 0 or atr is None or atr <= 0:
        return

    direction = 1 if signal == "BUY" else -1

    sl_distance = (
        atr * config["stop_loss_atr_multiplier"]
    )

    tp_distance = (
        atr * config["take_profit_atr_multiplier"]
    )

    risk_amount = (
        data["balance"]
        * config["risk_per_trade_pct"] / 100
    )

    quantity = risk_amount / sl_distance

    if direction == 1:
        stop_loss = price - sl_distance
        take_profit = price + tp_distance
    else:
        stop_loss = price + sl_distance
        take_profit = price - tp_distance

    data["positions"].append({
        "symbol": symbol,
        "direction": direction,
        "entry_price": price,
        "quantity": quantity,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "current_price": price,
        "floating_pnl": 0.0,
        "floating_pnl_currency": "USD",
        "time": now()
    })

    data["trades"].append({
        "symbol": symbol,
        "action": signal,
        "entry_price": price,
        "quantity": quantity,
        "time": now(),
        "type": "PAPER"
    })

    add_activity(
        data,
        "Paper " + signal + " opened on " + symbol,
        "TRADE"
    )

    print("PAPER TRADE OPENED:", symbol, signal)


def update_market_data(data, results):
    data["markets"] = []

    for result in results:
        market = {
            "symbol": result["symbol"],
            "price": result["price"],
            "h1_trend": result["h1_trend"],
            "m15_trend": result["m15_trend"],
            "rsi": result["rsi"],
            "atr": result["atr"],
            "signal": result["signal"],
            "candles": result["candles"],
            "updated_at": now()
        }

        data["markets"].append(market)

        add_activity(
            data,
            result["symbol"] + " analysis: "
            + result["signal"]
            + " | H1 " + result["h1_trend"]
            + " | M15 " + result["m15_trend"],
            "ANALYSIS"
        )


def update_floating_pnl(data, results):
    prices = {
        item["symbol"]: item["price"]
        for item in results
    }

    for position in data["positions"]:
        symbol = position["symbol"]

        if symbol not in prices:
            continue

        price = prices[symbol]
        position["current_price"] = price

        raw_pnl = (
            (price - position["entry_price"])
            * position["quantity"]
            * position["direction"]
        )

        pnl_usd = quote_to_usd(
            symbol, raw_pnl, prices
        )

        if pnl_usd is None:
            position["floating_pnl"] = None
            position["floating_pnl_currency"] = "UNCONVERTED"
        else:
            position["floating_pnl"] = round(pnl_usd, 4)
            position["floating_pnl_currency"] = "USD"


def record_equity(data):
    floating = sum(
        position.get("floating_pnl") or 0
        for position in data["positions"]
    )

    equity = data["balance"] + floating

    data.setdefault("equity_history", [])
    data["equity_history"].append({
        "time": now(),
        "balance": round(data["balance"], 2),
        "floating_pnl": round(floating, 2),
        "equity": round(equity, 2)
    })

    data["equity_history"] = data["equity_history"][-500:]


def daily_loss_limit_reached(data, config):
    today = datetime.now(timezone.utc).date()
    daily_profit = 0.0

    for trade in data["trades"]:
        if "profit" not in trade:
            continue

        try:
            trade_time = datetime.fromisoformat(
                trade["time"]
            )

            if trade_time.date() == today:
                daily_profit += float(trade["profit"])

        except (ValueError, KeyError):
            continue

    daily_start_balance = data["balance"] - daily_profit

    loss_limit = (
        daily_start_balance
        * config["daily_loss_limit_pct"] / 100
    )

    if daily_profit <= -loss_limit:
        add_activity(
            data,
            "Daily loss limit reached. New trades disabled.",
            "WARNING"
        )
        print("DAILY LOSS LIMIT REACHED!")
        print("NEW TRADES DISABLED")
        return True

    return False


def run_cycle():
    config = load_config()
    data = load_data(config)

    if not config.get("paper_trading_only", False):
        raise RuntimeError(
            "Safety check failed: paper_trading_only must be true."
        )

    api_key = os.getenv("TWELVE_DATA_API_KEY")

    if not api_key:
        raise RuntimeError(
            "TWELVE_DATA_API_KEY is missing"
        )

    print("FOREX AI TREND BOT")
    print("VERSION: 2.0")
    print("MODE: PAPER TRADING ONLY")
    print("BALANCE:", data["balance"])

    add_activity(data, "New market scan started.")

    results = []

    for symbol in config["symbols"]:
        try:
            result = analyze_market(
                symbol, config, api_key
            )

            results.append(result)

            rsi_text = (
                round(result["rsi"], 2)
                if result["rsi"] is not None
                else "N/A"
            )

            print(
                symbol,
                "| H1:", result["h1_trend"],
                "| M15:", result["m15_trend"],
                "| RSI:", rsi_text,
                "| SIGNAL:", result["signal"]
            )

        except (
            requests.RequestException,
            ValueError,
            KeyError
        ) as error:

            print("DATA ERROR:", symbol, str(error))

            add_activity(
                data,
                symbol + " data error: " + str(error),
                "WARNING"
            )

    update_market_data(data, results)

    manage_positions(data, results)

    if daily_loss_limit_reached(data, config):
        print("DAILY LOSS PROTECTION ACTIVE")
    else:
        for result in results:
            open_position(data, result, config)

    update_floating_pnl(data, results)
    record_equity(data)

    save_data(data)

    print("MARKETS ANALYZED:", len(results))
    print("OPEN POSITIONS:", len(data["positions"]))
    print("FINAL BALANCE:", round(data["balance"], 2))
    print("CYCLE COMPLETED")


if __name__ == "__main__":
    run_cycle()
    
