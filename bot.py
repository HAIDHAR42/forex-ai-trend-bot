
import json
import os
import time
import requests
from datetime import datetime, timezone, timedelta

CONFIG_FILE = "config.json"
DATA_FILE = "paper_data.json"
API_URL = "https://api.twelvedata.com/time_series"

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
    temp_file = DATA_FILE + ".tmp"

    with open(temp_file, "w") as file:
        json.dump(data, file, indent=4)

    os.replace(temp_file, DATA_FILE)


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

        try:
            response = requests.get(
                API_URL, params=params, timeout=30
            )

            if response.status_code == 429:
                if attempt < MAX_RETRIES:
                    time.sleep(20 * (attempt + 1))
                    continue
                response.raise_for_status()

            response.raise_for_status()
            result = response.json()

        except requests.RequestException:
            if attempt == MAX_RETRIES:
                raise
            time.sleep(5 * (attempt + 1))
            continue

        if (
            isinstance(result, dict)
            and str(result.get("code")) == "429"
        ):
            if attempt < MAX_RETRIES:
                time.sleep(20 * (attempt + 1))
                continue

        if not isinstance(result, dict) or "values" not in result:
            message = (
                result.get("message", "No market data returned")
                if isinstance(result, dict)
                else "Invalid API response"
            )
            raise ValueError(message)

        candles = []

        for item in reversed(result["values"]):
            candles.append({
                "datetime": item["datetime"],
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"])
            })

        if not candles:
            raise ValueError("Empty candle data: " + symbol)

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

    ranges = []

    for i in range(1, len(candles)):
        current = candles[i]
        previous = candles[i - 1]

        ranges.append(max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"])
        ))

    atr = sum(ranges[:period]) / period

    for value in ranges[period:]:
        atr = (
            atr * (period - 1) + value
        ) / period

    return atr


def analyze_trend(candles, config):
    closes = [c["close"] for c in candles]

    fast = calculate_ema(closes, config["ema_fast"])
    slow = calculate_ema(closes, config["ema_slow"])

    if fast is None or slow is None:
        return "INSUFFICIENT_DATA"

    if fast > slow:
        return "BULLISH"
    if fast < slow:
        return "BEARISH"

    return "SIDEWAYS"


def analyze_market_structure(candles, left=2, right=2, lookback=80):
    """Classify confirmed swing points as HH/HL or LH/LL."""
    window = candles[-lookback:]
    highs = []
    lows = []

    for i in range(left, len(window) - right):
        high = float(window[i]["high"])
        low = float(window[i]["low"])
        neighbours = window[i-left:i] + window[i+1:i+right+1]

        if all(high > float(c["high"]) for c in neighbours):
            highs.append((i, high))
        if all(low < float(c["low"]) for c in neighbours):
            lows.append((i, low))

    high_label = "UNCONFIRMED"
    low_label = "UNCONFIRMED"

    if len(highs) >= 2:
        if highs[-1][1] > highs[-2][1]:
            high_label = "HH"
        elif highs[-1][1] < highs[-2][1]:
            high_label = "LH"
        else:
            high_label = "EQ"

    if len(lows) >= 2:
        if lows[-1][1] > lows[-2][1]:
            low_label = "HL"
        elif lows[-1][1] < lows[-2][1]:
            low_label = "LL"
        else:
            low_label = "EL"

    if high_label == "HH" and low_label == "HL":
        bias = "BULLISH"
    elif high_label == "LH" and low_label == "LL":
        bias = "BEARISH"
    else:
        bias = "MIXED"

    return {
        "high_structure": high_label,
        "low_structure": low_label,
        "bias": bias,
        "swing_high": highs[-1][1] if highs else None,
        "swing_low": lows[-1][1] if lows else None,
    }


def keep_completed_candles(candles, interval_minutes, current_time=None):
    """Drop the currently-forming candle so signals use closed bars only."""
    current_time = current_time or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)

    completed = []
    duration = timedelta(minutes=interval_minutes)

    for candle in candles:
        try:
            candle_time = datetime.fromisoformat(
                str(candle["datetime"]).replace("Z", "+00:00")
            )
            if candle_time.tzinfo is None:
                candle_time = candle_time.replace(tzinfo=timezone.utc)
            if candle_time + duration <= current_time:
                completed.append(candle)
        except (KeyError, TypeError, ValueError):
            continue

    return completed


def select_confirmed_signal(
    h4_trend,
    h1_trend,
    m15_trend,
    h4_structure,
    h1_structure,
    m15_structure,
    rsi,
    atr,
    minimum_rsi_buy=50,
    maximum_rsi_buy=68,
    minimum_rsi_sell=32,
    maximum_rsi_sell=50,
    breakout_buy=False,
    breakout_sell=False,
):
    """Use H4/H1 trend alignment, structure context and M15 confirmation.

    A clean M15 structure can confirm an entry without requiring a fresh
    10-candle breakout. If M15 structure is mixed, a confirmed breakout is
    still required. Higher-timeframe structure must not oppose the trade.
    """
    if rsi is None or atr is None or float(atr) <= 0:
        return "HOLD"

    structures = (h4_structure, h1_structure, m15_structure)
    if any(not isinstance(item, dict) for item in structures):
        return "HOLD"

    h4_bias = h4_structure.get("bias")
    h1_bias = h1_structure.get("bias")
    m15_bias = m15_structure.get("bias")

    if (
        h4_trend == h1_trend == m15_trend == "BULLISH"
        and h4_bias == "BULLISH"
        and h1_bias in ("BULLISH", "MIXED")
        and m15_bias in ("BULLISH", "MIXED")
        and float(minimum_rsi_buy) <= float(rsi) <= float(maximum_rsi_buy)
        and (m15_bias == "BULLISH" or breakout_buy is True)
    ):
        return "BUY"

    if (
        h4_trend == h1_trend == m15_trend == "BEARISH"
        and h4_bias == "BEARISH"
        and h1_bias in ("BEARISH", "MIXED")
        and m15_bias in ("BEARISH", "MIXED")
        and float(minimum_rsi_sell) <= float(rsi) <= float(maximum_rsi_sell)
        and (m15_bias == "BEARISH" or breakout_sell is True)
    ):
        return "SELL"

    return "HOLD"


def analyze_market(symbol, config, api_key):
    # Three-timeframe confirmation: H4 establishes the macro bias,
    # H1 confirms direction, and M15 provides the entry setup.
    h4 = keep_completed_candles(fetch_candles(symbol, "4h", api_key), 240)
    h1 = keep_completed_candles(fetch_candles(symbol, "1h", api_key), 60)
    m15 = keep_completed_candles(fetch_candles(symbol, "15min", api_key), 15)

    required_bars = int(config["ema_slow"])
    if min(len(h4), len(h1), len(m15)) < required_bars:
        raise ValueError(
            symbol + " has insufficient completed candles for EMA "
            + str(required_bars)
        )

    h4_trend = analyze_trend(h4, config)
    h1_trend = analyze_trend(h1, config)
    m15_trend = analyze_trend(m15, config)

    h4_structure = analyze_market_structure(h4)
    h1_structure = analyze_market_structure(h1)
    m15_structure = analyze_market_structure(m15)

    closes = [c["close"] for c in m15]
    rsi = calculate_rsi(closes, config["rsi_period"])
    atr = calculate_atr(m15, 14)
    price = closes[-1]

    # Require a confirmed close outside the previous completed M15 candles.
    lookback = int(config.get("breakout_lookback", 10))
    prior = m15[-(lookback + 1):-1]
    breakout_buy = (
        len(prior) == lookback
        and price > max(c["high"] for c in prior)
    )
    breakout_sell = (
        len(prior) == lookback
        and price < min(c["low"] for c in prior)
    )

    signal = select_confirmed_signal(
        h4_trend=h4_trend,
        h1_trend=h1_trend,
        m15_trend=m15_trend,
        h4_structure=h4_structure,
        h1_structure=h1_structure,
        m15_structure=m15_structure,
        rsi=rsi,
        atr=atr,
        minimum_rsi_buy=float(config.get("minimum_rsi_buy", 50)),
        maximum_rsi_buy=float(config.get("maximum_rsi_buy", 68)),
        minimum_rsi_sell=float(config.get("minimum_rsi_sell", 32)),
        maximum_rsi_sell=float(config.get("maximum_rsi_sell", 50)),
        breakout_buy=breakout_buy,
        breakout_sell=breakout_sell,
    )

    return {
        "symbol": symbol,
        "price": price,
        "h4_trend": h4_trend,
        "h1_trend": h1_trend,
        "m15_trend": m15_trend,
        "h4_structure": h4_structure,
        "h1_structure": h1_structure,
        "m15_structure": m15_structure,
        "rsi": rsi,
        "atr": atr,
        "signal": signal,
        "candles": m15[-60:]
    }
def quote_to_usd(symbol, pnl, market_prices):
    if symbol.endswith("USD"):
        return pnl

    if symbol.startswith("USD"):
        conversion = market_prices.get(symbol)

        if conversion and conversion > 0:
            return pnl / conversion

    return None


def calculate_quantity(symbol, risk_usd, sl_distance, price):
    if sl_distance <= 0 or price <= 0:
        return None

    # USD-quoted pairs and generic USD-priced instruments.
    if symbol.endswith("USD"):
        return risk_usd / sl_distance

    # USDJPY, USDCHF and other USD-base pairs.
    # Quote-currency P/L is converted back into USD.
    if symbol.startswith("USD"):
        return (risk_usd * price) / sl_distance

    # Unsupported currency conversion.
    return None


def close_position(data, position, price, reason, market_prices):
    direction = position["direction"]

    raw_pnl = (
        (price - position["entry_price"])
        * position["quantity"]
        * direction
    )

    pnl_usd = quote_to_usd(
        position["symbol"], raw_pnl, market_prices
    )

    if pnl_usd is None:
        add_activity(
            data,
            "P/L conversion unavailable: " + position["symbol"],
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
        position["symbol"] + " closed: "
        + reason + " | P/L $" + str(round(pnl_usd, 2)),
        "TRADE"
    )


def manage_positions(data, market_results, config):
    prices = {item["symbol"]: item["price"] for item in market_results}
    atrs = {item["symbol"]: item.get("atr") for item in market_results}
    market_results_by_symbol = {
        item["symbol"]: item for item in market_results
    }

    for position in data["positions"][:]:
        symbol = position["symbol"]
        if symbol not in prices:
            continue

        price = float(prices[symbol])
        direction = position["direction"]
        entry = float(position["entry_price"])
        market = market_results_by_symbol[symbol]
        candles = market.get("candles") or []
        candle = candles[-1] if candles else {}
        candle_open = float(candle.get("open", price))
        candle_high = float(candle.get("high", price))
        candle_low = float(candle.get("low", price))

        # First evaluate exits against the stop that was active before this
        # candle. A newly calculated trailing stop becomes active next candle:
        # OHLC data cannot tell whether its intrabar activation preceded a hit.
        stop = float(position["stop_loss"])
        target = float(position["take_profit"])
        stop_hit = candle_low <= stop if direction == 1 else candle_high >= stop
        target_hit = candle_high >= target if direction == 1 else candle_low <= target

        # If both levels were touched and tick order is unknown, assume stop first.
        if stop_hit:
            if position.get("trailing_stop_active"):
                reason = "TRAILING STOP"
            elif position.get("break_even_activated"):
                reason = "BREAK-EVEN STOP"
            else:
                reason = "STOP LOSS"
            if direction == 1:
                fill_price = min(candle_open, stop)
            else:
                fill_price = max(candle_open, stop)
            close_position(data, position, fill_price, reason, prices)
            continue

        if target_hit:
            close_position(data, position, target, "TAKE PROFIT", prices)
            continue

        # Backward-compatible initialization for positions opened by V2.1.
        if "initial_risk_distance" not in position:
            position["initial_risk_distance"] = abs(
                entry - float(position["stop_loss"])
            )
        risk_distance = float(position["initial_risk_distance"])
        if risk_distance <= 0:
            position["current_price"] = price
            continue

        position.setdefault("break_even_activated", False)
        position.setdefault("trailing_stop_active", False)
        position.setdefault("max_favorable_price", entry)

        if direction == 1:
            position["max_favorable_price"] = max(
                float(position["max_favorable_price"]), candle_high
            )
            favorable_distance = position["max_favorable_price"] - entry
        else:
            position["max_favorable_price"] = min(
                float(position["max_favorable_price"]), candle_low
            )
            favorable_distance = entry - position["max_favorable_price"]

        favorable_r = favorable_distance / risk_distance

        # At +1R, move the stop to entry. Stops are never loosened.
        if favorable_r >= float(config.get("break_even_trigger_r", 1.0)):
            if direction == 1:
                position["stop_loss"] = max(float(position["stop_loss"]), entry)
            else:
                position["stop_loss"] = min(float(position["stop_loss"]), entry)
            if not position["break_even_activated"]:
                position["break_even_activated"] = True
                add_activity(data, symbol + " break-even protection activated.", "PROTECTION")

        # At +1.5R, trail by ATR. The updated stop is checked from next candle.
        if favorable_r >= float(config.get("trailing_start_r", 1.5)):
            atr = atrs.get(symbol)
            if atr is not None and float(atr) > 0:
                trail_distance = float(atr) * float(
                    config.get("trailing_atr_multiplier", 1.0)
                )
                if direction == 1:
                    candidate = float(position["max_favorable_price"]) - trail_distance
                    position["stop_loss"] = max(float(position["stop_loss"]), candidate)
                else:
                    candidate = float(position["max_favorable_price"]) + trail_distance
                    position["stop_loss"] = min(float(position["stop_loss"]), candidate)

                if not position["trailing_stop_active"]:
                    position["trailing_stop_active"] = True
                    add_activity(data, symbol + " trailing stop activated.", "PROTECTION")

        position["current_price"] = price

def open_position(data, result, config):
    if config.get("paper_trading_only") is not True:
        raise RuntimeError("PAPER TRADING ONLY safety check failed")

    symbol = result["symbol"]

    if any(p["symbol"] == symbol for p in data["positions"]):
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

    quantity = calculate_quantity(
        symbol, risk_amount, sl_distance, price
    )

    if quantity is None or quantity <= 0:
        add_activity(
            data,
            "Trade skipped: unsupported sizing for " + symbol,
            "WARNING"
        )
        return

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
        "risk_amount_usd": round(risk_amount, 2),
        "stop_loss": stop_loss,
        "initial_risk_distance": sl_distance,
        "break_even_activated": False,
        "trailing_stop_active": False,
        "max_favorable_price": price,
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
        "risk_amount_usd": round(risk_amount, 2),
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
        data["markets"].append({
            "symbol": result["symbol"],
            "price": result["price"],
            "h4_trend": result["h4_trend"],
            "h1_trend": result["h1_trend"],
            "m15_trend": result["m15_trend"],
            "h4_structure": result["h4_structure"],
            "h1_structure": result["h1_structure"],
            "m15_structure": result["m15_structure"],
            "rsi": result["rsi"],
            "atr": result["atr"],
            "signal": result["signal"],
            "candles": result["candles"],
            "updated_at": now()
        })

        add_activity(
            data,
            result["symbol"] + " analysis: "
            + result["signal"]
            + " | H4 " + result["h4_trend"]
            + " | H1 " + result["h1_trend"]
            + " | M15 " + result["m15_trend"]
            + " | Structure H4 " + result["h4_structure"]["high_structure"]
            + "/" + result["h4_structure"]["low_structure"]
            + " H1 " + result["h1_structure"]["high_structure"]
            + "/" + result["h1_structure"]["low_structure"]
            + " M15 " + result["m15_structure"]["high_structure"]
            + "/" + result["m15_structure"]["low_structure"],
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

        pnl_usd = quote_to_usd(symbol, raw_pnl, prices)

        if pnl_usd is None:
            position["floating_pnl"] = None
            position["floating_pnl_currency"] = "UNCONVERTED"
        else:
            position["floating_pnl"] = round(pnl_usd, 4)
            position["floating_pnl_currency"] = "USD"


def record_equity(data):
    floating = sum(
        p.get("floating_pnl") or 0
        for p in data["positions"]
    )

    data.setdefault("equity_history", [])
    data["equity_history"].append({
        "time": now(),
        "balance": round(data["balance"], 2),
        "floating_pnl": round(floating, 2),
        "equity": round(data["balance"] + floating, 2)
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
                trade["time"].replace("Z", "+00:00")
            )

            if trade_time.date() == today:
                daily_profit += float(trade["profit"])

        except (ValueError, TypeError, KeyError):
            continue

    daily_start_balance = data["balance"] - daily_profit

    if daily_start_balance <= 0:
        return True

    # Include unrealized P/L so the daily guard also protects against
    # losses currently sitting in open paper positions.
    floating_profit = sum(
        float(position.get("floating_pnl") or 0.0)
        for position in data.get("positions", [])
        if position.get("floating_pnl_currency", "USD") == "USD"
    )
    total_daily_pnl = daily_profit + floating_profit

    loss_limit = (
        daily_start_balance
        * config["daily_loss_limit_pct"] / 100
    )

    if total_daily_pnl <= -loss_limit:
        add_activity(
            data,
            "Daily loss limit reached (realized + floating). New trades disabled.",
            "WARNING"
        )
        return True

    return False


def run_cycle():
    config = load_config()
    data = load_data(config)

    if config.get("paper_trading_only") is not True:
        raise RuntimeError(
            "Safety check failed: paper_trading_only must be true"
        )

    api_key = os.getenv("TWELVE_DATA_API_KEY")

    if not api_key:
        raise RuntimeError("TWELVE_DATA_API_KEY is missing")

    print("FOREX AI TREND BOT")
    print("VERSION: 3.0")
    print("MODE: PAPER TRADING ONLY")
    print("BALANCE:", data["balance"])

    add_activity(data, "New market scan started.")

    results = []

    for symbol in config["symbols"]:
        try:
            result = analyze_market(symbol, config, api_key)
            results.append(result)

            print(
                symbol,
                "| H4:", result["h4_trend"],
                "| H1:", result["h1_trend"],
                "| M15:", result["m15_trend"],
                "| STRUCTURE H4:",
                result["h4_structure"]["high_structure"] + "/" + result["h4_structure"]["low_structure"],
                "| H1:",
                result["h1_structure"]["high_structure"] + "/" + result["h1_structure"]["low_structure"],
                "| M15:",
                result["m15_structure"]["high_structure"] + "/" + result["m15_structure"]["low_structure"],
                "| RSI:", result["rsi"],
                "| SIGNAL:", result["signal"]
            )

        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError
        ) as error:
            print("DATA ERROR:", symbol, str(error))
            add_activity(
                data,
                symbol + " data error: " + str(error),
                "WARNING"
            )

    update_market_data(data, results)
    manage_positions(data, results, config)

    # Refresh mark-to-market P/L before evaluating the daily drawdown guard.
    # This prevents the guard from relying on the previous scan's stale values.
    update_floating_pnl(data, results)

    if daily_loss_limit_reached(data, config):
        print("DAILY LOSS PROTECTION ACTIVE")
    else:
        for result in results:
            open_position(data, result, config)

    record_equity(data)
    save_data(data)

    print("MARKETS ANALYZED:", len(results))
    print("OPEN POSITIONS:", len(data["positions"]))
    print("FINAL BALANCE:", round(data["balance"], 2))
    print("CYCLE COMPLETED")


if __name__ == "__main__":
    run_cycle()
    
