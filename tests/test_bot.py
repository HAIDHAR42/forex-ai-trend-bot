import unittest

import bot


class ProfitProtectionTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "break_even_trigger_r": 1.0,
            "trailing_start_r": 1.5,
            "trailing_atr_multiplier": 1.0,
        }

    def position(self, direction):
        if direction == 1:
            return {
                "symbol": "EURUSD", "direction": 1, "entry_price": 100.0,
                "quantity": 1.0, "stop_loss": 90.0, "take_profit": 130.0,
                "current_price": 100.0, "floating_pnl": 0.0,
            }
        return {
            "symbol": "EURUSD", "direction": -1, "entry_price": 100.0,
            "quantity": 1.0, "stop_loss": 110.0, "take_profit": 70.0,
            "current_price": 100.0, "floating_pnl": 0.0,
        }

    def test_long_moves_to_break_even_then_trails_and_locks_profit(self):
        data = {"balance": 1000.0, "positions": [self.position(1)], "trades": [], "activity": []}
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 110.0, "atr": 3.0}], self.config)
        p = data["positions"][0]
        self.assertTrue(p["break_even_activated"])
        self.assertEqual(p["stop_loss"], 100.0)

        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 115.0, "atr": 3.0}], self.config)
        p = data["positions"][0]
        self.assertTrue(p["trailing_stop_active"])
        self.assertEqual(p["stop_loss"], 112.0)

        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 111.0, "atr": 3.0}], self.config)
        self.assertEqual(len(data["positions"]), 0)
        self.assertEqual(data["trades"][-1]["reason"], "TRAILING STOP")
        self.assertAlmostEqual(data["trades"][-1]["profit"], 11.0)

    def test_short_moves_stop_down_only_and_protects_profit(self):
        data = {"balance": 1000.0, "positions": [self.position(-1)], "trades": [], "activity": []}
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 90.0, "atr": 3.0}], self.config)
        self.assertEqual(data["positions"][0]["stop_loss"], 100.0)

        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 85.0, "atr": 3.0}], self.config)
        p = data["positions"][0]
        self.assertTrue(p["trailing_stop_active"])
        self.assertEqual(p["stop_loss"], 88.0)

        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 89.0, "atr": 3.0}], self.config)
        self.assertEqual(len(data["positions"]), 0)
        self.assertEqual(data["trades"][-1]["reason"], "TRAILING STOP")
        self.assertAlmostEqual(data["trades"][-1]["profit"], 11.0)

    def test_old_position_is_migrated_without_loosening_stop(self):
        data = {"balance": 1000.0, "positions": [self.position(1)], "trades": [], "activity": []}
        data["positions"][0]["stop_loss"] = 105.0
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 106.0, "atr": 2.0}], self.config)
        self.assertGreaterEqual(data["positions"][0]["stop_loss"], 105.0)


    def test_incomplete_candle_is_excluded(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 31, 12, 22, tzinfo=timezone.utc)
        candles = [
            {"datetime": "2026-12-31 11:00:00", "close": 1.0},
            {"datetime": "2026-12-31 12:00:00", "close": 2.0},
            {"datetime": "2026-12-31 12:15:00", "close": 3.0},
            {"datetime": "invalid", "close": 4.0},
        ]
        completed = bot.keep_completed_candles(candles, 15, now)
        self.assertEqual([c["close"] for c in completed], [1.0, 2.0])

    def test_candle_ending_exactly_now_is_completed(self):
        from datetime import datetime, timezone
        now = datetime(2026, 12, 31, 12, 15, tzinfo=timezone.utc)
        candles = [{"datetime": "2026-12-31 12:00:00", "close": 1.0}]
        self.assertEqual(len(bot.keep_completed_candles(candles, 15, now)), 1)


    def test_market_structure_detects_higher_highs_and_higher_lows(self):
        candles = [{"high": 9.0, "low": 6.0} for _ in range(18)]
        for index, value in [(3, 12.0), (8, 13.0), (13, 14.0)]:
            candles[index]["high"] = value
        for index, value in [(5, 3.0), (10, 4.0), (15, 5.0)]:
            candles[index]["low"] = value

        structure = bot.analyze_market_structure(candles)
        self.assertEqual(structure["high_structure"], "HH")
        self.assertEqual(structure["low_structure"], "HL")
        self.assertEqual(structure["bias"], "BULLISH")

    def test_market_structure_detects_lower_highs_and_lower_lows(self):
        candles = [{"high": 9.0, "low": 6.0} for _ in range(18)]
        for index, value in [(3, 14.0), (8, 13.0), (13, 12.0)]:
            candles[index]["high"] = value
        for index, value in [(5, 3.0), (10, 2.0), (15, 1.0)]:
            candles[index]["low"] = value

        structure = bot.analyze_market_structure(candles)
        self.assertEqual(structure["high_structure"], "LH")
        self.assertEqual(structure["low_structure"], "LL")
        self.assertEqual(structure["bias"], "BEARISH")


    def test_daily_loss_guard_includes_floating_losses(self):
        from datetime import datetime, timezone
        data = {
            "balance": 1000.0,
            "positions": [{
                "symbol": "EURUSD",
                "floating_pnl": -31.0,
                "floating_pnl_currency": "USD",
            }],
            "trades": [],
            "activity": [],
        }
        config = {"daily_loss_limit_pct": 3.0}
        self.assertTrue(bot.daily_loss_limit_reached(data, config))

    def test_daily_loss_guard_combines_realized_and_floating_losses(self):
        data = {
            "balance": 980.0,
            "positions": [{
                "symbol": "EURUSD",
                "floating_pnl": -11.0,
                "floating_pnl_currency": "USD",
            }],
            "trades": [{
                "profit": -20.0,
                "time": bot.now(),
            }],
            "activity": [],
        }
        config = {"daily_loss_limit_pct": 3.0}
        self.assertTrue(bot.daily_loss_limit_reached(data, config))


    def test_run_cycle_refreshes_floating_pnl_before_daily_guard(self):
        from unittest.mock import patch

        data = {
            "balance": 1000.0,
            "positions": [{
                "symbol": "EURUSD",
                "direction": 1,
                "entry_price": 100.0,
                "quantity": 1.0,
                "stop_loss": 50.0,
                "take_profit": 150.0,
                "initial_risk_distance": 50.0,
                "break_even_activated": False,
                "trailing_stop_active": False,
                "max_favorable_price": 100.0,
                "floating_pnl": 0.0,
                "floating_pnl_currency": "USD",
            }],
            "trades": [],
            "activity": [],
            "markets": [],
            "equity_history": [],
        }
        config = {
            "starting_balance_usd": 1000.0,
            "symbols": ["EURUSD"],
            "paper_trading_only": True,
            "daily_loss_limit_pct": 1.0,
            "max_open_positions": 2,
            "risk_per_trade_pct": 0.5,
            "stop_loss_atr_multiplier": 1.5,
            "take_profit_atr_multiplier": 3.0,
            "break_even_trigger_r": 1.0,
            "trailing_start_r": 1.5,
            "trailing_atr_multiplier": 1.0,
        }
        result = {
            "symbol": "EURUSD", "price": 70.0, "atr": 1.0,
            "h4_trend": "BEARISH", "h1_trend": "BEARISH",
            "m15_trend": "BEARISH",
            "h4_structure": {"high_structure": "LH", "low_structure": "LL"},
            "h1_structure": {"high_structure": "LH", "low_structure": "LL"},
            "m15_structure": {"high_structure": "LH", "low_structure": "LL"},
            "rsi": 40.0, "signal": "HOLD", "candles": [],
        }

        with (
            patch.object(bot, "load_config", return_value=config),
            patch.object(bot, "load_data", return_value=data),
            patch.object(bot, "analyze_market", return_value=result),
            patch.object(bot, "save_data") as save_data,
            patch.dict("os.environ", {"TWELVE_DATA_API_KEY": "test-key"}),
        ):
            bot.run_cycle()

        saved = save_data.call_args.args[0]
        self.assertEqual(saved["positions"][0]["floating_pnl"], -30.0)
        self.assertTrue(any(
            "Daily loss limit reached" in item["message"]
            for item in saved["activity"]
        ))


    def test_market_structure_marks_equal_swings_as_neutral(self):
        candles = [{"high": 9.0, "low": 6.0} for _ in range(18)]
        for index in (3, 8, 13):
            candles[index]["high"] = 12.0
        for index in (5, 10, 15):
            candles[index]["low"] = 3.0

        structure = bot.analyze_market_structure(candles)
        self.assertEqual(structure["high_structure"], "EQ")
        self.assertEqual(structure["low_structure"], "EL")
        self.assertEqual(structure["bias"], "MIXED")


    def test_confirmed_signal_requires_all_three_bullish_timeframes_and_structure(self):
        bullish = {"bias": "BULLISH"}
        args = {
            "h4_trend": "BULLISH",
            "h1_trend": "BULLISH",
            "m15_trend": "BULLISH",
            "h4_structure": bullish,
            "h1_structure": bullish,
            "m15_structure": bullish,
            "rsi": 58.0,
            "atr": 0.001,
            "minimum_rsi_buy": 52,
            "breakout_buy": True,
        }
        self.assertEqual(bot.select_confirmed_signal(**args), "BUY")

        for field, value in (
            ("h4_trend", "BEARISH"),
            ("h1_trend", "SIDEWAYS"),
            ("m15_trend", "BEARISH"),
            ("h4_structure", {"bias": "MIXED"}),
            ("h1_structure", {"bias": "BEARISH"}),
        ):
            changed = dict(args)
            changed[field] = value
            self.assertEqual(bot.select_confirmed_signal(**changed), "HOLD")

        mixed_m15 = dict(args, m15_structure={"bias": "MIXED"})
        self.assertEqual(bot.select_confirmed_signal(**mixed_m15), "BUY")

    def test_confirmed_signal_requires_all_three_bearish_timeframes_and_structure(self):
        bearish = {"bias": "BEARISH"}
        args = {
            "h4_trend": "BEARISH",
            "h1_trend": "BEARISH",
            "m15_trend": "BEARISH",
            "h4_structure": bearish,
            "h1_structure": bearish,
            "m15_structure": bearish,
            "rsi": 42.0,
            "atr": 0.001,
            "maximum_rsi_sell": 48,
            "breakout_sell": True,
        }
        self.assertEqual(bot.select_confirmed_signal(**args), "SELL")

        for field, value in (
            ("h4_trend", "BULLISH"),
            ("h1_trend", "SIDEWAYS"),
            ("m15_trend", "BULLISH"),
            ("h4_structure", {"bias": "MIXED"}),
            ("h1_structure", {"bias": "BULLISH"}),
        ):
            changed = dict(args)
            changed[field] = value
            self.assertEqual(bot.select_confirmed_signal(**changed), "HOLD")

        mixed_m15 = dict(args, m15_structure={"bias": "MIXED"})
        self.assertEqual(bot.select_confirmed_signal(**mixed_m15), "SELL")

    def test_confirmed_signal_blocks_missing_breakout_rsi_or_atr(self):
        bullish = {"bias": "BULLISH"}
        args = {
            "h4_trend": "BULLISH",
            "h1_trend": "BULLISH",
            "m15_trend": "BULLISH",
            "h4_structure": bullish,
            "h1_structure": bullish,
            "m15_structure": bullish,
            "rsi": 58.0,
            "atr": 0.001,
            "minimum_rsi_buy": 52,
            "breakout_buy": True,
        }
        for field, value in (
            ("rsi", None),
            ("rsi", 49.0),
            ("rsi", 69.0),
            ("atr", None),
            ("atr", 0.0),
        ):
            changed = dict(args)
            changed[field] = value
            self.assertEqual(bot.select_confirmed_signal(**changed), "HOLD")

        no_breakout = dict(args, breakout_buy=False)
        self.assertEqual(bot.select_confirmed_signal(**no_breakout), "BUY")

        mixed_without_breakout = dict(
            args, m15_structure={"bias": "MIXED"}, breakout_buy=False
        )
        self.assertEqual(bot.select_confirmed_signal(**mixed_without_breakout), "HOLD")


    def test_long_intrabar_stop_is_detected_even_when_close_recovers(self):
        data = {"balance": 1000.0, "positions": [self.position(1)], "trades": [], "activity": []}
        candle = {"open": 100.0, "high": 105.0, "low": 89.0, "close": 101.0}
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 101.0, "atr": 1.0, "candles": [candle]}], self.config)
        self.assertEqual(len(data["positions"]), 0)
        self.assertEqual(data["trades"][-1]["reason"], "STOP LOSS")
        self.assertAlmostEqual(data["trades"][-1]["exit_price"], 90.0)

    def test_long_intrabar_take_profit_is_detected_even_when_close_falls_back(self):
        data = {"balance": 1000.0, "positions": [self.position(1)], "trades": [], "activity": []}
        candle = {"open": 100.0, "high": 131.0, "low": 99.0, "close": 101.0}
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 101.0, "atr": 1.0, "candles": [candle]}], self.config)
        self.assertEqual(len(data["positions"]), 0)
        self.assertEqual(data["trades"][-1]["reason"], "TAKE PROFIT")
        self.assertAlmostEqual(data["trades"][-1]["exit_price"], 130.0)

    def test_short_intrabar_stop_is_detected_even_when_close_recovers(self):
        data = {"balance": 1000.0, "positions": [self.position(-1)], "trades": [], "activity": []}
        candle = {"open": 100.0, "high": 111.0, "low": 95.0, "close": 99.0}
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 99.0, "atr": 1.0, "candles": [candle]}], self.config)
        self.assertEqual(len(data["positions"]), 0)
        self.assertEqual(data["trades"][-1]["reason"], "STOP LOSS")
        self.assertAlmostEqual(data["trades"][-1]["exit_price"], 110.0)

    def test_short_intrabar_take_profit_is_detected_even_when_close_bounces(self):
        data = {"balance": 1000.0, "positions": [self.position(-1)], "trades": [], "activity": []}
        candle = {"open": 100.0, "high": 101.0, "low": 69.0, "close": 99.0}
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 99.0, "atr": 1.0, "candles": [candle]}], self.config)
        self.assertEqual(len(data["positions"]), 0)
        self.assertEqual(data["trades"][-1]["reason"], "TAKE PROFIT")
        self.assertAlmostEqual(data["trades"][-1]["exit_price"], 70.0)

    def test_ambiguous_candle_assumes_stop_before_target(self):
        data = {"balance": 1000.0, "positions": [self.position(1)], "trades": [], "activity": []}
        config = dict(self.config, break_even_trigger_r=100.0, trailing_start_r=100.0)
        candle = {"open": 100.0, "high": 131.0, "low": 89.0, "close": 100.0}
        bot.manage_positions(data, [{"symbol": "EURUSD", "price": 100.0, "atr": 1.0, "candles": [candle]}], config)
        self.assertEqual(len(data["positions"]), 0)
        self.assertEqual(data["trades"][-1]["reason"], "STOP LOSS")
        self.assertAlmostEqual(data["trades"][-1]["exit_price"], 90.0)


if __name__ == "__main__":
    unittest.main()
