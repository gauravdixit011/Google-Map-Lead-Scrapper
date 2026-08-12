# Initialize scraper
from google_map_scrapper import GoogleMapsLeadScraper


scraper = GoogleMapsLeadScraper(headless=False, delay=2)

# Search for businesses
leads = scraper.search_businesses("Schools", "Lucknow", max_results=10)

# Save with all fields
scraper.save_to_csv_complete('plumbers.csv')

# Save with only essential fields
scraper.save_to_csv('plumbers_basic.csv', fields=['name', 'phone', 'website'])

