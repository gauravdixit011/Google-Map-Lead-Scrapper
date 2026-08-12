"""Entry point: launch the Google Maps Lead Scraper UI."""
import os
import sys

# Make modules inside src/ importable as top-level (google_map_scrapper, scraper_ui, …)
SRC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from scraper_ui import main

if __name__ == "__main__":
    main()
