import time
import re
import csv
import json
import random
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException, NoSuchElementException, StaleElementReferenceException
from bs4 import BeautifulSoup
import requests
from urllib.parse import urlparse, urljoin
import logging
from collections import OrderedDict

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class GoogleMapsLeadScraper:
    def __init__(self, headless=False, delay=2):
        """Initialize the scraper with Chrome driver options"""
        self.delay = delay
        self.options = webdriver.ChromeOptions()
        self.options.add_argument('--disable-blink-features=AutomationControlled')
        self.options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
        self.options.add_experimental_option("excludeSwitches", ["enable-automation"])
        self.options.add_experimental_option('useAutomationExtension', False)
        
        # Additional options to avoid detection
        self.options.add_argument('--disable-gpu')
        self.options.add_argument('--no-sandbox')
        self.options.add_argument('--disable-dev-shm-usage')
        
        if headless:
            # Chrome's new headless mode is much more compatible with modern web apps
            self.options.add_argument('--headless=new')
            self.options.add_argument('--window-size=1920,1080')
        
        self.driver = None
        self.leads = []
        self.seen_businesses = set()  # Track unique businesses
        self._incremental_file = None
        self._incremental_writer = None
        self._incremental_fields = ['name', 'email', 'phone', 'website', 'address', 'rating', 'reviews', 'source']

    def start_driver(self):
        """Start the Chrome driver"""
        try:
            self.driver = webdriver.Chrome(options=self.options)
            self.driver.execute_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            self.driver.maximize_window()
            logger.info("Chrome driver started successfully")
        except Exception as e:
            logger.error(f"Error starting Chrome driver: {e}")
            raise

    def close_driver(self):
        """Close the Chrome driver"""
        if self.driver:
            self.driver.quit()
            logger.info("Chrome driver closed")

    def random_delay(self):
        """Add random delay to avoid detection"""
        time.sleep(self.delay + random.uniform(0.5, 1.5))

    def get_business_key(self, business_data):
        """Create a unique key for a business to detect duplicates"""
        # Use phone number as primary key if available
        if business_data.get('phone') and business_data['phone'] != 'N/A':
            return f"phone_{business_data['phone']}"
        
        # Use website as secondary key
        if business_data.get('website') and business_data['website'] != 'N/A':
            return f"website_{business_data['website']}"
        
        # Use name + address as fallback
        name = business_data.get('name', '')
        address = business_data.get('address', '')
        if name and address:
            return f"name_address_{name}_{address[:20]}"
        
        # Use name as last resort
        if name:
            return f"name_{name}"
        
        return None

    def is_duplicate(self, business_data):
        """Check if business is already in the leads list"""
        business_key = self.get_business_key(business_data)
        if business_key and business_key in self.seen_businesses:
            return True
        return False

    def add_lead(self, business_data):
        """Add a business lead with deduplication"""
        if not business_data:
            return False

        # Check if duplicate
        if self.is_duplicate(business_data):
            logger.debug(f"Skipping duplicate: {business_data.get('name', 'Unknown')}")
            return False

        # Add to leads
        self.leads.append(business_data)

        # Add to seen set
        business_key = self.get_business_key(business_data)
        if business_key:
            self.seen_businesses.add(business_key)

        # Persist immediately so a mid-run crash doesn't lose the batch.
        if self._incremental_writer is not None:
            try:
                self._incremental_writer.writerow(business_data)
                self._incremental_file.flush()
            except Exception as e:
                logger.warning(f"Incremental write failed: {e}")

        return True

    def _open_incremental_csv(self, path):
        """Open a CSV for incremental writes; header written once."""
        try:
            self._incremental_file = open(path, 'w', newline='', encoding='utf-8')
            self._incremental_writer = csv.DictWriter(
                self._incremental_file,
                fieldnames=self._incremental_fields,
                extrasaction='ignore'
            )
            self._incremental_writer.writeheader()
            self._incremental_file.flush()
            logger.info(f"Incremental CSV opened: {path}")
        except Exception as e:
            logger.error(f"Could not open incremental CSV {path}: {e}")
            self._incremental_file = None
            self._incremental_writer = None

    def _close_incremental_csv(self):
        if self._incremental_file is not None:
            try:
                self._incremental_file.close()
            except Exception:
                pass
        self._incremental_file = None
        self._incremental_writer = None

    def search_businesses(self, search_query, location, max_results=50, incremental_csv=None):
        """
        Search for businesses on Google Maps with deduplication.
        If incremental_csv is a path, each new lead is appended and flushed
        as soon as it's extracted, so a browser crash keeps the partial batch.
        """
        self.start_driver()

        # Clear previous data
        self.leads = []
        self.seen_businesses = set()

        if incremental_csv:
            self._open_incremental_csv(incremental_csv)

        # Construct search URL
        search_url = f"https://www.google.com/maps/search/{search_query}+{location}/"
        
        try:
            logger.info(f"Navigating to: {search_url}")
            self.driver.get(search_url)
            self.random_delay()
            
            # Handle cookie consent if present
            try:
                cookie_button = WebDriverWait(self.driver, 10).until(
                    EC.element_to_be_clickable((By.XPATH, "//button[contains(@aria-label, 'Accept all') or contains(text(), 'Accept') or contains(text(), 'Agree')]"))
                )
                cookie_button.click()
                logger.info("Cookie consent accepted")
                self.random_delay()
            except Exception as e:
                logger.info("No cookie consent needed or already accepted")
            
            # Wait for feed, scroll to load listings, then iterate by index
            # (re-finding cards each pass so clicks don't leave us with stale refs)
            try:
                WebDriverWait(self.driver, 15).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, '[role="feed"], div[role="main"]'))
                )
            except TimeoutException:
                logger.warning("Timeout waiting for results feed")

            self._scroll_results()

            # Strict selector: only real listing anchors (link to /maps/place/…)
            card_selector = 'a.hfpxzc[href*="/maps/place/"]'

            # Collect every card's (href, aria-label) up front. Clicking a card
            # replaces the feed with the details panel and destroys the rest of
            # the list, so we can't just iterate-and-click.
            cards_snapshot = []
            for card in self.driver.find_elements(By.CSS_SELECTOR, card_selector):
                href = card.get_attribute('href')
                name = card.get_attribute('aria-label') or 'Unknown'
                if href:
                    cards_snapshot.append((href, name))
            logger.info(f"Found {len(cards_snapshot)} listing cards on the page")

            if not cards_snapshot:
                logger.warning("No cards found with primary method, trying alternative approach...")
                for business_data in self._alternative_search_method(search_query, location, max_results):
                    if self.add_lead(business_data):
                        logger.info(f"Added lead: {business_data.get('name', 'Unknown')}")
            else:
                processed_count = 0
                for index, (place_url, card_name) in enumerate(cards_snapshot[:max_results]):
                    try:
                        # Navigate directly to the place URL — each business
                        # is its own fresh page, no shared DOM state.
                        self.driver.get(place_url)
                        lead_data = self._extract_business_details_from_panel(card_name)
                        if lead_data and self.add_lead(lead_data):
                            processed_count += 1
                            logger.info(f"Added lead {processed_count}: {lead_data.get('name', 'Unknown')}")
                        self.random_delay()
                    except Exception as e:
                        logger.error(f"Error processing card {index} ({card_name}): {e}")
                        continue

                logger.info(f"Unique businesses scraped: {len(self.leads)} (from {len(cards_snapshot)} cards seen)")
                    
        except Exception as e:
            logger.error(f"Error in search_businesses: {e}")
        finally:
            self.close_driver()
            self._close_incremental_csv()

        return self.leads

    def _find_and_extract_businesses(self, max_results):
        """Find and extract business listings using multiple selectors"""
        businesses = []
        
        # Wait for results to load
        try:
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.CSS_SELECTOR, '[role="feed"], div[role="main"], div[aria-label*="Results"]'))
            )
            logger.info("Results container found")
        except TimeoutException:
            logger.warning("Timeout waiting for results")
            return businesses
        
        # Scroll to load more results
        self._scroll_results()
        
        # Try multiple selectors to find business listings
        selectors = [
            'a[aria-label*="stars"]',
            'div[role="article"]',
            'div[aria-label*="stars"]',
            '.Nv2PK',
            '.HFvIvc',
            '.section-result',
            'div[jsaction*="pane"]'
        ]
        
        for selector in selectors:
            try:
                elements = self.driver.find_elements(By.CSS_SELECTOR, selector)
                if elements:
                    logger.info(f"Found {len(elements)} elements with selector: {selector}")
                    
                    # Remove duplicates from elements list
                    unique_elements = []
                    seen_identifiers = set()
                    for element in elements:
                        try:
                            # Try to get a unique identifier for the element
                            element_id = element.get_attribute('data-item-id') or element.get_attribute('aria-label') or str(element)
                            if element_id not in seen_identifiers:
                                seen_identifiers.add(element_id)
                                unique_elements.append(element)
                        except:
                            unique_elements.append(element)
                    
                    businesses = unique_elements
                    break
            except:
                continue
        
        return businesses

    def _alternative_search_method(self, search_query, location, max_results):
        """Alternative method to find businesses"""
        businesses = []
        
        try:
            # Try direct search with different URL format
            self.driver.get(f"https://www.google.com/maps/place/{search_query}+{location}")
            self.random_delay()
            
            # Look for the "See all" button or results
            try:
                see_all = WebDriverWait(self.driver, 10).until(
                    EC.element_to_be_clickable((By.XPATH, "//button[contains(., 'See all') or contains(., 'View all')]"))
                )
                see_all.click()
                self.random_delay()
            except:
                pass
            
            # Extract results using different methods
            soup = BeautifulSoup(self.driver.page_source, 'html.parser')
            business_elements = soup.find_all(['a', 'div'], class_=re.compile(r'(Nv2PK|HFvIvc|section-result|result-card)'))
            
            # Use set to track unique business names
            unique_names = set()
            
            for element in business_elements:
                try:
                    name_element = element.find(['h1', 'h2', 'h3', 'span'], class_=re.compile(r'(title|name|heading)'))
                    if name_element:
                        name = name_element.get_text().strip()
                        
                        # Skip if we've already seen this name
                        if name in unique_names:
                            continue
                        unique_names.add(name)
                        
                        business_data = {
                            'name': name,
                            'email': 'N/A',
                            'phone': 'N/A',
                            'website': 'N/A',
                            'address': 'N/A',
                            'rating': 'N/A',
                            'reviews': 'N/A',
                            'source': 'Google Maps (Alternative)'
                        }
                        businesses.append(business_data)
                except:
                    continue
                    
        except Exception as e:
            logger.error(f"Alternative search failed: {e}")
        
        return businesses

    def _scroll_results(self):
        """Scroll through the results panel to load all businesses"""
        try:
            # Find the scrollable container
            containers = [
                (By.CSS_SELECTOR, '[role="feed"]'),
                (By.CSS_SELECTOR, 'div[role="main"] div[aria-label*="Results"]'),
                (By.CSS_SELECTOR, '.section-scrollbox')
            ]
            
            scroll_panel = None
            for selector in containers:
                try:
                    scroll_panel = WebDriverWait(self.driver, 5).until(
                        EC.presence_of_element_located(selector)
                    )
                    if scroll_panel:
                        break
                except:
                    continue
            
            if not scroll_panel:
                logger.warning("Could not find scrollable panel, scrolling page instead")
                for i in range(5):
                    self.driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                    self.random_delay()
                return
            
            last_height = 0
            scroll_attempts = 0
            max_scroll_attempts = 20
            
            while scroll_attempts < max_scroll_attempts:
                try:
                    self.driver.execute_script("arguments[0].scrollTop = arguments[0].scrollHeight", scroll_panel)
                    self.random_delay()
                    
                    new_height = self.driver.execute_script("return arguments[0].scrollHeight", scroll_panel)
                    if new_height == last_height:
                        # Try one more time with a different approach
                        self.driver.execute_script("arguments[0].scrollTop += 500", scroll_panel)
                        self.random_delay()
                        new_height = self.driver.execute_script("return arguments[0].scrollHeight", scroll_panel)
                        if new_height == last_height:
                            break
                    
                    last_height = new_height
                    scroll_attempts += 1
                    logger.info(f"Scrolled attempt {scroll_attempts}")
                except:
                    break
                    
        except Exception as e:
            logger.warning(f"Error during scrolling: {e}")

    def _extract_business_details_from_panel(self, fallback_name):
        """Read fields from the currently-open Google Maps details panel."""
        try:
            # Wait for a real business heading (skip the "Results" list header if present).
            try:
                WebDriverWait(self.driver, 12).until(
                    lambda d: any(
                        h.text.strip() and h.text.strip() != 'Results'
                        for h in d.find_elements(By.CSS_SELECTOR, 'div[role="main"] h1')
                    )
                )
            except TimeoutException:
                logger.debug(f"Business heading did not render for '{fallback_name}'")
                return None

            time.sleep(0.5)  # let phone/website buttons finish rendering
            panel = self.driver.find_element(By.CSS_SELECTOR, 'div[role="main"]')

            def _panel_attr(selector, attr):
                try:
                    return panel.find_element(By.CSS_SELECTOR, selector).get_attribute(attr)
                except NoSuchElementException:
                    return None

            def _panel_text(selector):
                try:
                    return panel.find_element(By.CSS_SELECTOR, selector).text.strip()
                except NoSuchElementException:
                    return None

            # Skip the "Results" heading (list view) and take the first real h1.
            name = fallback_name or 'Unknown'
            for h in panel.find_elements(By.CSS_SELECTOR, 'h1'):
                text = (h.text or '').strip()
                if text and text != 'Results':
                    name = text
                    break

            # Phone: Maps renders a button with data-item-id="phone:tel:+91..."
            phone = 'N/A'
            phone_id = _panel_attr('button[data-item-id^="phone"]', 'data-item-id')
            if phone_id and ':' in phone_id:
                phone = phone_id.split(':')[-1]
            else:
                phone_label = _panel_attr('button[aria-label^="Phone"]', 'aria-label')
                if phone_label:
                    match = re.search(r'[\+\d][\d\s\-\(\)]{7,}', phone_label)
                    if match:
                        phone = re.sub(r'[^\d\+]', '', match.group(0))

            # Website: anchor with data-item-id="authority" holds the outbound URL
            website = _panel_attr('a[data-item-id="authority"]', 'href') or 'N/A'

            # Address: button with data-item-id="address"
            address = 'N/A'
            address_label = _panel_attr('button[data-item-id="address"]', 'aria-label')
            if address_label:
                address = re.sub(r'^Address:\s*', '', address_label).strip()

            # Rating + review count from the header row
            rating = 'N/A'
            reviews = 'N/A'
            try:
                rating_el = panel.find_element(By.CSS_SELECTOR, 'div.F7nice span[aria-hidden="true"]')
                rating = rating_el.text.strip() or 'N/A'
            except NoSuchElementException:
                pass
            try:
                reviews_el = panel.find_element(By.CSS_SELECTOR, 'div.F7nice span[aria-label*="review"]')
                reviews = re.sub(r'[^\d]', '', reviews_el.text) or 'N/A'
            except NoSuchElementException:
                pass

            # Email: only try the business website (Maps itself never shows one)
            email = 'N/A'
            if website != 'N/A':
                found = self._extract_email_from_website(website)
                if found:
                    email = found

            return {
                'name': name,
                'email': email,
                'phone': phone,
                'website': website,
                'address': address,
                'rating': rating,
                'reviews': reviews,
                'source': 'Google Maps'
            }
        except Exception as e:
            logger.error(f"Error extracting from panel: {e}")
            return None

    def _extract_business_details(self, business_element):
        """Extract detailed information from a business listing"""
        try:
            # Get the business name first
            name = "Unknown"
            phone = "N/A"
            website = "N/A"
            
            # Try to extract from element without clicking first
            try:
                name_element = business_element.find_element(By.CSS_SELECTOR, '[role="heading"]')
                name = name_element.text.strip()
            except:
                pass
            
            # Try to click and get more details
            try:
                self.driver.execute_script("arguments[0].scrollIntoView(true);", business_element)
                self.random_delay()
                self.driver.execute_script("arguments[0].click();", business_element)
                self.random_delay()
            except:
                pass
            
            # Get page source
            page_source = self.driver.page_source
            soup = BeautifulSoup(page_source, 'html.parser')
            
            # Extract additional information
            if name == "Unknown":
                name = self._extract_name(soup) or name
            
            phone = self._extract_phone(soup)
            website = self._extract_website(soup)
            email = self._extract_email(soup, website)
            address = self._extract_address(soup)
            rating = self._extract_rating(soup)
            reviews = self._extract_reviews(soup)
            
            return {
                'name': name,
                'email': email,
                'phone': phone,
                'website': website,
                'address': address,
                'rating': rating,
                'reviews': reviews,
                'source': 'Google Maps'
            }
            
        except Exception as e:
            logger.error(f"Error extracting business details: {e}")
            return None

    def _extract_name(self, soup):
        """Extract business name with multiple methods"""
        methods = [
            lambda: soup.find('h1', {'class': re.compile(r'.*title.*')}),
            lambda: soup.find('h1'),
            lambda: soup.find('h2', {'class': re.compile(r'.*name.*')}),
            lambda: soup.find('div', {'class': re.compile(r'.*title.*')}),
            lambda: soup.find('span', {'class': re.compile(r'.*name.*')})
        ]
        
        for method in methods:
            try:
                element = method()
                if element:
                    return element.get_text().strip()
            except:
                continue
        return None

    def _extract_phone(self, soup):
        """Extract phone number"""
        try:
            # Try to find phone in text
            phone_pattern = r'[\+]?[(]?[0-9]{3}[)]?[-\s\.]?[0-9]{3}[-\s\.]?[0-9]{4,6}'
            phone_match = re.search(phone_pattern, soup.get_text())
            if phone_match:
                phone = phone_match.group(0)
                return re.sub(r'[^0-9\+]', '', phone)
            
            # Try specific phone elements
            phone_elements = soup.find_all(['span', 'div'], {'class': re.compile(r'.*phone.*')})
            for element in phone_elements:
                phone_text = element.get_text().strip()
                if phone_text:
                    return re.sub(r'[^0-9\+]', '', phone_text)
        except:
            pass
        return "N/A"

    def _extract_website(self, soup):
        """Extract website URL"""
        try:
            # Look for website link
            website_links = soup.find_all('a', href=True)
            for link in website_links:
                href = link.get('href')
                if href and ('http' in href or 'www' in href):
                    # Filter out Google's own links
                    if 'google.com' not in href and 'maps.google' not in href:
                        return href
        except:
            pass
        return "N/A"

    def _extract_email(self, soup, website):
        """Extract email address"""
        try:
            # Method 1: Find in text
            email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
            email_matches = re.findall(email_pattern, soup.get_text())
            if email_matches:
                return email_matches[0]
            
            # Method 2: Extract from website
            if website and website != "N/A":
                email = self._extract_email_from_website(website)
                if email:
                    return email
        except:
            pass
        return "N/A"

    def _extract_email_from_website(self, website):
        """Try to extract email from business website"""
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
            }
            response = requests.get(website, headers=headers, timeout=10)
            if response.status_code == 200:
                email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
                emails = re.findall(email_pattern, response.text)
                if emails:
                    return emails[0]
        except:
            pass
        return None

    def _extract_address(self, soup):
        """Extract address"""
        try:
            address_elements = soup.find_all(['span', 'div'], {'class': re.compile(r'.*address.*')})
            if address_elements:
                return address_elements[0].get_text().strip()
            
            # Try to find address in text
            address_pattern = r'\d+\s+[A-Za-z]+\s+[A-Za-z]+\s+[A-Za-z]+'
            address_match = re.search(address_pattern, soup.get_text())
            if address_match:
                return address_match.group(0)
        except:
            pass
        return "N/A"

    def _extract_rating(self, soup):
        """Extract rating"""
        try:
            rating_elements = soup.find_all(['span', 'div'], {'class': re.compile(r'.*rating.*')})
            for element in rating_elements:
                text = element.get_text().strip()
                if text and any(char.isdigit() for char in text):
                    return text
        except:
            pass
        return "N/A"

    def _extract_reviews(self, soup):
        """Extract review count"""
        try:
            review_elements = soup.find_all(['span', 'div'], {'class': re.compile(r'.*review.*')})
            for element in review_elements:
                text = element.get_text().strip()
                if text and any(char.isdigit() for char in text):
                    return text
        except:
            pass
        return "N/A"

    def save_to_csv(self, filename='business_leads.csv', fields=None):
        """Save scraped leads to CSV file with deduplication"""
        if not self.leads:
            logger.warning("No leads to save")
            return
        
        # Define default fields if not specified
        if fields is None:
            fields = ['name', 'email', 'phone', 'website']
        
        try:
            with open(filename, 'w', newline='', encoding='utf-8') as csvfile:
                writer = csv.DictWriter(csvfile, fieldnames=fields, extrasaction='ignore')
                writer.writeheader()
                
                # Use a set to track seen entries to prevent duplicates in CSV
                seen_entries = set()
                unique_count = 0
                
                for lead in self.leads:
                    # Create a unique key for this lead
                    key = f"{lead.get('name', '')}_{lead.get('phone', '')}_{lead.get('website', '')}"
                    if key not in seen_entries:
                        seen_entries.add(key)
                        writer.writerow(lead)
                        unique_count += 1
                
                logger.info(f"Saved {unique_count} unique leads to {filename}")
        except Exception as e:
            logger.error(f"Error saving to CSV: {e}")

    def save_to_csv_complete(self, filename='business_leads_complete.csv'):
        """Save all fields to CSV with deduplication"""
        if not self.leads:
            logger.warning("No leads to save")
            return
        
        # Get all unique keys from the leads
        all_keys = set()
        for lead in self.leads:
            all_keys.update(lead.keys())
        
        fields = list(all_keys)
        
        try:
            with open(filename, 'w', newline='', encoding='utf-8') as csvfile:
                writer = csv.DictWriter(csvfile, fieldnames=fields, extrasaction='ignore')
                writer.writeheader()
                
                # Use a set to track seen entries
                seen_entries = set()
                unique_count = 0
                
                for lead in self.leads:
                    key = f"{lead.get('name', '')}_{lead.get('phone', '')}_{lead.get('website', '')}"
                    if key not in seen_entries:
                        seen_entries.add(key)
                        writer.writerow(lead)
                        unique_count += 1
                
                logger.info(f"Saved {unique_count} unique leads to {filename} with {len(fields)} fields")
        except Exception as e:
            logger.error(f"Error saving to CSV: {e}")

    def get_unique_leads(self):
        """Return only unique leads"""
        unique_leads = []
        seen_keys = set()
        
        for lead in self.leads:
            key = f"{lead.get('name', '')}_{lead.get('phone', '')}_{lead.get('website', '')}"
            if key not in seen_keys:
                seen_keys.add(key)
                unique_leads.append(lead)
        
        return unique_leads

# Main execution
if __name__ == "__main__":
    try:
        # Initialize the scraper
        scraper = GoogleMapsLeadScraper(headless=False, delay=3)
        
        # Search for businesses
        search_query = "school"
        location = "Lucknow"
        max_results = 20
        
        logger.info(f"Searching for {search_query} in {location}")
        leads = scraper.search_businesses(
            search_query, location, max_results,
            incremental_csv='business_leads_incremental.csv',
        )
        
        # Save unique leads only
        if leads:
            # Get unique leads
            unique_leads = scraper.get_unique_leads()
            logger.info(f"Total leads: {len(leads)}, Unique leads: {len(unique_leads)}")
            
            # Save with deduplication
            scraper.save_to_csv('business_leads_basic.csv', fields=['name', 'phone', 'website'])
            scraper.save_to_csv_complete('business_leads_complete.csv')
           
            
            # Print sample data
            if unique_leads:
                print("\nSample lead data (first 5 unique leads):")
                print("-" * 50)
                for i, lead in enumerate(unique_leads[:5]):
                    print(f"{i+1}. Name: {lead.get('name', 'N/A')}")
                    print(f"   Phone: {lead.get('phone', 'N/A')}")
                    print(f"   Website: {lead.get('website', 'N/A')}")
                    print("-" * 30)
        else:
            logger.warning("No leads were scraped")
            
    except Exception as e:
        logger.error(f"Script failed: {e}")