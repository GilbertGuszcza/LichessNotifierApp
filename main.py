import os
import sys
from dotenv import load_dotenv
from app import LichessNotifierApp

if not getattr(sys, "frozen", False):
    load_dotenv()


def main() -> None:
    api_token = "" if getattr(sys, "frozen", False) else os.getenv("API_KEY", "").strip()
    app = LichessNotifierApp(token=api_token or None)
    app.run()


if __name__ == "__main__":
    main()
