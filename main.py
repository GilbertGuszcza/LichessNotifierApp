import os
from dotenv import load_dotenv
from app import LichessNotifierApp

if __name__ == "__main__":
    load_dotenv()
    api_token = os.getenv("API_KEY")
    if not api_token:
        raise ValueError("Missing API_KEY in environment or .env file")

    LichessNotifierApp(api_token).run()
