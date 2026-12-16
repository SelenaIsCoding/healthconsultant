import argparse

from dotenv import load_dotenv

from .runner import configured_engine, upgrade


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["upgrade"])
    parser.parse_args()
    load_dotenv()
    engine = configured_engine()
    try:
        print(upgrade(engine))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
