"""Load private repository-level environment variables."""
from pathlib import Path

from dotenv import load_dotenv


def load_project_environment() -> None:
    """Load the repository .env without overriding existing environment values."""
    env_file = Path(__file__).resolve().parents[2] / ".env"
    load_dotenv(dotenv_path=env_file, override=False)
