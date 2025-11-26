# At the top of app.py and db.py
from dotenv import load_dotenv
import os

load_dotenv()  # loads variables from .env

# db.py
from pymongo import MongoClient, ASCENDING, errors
import os
from datetime import datetime

# MongoDB connection URI
MONGO_URI = os.environ.get('MONGO_URI', 'mongodb://localhost:27017')
DB_NAME = os.environ.get('MONGO_DBNAME', 'scraper')

_client = None  # global client

def get_client():
    """Return a connected MongoClient (singleton)."""
    global _client
    if _client is None:
        _client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        try:
            # test connection
            _client.admin.command('ping')
        except errors.ServerSelectionTimeoutError as e:
            raise RuntimeError(f"Cannot connect to MongoDB at {MONGO_URI}: {e}")
    return _client

def get_db():
    """Return the scraper database object."""
    client = get_client()
    return client[DB_NAME]

def init_db():
    """
    Initialize collections and indexes.
    Call this at app startup.
    """
    db = get_db()

    # files collection
    files = db['files']
    files.create_index([('filename', ASCENDING)])
    files.create_index([('url', ASCENDING)])

    # discovered_links collection
    links = db['discovered_links']
    links.create_index([('url', ASCENDING)], unique=True)
    links.create_index([('status', ASCENDING)])
    links.create_index([('discovered_at', ASCENDING)])
