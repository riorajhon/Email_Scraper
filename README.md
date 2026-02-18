# GitHub user scraper by location

Scrapes GitHub user search by country, collects profile URLs, and fetches **public emails** (gmail.com / outlook.com only) via the GitHub API. Output: one text file per country with one email per line.

---

## Install

1. **Clone or open the project** and go to its folder:
   ```bash
   cd Git-scraping
   ```

2. **Create a virtual environment** (recommended):
   ```bash
   python -m venv venv
   venv\Scripts\activate
   ```
   On Linux/macOS: `source venv/bin/activate`

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

---

## Get a GitHub token

A token gives **5,000 API requests/hour** instead of 60 (needed when scraping many users).

1. Open **GitHub** → **Settings** → **Developer settings** → [**Personal access tokens**](https://github.com/settings/tokens).
2. **Generate new token** (classic).
3. Name it (e.g. `scraper`) and leave scopes **unchecked** (no extra permissions needed for public user data).
4. Click **Generate token** and **copy the token** (you won’t see it again).

5. **Put the token in `.env`** in the project folder:
   ```bash
   GITHUB_TOKEN=your_token_here
   ```
   Or create `.env` with one line:
   ```
   GITHUB_TOKEN=ghp_xxxxxxxxxxxxxxxxxxxx
   ```
   Do **not** commit `.env` (it’s in `.gitignore`).

---

## Usage

1. **Run the scraper**:
   ```bash
   python scraper.py
   ```

2. **When prompted**, enter:
   - **Country name** (e.g. `Canada`, `India`).
   - **Start page number** (e.g. `1` to start from the first page of search results).

3. **Output**  
   Emails are appended to:
   ```text
   emails_{CountryName}.txt
   ```
   Example: `emails_Canada.txt` — one email per line (gmail.com and outlook.com only).

**Example run:**
```text
Country name: Canada
Start page number: 1
Fetching first page to get total pages: ...
Total pages for 'Canada': 100
Fetching emails via GitHub API ...
Page 1/100: ...
  -> https://github.com/user1
     found 1 email(s) -> emails_Canada.txt
  -> https://github.com/user2
...
Done. Emails appended to emails_Canada.txt
```

---

## Notes

- **Emails** are read from the **GitHub API** only (no browser). Only **public** profile emails are returned.
- **Search** still uses HTTP requests to the GitHub search pages to get the list of usernames by location.
- Without a token you’re limited to **60 API requests/hour**; with `GITHUB_TOKEN` in `.env` you get **5,000/hour**.
