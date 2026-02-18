"""
GitHub user scraper by location.
Input: country name, start page number.
Output: emails_{country}.txt (one file per country, append each email as found).

Emails are fetched via GitHub API only (GitHub does not show profile email in
Selenium or other automated browsers). Optional: set GITHUB_TOKEN for 5000 req/h.
"""

import os
import re
import shutil
import sys
import time
from urllib.parse import quote, unquote, urljoin

import requests
from requests.exceptions import RequestException
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

try:
    import undetected_chromedriver as uc
    HAS_UC = True
except ImportError:
    HAS_UC = False


def _load_env() -> None:
    """Load GITHUB_TOKEN (and other vars) from .env in the project directory."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    env_path = os.path.join(base_dir, ".env")
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception:
        pass


_load_env()

BASE_URL = "https://github.com"
SEARCH_URL = "https://github.com/search"
API_USER_URL = "https://api.github.com/users"
EMAIL_PATTERN = re.compile(
    r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
)
# Only save emails from these domains (e.g. gmail.com, outlook.com)
ALLOWED_EMAIL_DOMAINS = ("gmail.com", "outlook.com")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}
REQUEST_DELAY_SEC = 1.5
REQUEST_TIMEOUT = 90
PAGE_LOAD_TIMEOUT = 60
# GitHub profile email link: <a class="Link--primary wb-break-all" href="mailto:...">...</a>
PROFILE_EMAIL_SELECTOR = 'a[href^="mailto:"]'
PROFILE_EMAIL_WAIT_SEC = 20
PROFILE_RENDER_SLEEP_SEC = 6
# Parse full HTML for these domains only
GMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@gmail\.com", re.IGNORECASE)
OUTLOOK_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@outlook\.com", re.IGNORECASE)


def sanitize_country_for_filename(country: str) -> str:
    """Turn country name into a safe filename part (e.g. 'United States' -> 'United_States')."""
    safe = re.sub(r'[^\w\s-]', '', country.strip())
    safe = re.sub(r'[\s-]+', '_', safe)
    return safe or "output"


def get_total_pages(soup: BeautifulSoup) -> int:
    """Parse pagination to get last page number. Returns 1 if no pagination."""
    total = 1
    # Links like <a class="prc-Pagination-Page-Etgqf" href="...&p=100" aria-label="Page 100">
    for a in soup.select('a[href*="&p="], a[href*="?p="]'):
        href = a.get("href") or ""
        match = re.search(r"[?&]p=(\d+)", href)
        if match:
            total = max(total, int(match.group(1)))
    return total


def get_user_logins_from_search_page(soup: BeautifulSoup) -> list[str]:
    """Extract unique user logins from search results (profile links only, no /sponsors/)."""
    logins = set()
    # User profile links: class contains prc-Link-Link, href="/username" (single path segment)
    for a in soup.select('a[class*="prc-Link-Link"][href^="/"]'):
        href = (a.get("href") or "").strip()
        if "/sponsors/" in href or href.count("/") != 1:
            continue
        login = href.lstrip("/").split("/")[0]
        if login and login != "search":
            logins.add(login)
    return list(logins)


def _is_allowed_email(email: str) -> bool:
    """True if email is gmail.com or outlook.com."""
    e = email.lower().strip()
    return any(e.endswith("@" + d) for d in ALLOWED_EMAIL_DOMAINS)


def get_email_from_github_api(login: str) -> list[str]:
    """
    Get public email via GitHub API (no browser, no bot detection).
    GET /users/{username} returns "email" when the user has a public email.
    Set env GITHUB_TOKEN for 5000 requests/hour (otherwise 60/hour).
    """
    emails = []
    try:
        headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": HEADERS["User-Agent"],
        }
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        r = requests.get(
            f"{API_USER_URL}/{login}",
            headers=headers,
            timeout=REQUEST_TIMEOUT,
        )
        if not r.ok:
            return emails
        data = r.json()
        email = (data.get("email") or "").strip()
        if email and _is_allowed_email(email):
            emails.append(email.lower())
    except RequestException:
        pass
    return emails


def extract_emails_from_full_html(html: str) -> list[str]:
    """
    Parse the full HTML from Selenium and find any @gmail.com or @outlook.com address.
    Simple regex over the entire page source so we don't miss emails anywhere in the DOM.
    """
    found = set()
    for match in GMAIL_REGEX.finditer(html):
        found.add(match.group(0).lower())
    for match in OUTLOOK_REGEX.finditer(html):
        found.add(match.group(0).lower())
    return list(found)


def extract_emails_from_profile_html(html: str) -> list[str]:
    """
    Extract gmail/outlook emails from profile page HTML.
    Primary: full HTML regex for @gmail.com and @outlook.com.
    Fallback: mailto links, data-email, and generic email regex.
    """
    found = set()

    # 1) Parse full HTML – find @gmail.com or @outlook.com anywhere in the page
    for email in extract_emails_from_full_html(html):
        found.add(email)

    # 2) mailto links
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.select('a[href^="mailto:"]'):
        href = (a.get("href") or "").strip()
        if not href.startswith("mailto:"):
            continue
        email = href[7:].split("?")[0].strip()
        if EMAIL_PATTERN.fullmatch(email) and _is_allowed_email(email):
            found.add(email.lower())

    # 3) data-email attribute (percent-encoded)
    for el in soup.select("[data-email]"):
        raw = (el.get("data-email") or "").strip()
        if not raw:
            continue
        try:
            decoded = unquote(raw).strip()
            if EMAIL_PATTERN.fullmatch(decoded) and _is_allowed_email(decoded):
                found.add(decoded.lower())
        except Exception:
            pass

    # 4) Any other email-like string in HTML (generic pattern)
    for match in EMAIL_PATTERN.finditer(html):
        email = match.group(0).lower()
        if _is_allowed_email(email):
            found.add(email)

    return list(found)


def extract_emails_from_mailto_hrefs(hrefs: list) -> list[str]:
    """Extract gmail/outlook emails from a list of mailto hrefs (e.g. from live DOM via JS)."""
    found = []
    for href in hrefs:
        if not href or "mailto:" not in href:
            continue
        email = href.replace("mailto:", "").split("?")[0].strip()
        if EMAIL_PATTERN.fullmatch(email) and _is_allowed_email(email):
            found.append(email.lower())
    return list(dict.fromkeys(found))


def create_driver() -> webdriver.Chrome:
    """
    Create Chrome that is harder for GitHub to detect (undetected-chromedriver).
    Falls back to normal Selenium Chrome if uc is not installed.
    """
    if HAS_UC:
        options = uc.ChromeOptions()
        if sys.platform.startswith("linux"):
            options.add_argument("--no-sandbox")
            options.add_argument("--disable-dev-shm-usage")
            options.add_argument("--disable-gpu")
            options.add_argument("--window-size=1280,800")
            for path in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"):
                if shutil.which(path):
                    options.binary_location = path
                    break
        driver = uc.Chrome(options=options)
    else:
        chrome_options = Options()
        if sys.platform.startswith("linux"):
            chrome_options.add_argument("--headless=new")
            chrome_options.add_argument("--no-sandbox")
            chrome_options.add_argument("--disable-dev-shm-usage")
            chrome_options.add_argument("--disable-gpu")
            chrome_options.add_argument("--window-size=1280,800")
            for path in ("/usr/bin/google-chrome", "/usr/bin/google-chrome-stable"):
                if shutil.which(path):
                    chrome_options.binary_location = path
                    break
        else:
            chrome_options.add_argument("--start-maximized")
        chrome_options.add_argument(
            "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
        )
        driver = webdriver.Chrome(
            service=Service(ChromeDriverManager().install()),
            options=chrome_options,
        )
    driver.set_page_load_timeout(PAGE_LOAD_TIMEOUT)
    return driver


def fetch_profile_page_and_emails(driver: webdriver.Chrome, profile_url: str) -> tuple[str, list[str]]:
    """
    Load profile page in real Chrome, wait for content to render, then get HTML and
    email addresses from the live DOM (so we don't miss JS-rendered mailto links).
    Returns (page_source_html, list of mailto hrefs from the page).
    """
    for attempt in range(2):
        try:
            driver.get(profile_url)
            break
        except Exception as e:
            if attempt == 0 and ("timed out" in str(e).lower() or "timeout" in str(e).lower()):
                time.sleep(5)
                continue
            raise

    # Wait for body and main content
    try:
        WebDriverWait(driver, 10).until(EC.presence_of_element_located((By.TAG_NAME, "main")))
    except Exception:
        pass
    time.sleep(2)

    # Scroll to trigger lazy-loaded profile section (email is often in sidebar)
    try:
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(1)
        driver.execute_script("window.scrollTo(0, 0);")
        time.sleep(1)
    except Exception:
        pass

    # Wait for the mailto link (GitHub profile email)
    try:
        WebDriverWait(driver, PROFILE_EMAIL_WAIT_SEC).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, PROFILE_EMAIL_SELECTOR))
        )
    except Exception:
        pass

    time.sleep(PROFILE_RENDER_SLEEP_SEC)

    # Get mailto hrefs from the live DOM (most reliable – same as what the user sees)
    mailto_hrefs = []
    try:
        mailto_hrefs = driver.execute_script(
            "return Array.from(document.querySelectorAll('a[href^=\"mailto:\"]')).map(function(a){ "
            "var h = a.getAttribute('href') || a.href || ''; return h.trim(); }).filter(Boolean);"
        )
        if not isinstance(mailto_hrefs, list):
            mailto_hrefs = []
    except Exception:
        pass

    html = driver.page_source
    return (html, mailto_hrefs)


def open_url_in_chrome_and_find_email(driver: webdriver.Chrome, profile_url: str) -> list[str]:
    """
    With the given profile URL: open it in real Chrome, wait for the page to render,
    then find and return any gmail/outlook emails (from live DOM + HTML).
    """
    html, mailto_hrefs = fetch_profile_page_and_emails(driver, profile_url)
    emails = extract_emails_from_profile_html(html)
    emails_from_dom = extract_emails_from_mailto_hrefs(mailto_hrefs)
    return list(dict.fromkeys(emails + emails_from_dom))


def append_emails_to_file(filepath: str, emails: list[str]) -> None:
    """Append each email on a new line."""
    with open(filepath, "a", encoding="utf-8") as f:
        for email in emails:
            f.write(email + "\n")
            f.flush()


def run(country: str, start_page: int) -> None:
    country_quoted = quote(country)
    search_params = f"q=type%3Auser+location%3A%22{country_quoted}%22&type=users"
    out_file = f"emails_{sanitize_country_for_filename(country)}.txt"

    # First request: get total pages (use page 1 to discover pagination)
    first_url = f"{SEARCH_URL}?{search_params}&p=1"
    print(f"Fetching first page to get total pages: {first_url}")
    try:
        resp = requests.get(first_url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except RequestException as e:
        print(f"Failed to load first page (timeout or error): {e}")
        print("Skipping. Check your connection and try again.")
        return
    soup = BeautifulSoup(resp.text, "html.parser")
    total_pages = get_total_pages(soup)
    print(f"Total pages for '{country}': {total_pages}")

    if start_page > total_pages:
        print(f"Start page {start_page} > total pages {total_pages}. Nothing to do.")
        return

    seen_logins = set()
    # Use GitHub API only for emails (GitHub does not show email in Selenium/automated browsers)
    print("Fetching emails via GitHub API (no browser; Selenium cannot see profile emails).")
    for page_num in range(start_page, total_pages + 1):
        page_url = f"{SEARCH_URL}?{search_params}&p={page_num}"
        print(f"Page {page_num}/{total_pages}: {page_url}")
        time.sleep(REQUEST_DELAY_SEC)
        try:
            resp = requests.get(page_url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
        except RequestException as e:
            print(f"  Skipping page (timeout or error): {e}")
            continue
        soup = BeautifulSoup(resp.text, "html.parser")
        logins = get_user_logins_from_search_page(soup)

        for login in logins:
            if login in seen_logins:
                continue
            seen_logins.add(login)
            profile_url = f"{BASE_URL}/{login}"
            print(f"  -> {profile_url}")
            time.sleep(REQUEST_DELAY_SEC)
            try:
                emails = get_email_from_github_api(login)
                if emails:
                    append_emails_to_file(out_file, emails)
                    print(f"     found {len(emails)} email(s) -> {out_file}")
            except RequestException as e:
                print(f"     skip (no answer): {e}")
            except Exception as e:
                print(f"     skip: {e}")

    print(f"Done. Emails appended to {out_file}")


def main():
    country = input("Country name: ").strip()
    if not country:
        print("Country name is required.")
        return
    try:
        start_page = int(input("Start page number: ").strip() or "1")
    except ValueError:
        start_page = 1
    if start_page < 1:
        start_page = 1
    run(country, start_page)


if __name__ == "__main__":
    main()
