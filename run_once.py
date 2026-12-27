
import bot


def main():
    print("Starting Forex AI Trend Analysis...")

    config = bot.load_config()
    data = bot.load_data(config)

    print("Markets:", config["symbols"])
    print("Mode: PAPER TRADING ONLY")
    print("Balance:", data["balance"])

    bot.save_data(data)

    print("Analysis setup completed.")


if __name__ == "__main__":
    main()
  
