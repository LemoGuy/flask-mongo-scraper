# At the top of app.py and db.py
from dotenv import load_dotenv
import os

load_dotenv()  # loads variables from .env

# app.py
from flask import Flask, request, redirect, url_for, render_template, send_from_directory, flash
from urllib.parse import urljoin, urldefrag, urlparse
import requests
from bs4 import BeautifulSoup
from pathlib import Path
from datetime import datetime
import html
import os
import re

from db import init_db, get_db
from bson.objectid import ObjectId

# Configuration
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / 'scraped_files'
DATA_DIR.mkdir(exist_ok=True)
USER_AGENT = 'Mozilla/5.0 (compatible; SimpleFlaskScraper/1.0; +https://example.com)'
REQUEST_TIMEOUT = 10

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET', 'dev-secret')

# Initialize MongoDB collections and indexes
init_db()

def safe_filename_from_url(url: str) -> str:
    ts = datetime.utcnow().strftime('%Y%m%d%H%M%S')
    clean = re.sub(r'[^A-Za-z0-9\-_\.]+', '_', url)
    name = f"scrape_{ts}_{clean}.txt"
    return name[:200]

def extract_links(base_url: str, html_text: str):
    soup = BeautifulSoup(html_text, 'html.parser')
    links = set()
    for a in soup.find_all('a', href=True):
        href = a['href'].strip()
        if href.startswith(('mailto:', 'javascript:', 'tel:')):
            continue
        absolute = urljoin(base_url, href)
        absolute, _ = urldefrag(absolute)
        parsed = urlparse(absolute)
        if parsed.scheme not in ('http', 'https'):
            continue
        links.add(absolute.rstrip('/'))
    return sorted(links)

def extract_text_from_html(html_text: str) -> str:
    soup = BeautifulSoup(html_text, 'html.parser')
    for s in soup(['script', 'style', 'noscript']):
        s.decompose()
    text = soup.get_text(separator='\n')
    lines = [line.strip() for line in text.splitlines()]
    non_empty = [line for line in lines if line]
    return '\n'.join(non_empty)

# Routes
@app.route('/')
def index():
    db = get_db()
    files = list(db.files.find().sort('created_at', -1).limit(200))
    discovered = list(db.discovered_links.find().sort('discovered_at', -1).limit(200))
    return render_template('index.html', files=files, discovered=discovered)

@app.route('/scrape', methods=['POST'])
def scrape():
    url = request.form.get('url', '').strip()
    if not url:
        flash('No URL provided', 'error')
        return redirect(url_for('index'))
    if not url.startswith(('http://', 'https://')):
        flash('URL must start with http:// or https://', 'error')
        return redirect(url_for('index'))

    success, msg, filename = scrape_and_record(url)
    if success:
        flash(f'{msg} — saved as {filename}', 'success')
    else:
        flash(msg, 'error')
    return redirect(url_for('index'))

@app.route('/discover', methods=['POST'])
def discover():
    url = request.form.get('discover_url', '').strip()
    if not url:
        flash('No URL provided for discovery', 'error')
        return redirect(url_for('index'))
    if not url.startswith(('http://', 'https://')):
        flash('URL must start with http:// or https://', 'error')
        return redirect(url_for('index'))

    try:
        headers = {'User-Agent': USER_AGENT}
        resp = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        found = extract_links(url, resp.text)
    except Exception as e:
        flash(f'Error discovering links: {e}', 'error')
        return redirect(url_for('index'))

    db = get_db()
    inserted = 0
    for link in found:
        try:
            db.discovered_links.update_one(
                {'url': link},
                {'$setOnInsert': {
                    'url': link,
                    'parent_url': url,
                    'status': 'new',
                    'discovered_at': datetime.utcnow().isoformat()
                }},
                upsert=True
            )
            inserted += 1
        except Exception:
            continue

    flash(f'Found {len(found)} links; inserted {inserted} new links.', 'success')
    return redirect(url_for('index'))

@app.route('/enqueue/<id>', methods=['POST'])
def enqueue_link(id):
    db = get_db()
    db.discovered_links.update_one({'_id': ObjectId(id)}, {'$set': {'status': 'queued'}})
    flash('Link queued for scraping.', 'success')
    return redirect(url_for('index'))

def scrape_and_record(url):
    try:
        headers = {'User-Agent': USER_AGENT}
        resp = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        text = extract_text_from_html(resp.text)
    except Exception as e:
        return False, f'Error fetching/processing URL: {e}', ''

    filename = safe_filename_from_url(url)
    file_path = DATA_DIR / filename
    try:
        text_to_save = html.unescape(text)
        file_path.write_text(text_to_save, encoding='utf-8')
        filesize = file_path.stat().st_size
    except Exception as e:
        return False, f'Error saving file: {e}', ''

    db = get_db()
    db.files.insert_one({
        'url': url,
        'filename': filename,
        'filesize': filesize,
        'created_at': datetime.utcnow().isoformat()
    })
    return True, 'Scraped successfully', filename

@app.route('/scrape_discovered/<id>', methods=['POST'])
def scrape_discovered(id):
    db = get_db()
    link = db.discovered_links.find_one({'_id': ObjectId(id)})
    if not link:
        flash('Discovered link not found', 'error')
        return redirect(url_for('index'))

    url = link['url']
    success, msg, filename = scrape_and_record(url)
    db.discovered_links.update_one(
        {'_id': ObjectId(id)},
        {'$set': {'status': 'scraped' if success else 'error'}}
    )

    if success:
        flash(f'{msg} — saved as {filename}', 'success')
    else:
        flash(msg, 'error')
    return redirect(url_for('index'))

@app.route('/scrape_queued', methods=['POST'])
def scrape_queued():
    db = get_db()
    rows = list(db.discovered_links.find({'status': 'queued'}).sort('discovered_at', 1))
    if not rows:
        flash('No queued links to scrape.', 'info')
        return redirect(url_for('index'))

    results = {'ok': 0, 'fail': 0}
    for r in rows:
        url = r['url']
        success, msg, filename = scrape_and_record(url)
        db.discovered_links.update_one(
            {'_id': r['_id']},
            {'$set': {'status': 'scraped' if success else 'error'}}
        )
        if success:
            results['ok'] += 1
        else:
            results['fail'] += 1

    flash(f'Scraping complete — {results["ok"]} succeeded, {results["fail"]} failed.', 'success')
    return redirect(url_for('index'))

@app.route('/view/<path:filename>')
def view_file(filename):
    file_path = DATA_DIR / filename
    if not file_path.exists():
        flash('File not found', 'error')
        return redirect(url_for('index'))
    content = file_path.read_text(encoding='utf-8')
    return render_template('view.html', filename=filename, content=content)

@app.route('/files/<path:filename>')
def download_file(filename):
    return send_from_directory(DATA_DIR, filename, as_attachment=True)

if __name__ == '__main__':
    app.run(debug=True)
